@description('Azure region for SignOps.')
param location string = resourceGroup().location

@description('Short name prefix for SignOps resources.')
@minLength(3)
@maxLength(12)
param namePrefix string = 'signops'

@description('PostgreSQL SKU. Easy setup uses Standard_B1ms.')
param postgresSku string = 'Standard_B1ms'

@description('PostgreSQL backup retention in days. Easy setup uses 7.')
@minValue(7)
@maxValue(35)
param backupRetentionDays int = 7

@description('Container Apps CPU. Easy setup uses 0.5.')
param containerCpu string = '0.5'

@description('Container Apps memory. Easy setup uses 1Gi.')
param containerMemory string = '1Gi'

@description('Published SignOps image tag.')
param imageTag string = 'v0.5.0'

@description('Optional custom hostname. Leave empty for Easy setup.')
param customDomain string = ''

@secure()
@description('Generated setup code. Leave the default so Azure creates it.')
param setupToken string = '${newGuid()}${newGuid()}'

@secure()
@description('Generated database password. Leave the default so Azure creates it.')
param postgresPassword string = 'A${uniqueString(newGuid(), resourceGroup().id)}z9${uniqueString(resourceGroup().id, newGuid())}'

var suffix = uniqueString(resourceGroup().id, namePrefix)
var storageName = toLower('${namePrefix}${suffix}')
var postgresName = '${namePrefix}-pg-${suffix}'
var envName = '${namePrefix}-env'
var appName = '${namePrefix}-app'
var shareName = 'signopsdata'
var dbName = 'signops'
var dbUser = 'signops'
var image = 'ghcr.io/darrenbell09/signops:${imageTag}'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take(storageName, 24)
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    supportsHttpsTrafficOnly: true
  }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
  properties: {
    shareDeleteRetentionPolicy: {
      enabled: true
      days: backupRetentionDays
    }
  }
}

resource share 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileService
  name: shareName
  properties: {
    shareQuota: 100
  }
}

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2023-12-01-preview' = {
  name: postgresName
  location: location
  sku: {
    name: postgresSku
    tier: 'Burstable'
  }
  properties: {
    version: '16'
    administratorLogin: dbUser
    administratorLoginPassword: postgresPassword
    storage: {
      storageSizeGB: 32
    }
    backup: {
      backupRetentionDays: backupRetentionDays
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
    authConfig: {
      passwordAuth: 'Enabled'
      activeDirectoryAuth: 'Disabled'
    }
  }
}

resource postgresDb 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2023-12-01-preview' = {
  parent: postgres
  name: dbName
}

resource postgresFirewall 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2023-12-01-preview' = {
  parent: postgres
  name: 'AllowAzureServices'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  properties: {}
}

resource envStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: env
  name: 'signopsdata'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: share.name
      accessMode: 'ReadWrite'
    }
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = {
  name: appName
  location: location
  properties: {
    managedEnvironmentId: env.id
    configuration: {
      ingress: {
        external: true
        targetPort: 8742
        transport: 'auto'
        allowInsecure: false
      }
      secrets: [
        { name: 'setup-token', value: setupToken }
        { name: 'db-password', value: postgresPassword }
        { name: 'database-url', value: 'postgresql://${dbUser}:${postgresPassword}@${postgres.properties.fullyQualifiedDomainName}:5432/${dbName}?sslmode=require' }
      ]
    }
    template: {
      containers: [
        {
          name: 'signops'
          image: image
          resources: {
            cpu: json(containerCpu)
            memory: containerMemory
          }
          env: [
            { name: 'SIGNOPS_SETUP_TOKEN', secretRef: 'setup-token' }
            { name: 'DATABASE_URL', secretRef: 'database-url' }
            { name: 'PUBLIC_BASE_URL', value: 'https://${appName}.${env.properties.defaultDomain}' }
          ]
          volumeMounts: [
            {
              volumeName: 'data'
              mountPath: '/app/data'
            }
          ]
        }
      ]
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
      volumes: [
        {
          name: 'data'
          storageType: 'AzureFile'
          storageName: envStorage.name
        }
      ]
    }
  }
}

output setupCode string = setupToken
output httpsUrl string = 'https://${app.properties.configuration.ingress.fqdn}'
output customDomainRequested string = customDomain
output postgresHost string = postgres.properties.fullyQualifiedDomainName
output dataShare string = share.name
