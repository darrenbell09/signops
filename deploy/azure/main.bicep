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
param imageTag string = '0.6.0'

@description('Optional custom hostname. Leave empty for Easy setup.')
param customDomain string = ''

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

resource vnet 'Microsoft.Network/virtualNetworks@2023-11-01' = {
  name: '${namePrefix}-vnet'
  location: location
  properties: {
    addressSpace: {
      addressPrefixes: ['10.20.0.0/16']
    }
    subnets: [
      {
        name: 'apps'
        properties: {
          addressPrefix: '10.20.0.0/23'
          delegations: [
            {
              name: 'container-apps'
              properties: { serviceName: 'Microsoft.App/environments' }
            }
          ]
        }
      }
      {
        name: 'postgres'
        properties: {
          addressPrefix: '10.20.2.0/24'
          delegations: [
            {
              name: 'postgres'
              properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' }
            }
          ]
        }
      }
    ]
  }
}

resource postgresDns 'Microsoft.Network/privateDnsZones@2020-06-01' = {
  name: '${postgresName}.private.postgres.database.azure.com'
  location: 'global'
}

resource postgresDnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2020-06-01' = {
  parent: postgresDns
  name: '${namePrefix}-pg-link'
  location: 'global'
  properties: {
    registrationEnabled: false
    virtualNetwork: { id: vnet.id }
  }
}

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2023-12-01-preview' = {
  name: postgresName
  location: location
  dependsOn: [postgresDnsLink]
  sku: {
    name: postgresSku
    tier: 'Burstable'
  }
  properties: {
    version: '16'
    network: {
      delegatedSubnetResourceId: vnet.properties.subnets[1].id
      privateDnsZoneArmResourceId: postgresDns.id
      publicNetworkAccess: 'Disabled'
    }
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


resource backupVault 'Microsoft.RecoveryServices/vaults@2023-04-01' = {
  name: '${namePrefix}-backup'
  location: location
  sku: { name: 'Standard' }
  properties: {}
}

resource backupPolicy 'Microsoft.RecoveryServices/vaults/backupPolicies@2023-04-01' = {
  parent: backupVault
  name: 'signops-files'
  properties: {
    backupManagementType: 'AzureStorage'
    workLoadType: 'AzureFileShare'
    schedulePolicy: {
      schedulePolicyType: 'SimpleSchedulePolicy'
      scheduleRunFrequency: 'Daily'
      scheduleRunTimes: [ '2026-01-01T02:00:00Z' ]
    }
    retentionPolicy: {
      retentionPolicyType: 'LongTermRetentionPolicy'
      dailySchedule: {
        retentionTimes: [ '2026-01-01T02:00:00Z' ]
        retentionDuration: {
          count: backupRetentionDays
          durationType: 'Days'
        }
      }
    }
  }
}

resource env 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: envName
  location: location
  properties: {
    vnetConfiguration: {
      infrastructureSubnetId: vnet.properties.subnets[0].id
      internal: false
    }
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
  }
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
    workloadProfileName: 'Consumption'
    configuration: {
      ingress: {
        external: true
        targetPort: 8742
        transport: 'auto'
        allowInsecure: false
      }
      secrets: [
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
            { name: 'DATABASE_URL', secretRef: 'database-url' }
            { name: 'PUBLIC_BASE_URL', value: 'https://${appName}.${env.properties.defaultDomain}' }
            { name: 'SIGNOPS_TRUSTED_PROXIES', value: '100.100.0.0/16,10.20.0.0/23' }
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
          mountOptions: 'uid=10001,gid=10001,file_mode=0600,dir_mode=0700,nobrl'
        }
      ]
    }
  }
}

resource backupContainer 'Microsoft.RecoveryServices/vaults/backupFabrics/protectionContainers@2023-04-01' = {
  name: '${backupVault.name}/Azure/storagecontainer;Storage;${resourceGroup().name};${storage.name}'
  properties: {
    backupManagementType: 'AzureStorage'
    containerType: 'StorageContainer'
    sourceResourceId: storage.id
  }
}

resource backupItem 'Microsoft.RecoveryServices/vaults/backupFabrics/protectionContainers/protectedItems@2023-04-01' = {
  name: '${backupContainer.name}/azurefileshare;${share.name}'
  properties: {
    protectedItemType: 'AzureFileShareProtectedItem'
    policyId: backupPolicy.id
    sourceResourceId: storage.id
  }
}

// First-run setup code is minted by the app and printed once in Container App logs (search for "SignOps setup code").
// Recovery on the replica: python -m app.recover_signin (Container App console or equivalent).
output setupCodeInstructions string = 'Read the one-time setup code from Container App logs after deploy. Recovery: python -m app.recover_signin'
output httpsUrl string = 'https://${app.properties.configuration.ingress.fqdn}'
output customDomainRequested string = customDomain
output postgresHost string = postgres.properties.fullyQualifiedDomainName
output dataShare string = share.name
