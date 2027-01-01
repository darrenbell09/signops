"""Static invariants for Easy setup deploy templates."""

import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AZURE_BICEP = ROOT / "deploy" / "azure" / "main.bicep"
AZURE_JSON = ROOT / "deploy" / "azure" / "main.json"
AWS_TEMPLATE = ROOT / "deploy" / "aws" / "signops-aws.yaml"
GCP_SCRIPT = ROOT / "deploy" / "gcp" / "deploy.sh"


def test_azure_template_keeps_sqlite_off_azure_files():
    text = AZURE_BICEP.read_text(encoding="utf-8")
    compiled = json.loads(AZURE_JSON.read_text(encoding="utf-8"))
    assert "Microsoft.DBforPostgreSQL/flexibleServers" in text
    assert "postgresql://" in text
    assert "sqlite" not in text.lower()
    assert "backupRetentionDays" in text
    assert "minReplicas: 1" in text
    assert "SIGNOPS_SETUP_TOKEN" not in text
    assert "recover_signin" in text
    assert "uid=10001" in text
    assert "AzureFileShare" in text or "backupVault" in text
    assert "0.5.0" in text
    assert "setupCodeInstructions" in compiled["outputs"]
    assert compiled["outputs"]["httpsUrl"]
    dumped = json.dumps(compiled)
    assert "Microsoft.DBforPostgreSQL/flexibleServers" in dumped
    assert "AzureFile" in dumped
    assert "AllowAzureServices" not in text
    assert "publicNetworkAccess: 'Disabled'" in text
    assert "Microsoft.DBforPostgreSQL/flexibleServers" in text
    assert "infrastructureSubnetId" in text
    assert "workloadProfileType: 'Consumption'" in text
    assert "SIGNOPS_TRUSTED_PROXIES" in text
    assert "100.100.0.0/16" in text


def test_aws_template_uses_rds_efs_and_backups_not_apprunner():
    text = AWS_TEMPLATE.read_text(encoding="utf-8")
    assert "AWS::RDS::DBInstance" in text
    assert "AWS::EFS::FileSystem" in text
    assert "BackupRetentionPeriod" in text
    assert "BackupPolicy" in text
    assert "ENABLED" in text
    assert "PubliclyAccessible: false" in text
    assert "AWS::AppRunner" not in text
    assert "AWS::RDS::DBInstance" in text
    assert "SIGNOPS_SETUP_TOKEN" not in text
    assert "SIGNOPS_ADMIN_TOKEN" not in text
    assert "recover_signin" in text
    assert "SignOps setup code" in text
    assert "MinValue: 7" in text
    assert "AWS::EFS::AccessPoint" in text
    assert "AWS::CloudFront::Distribution" in text
    assert "PUBLIC_BASE_URL" in text
    assert "CustomDomain" in text
    assert "EasyFrontDoor" in text
    assert "com.amazonaws.global.cloudfront.origin-facing" in text
    assert "SourcePrefixListId" in text
    assert "BackupRetentionPeriod: 1" in text
    assert "SIGNOPS_TRUSTED_PROXIES" in text
    assert "SIGNOPS_TRUSTED_PROXY_HOPS" in text
    assert "10.42.0.0/16" in text
    assert "Custom::BackupRetention" in text
    assert "0.5.0" in text


def test_gcp_script_enables_sql_backups_and_avoids_fuse_sqlite():
    text = GCP_SCRIPT.read_text(encoding="utf-8")
    assert "POSTGRES_16" in text
    assert "--enable-point-in-time-recovery" in text
    assert "--retained-backups-count" in text
    assert "filestore" in text
    assert "SIGNOPS_SETUP_TOKEN" not in text
    assert "signops-setup-token" not in text
    assert "recover_signin" in text
    assert "SignOps setup code" in text
    assert "gcsfuse" not in text.lower()
    assert "DATABASE_URL=" in text
    assert "postgresql://" in text
    assert "min-instances" in text
    assert "signops-runtime" in text
    assert "--edition=enterprise" in text
    assert "roles/cloudsql.client" in text
    assert "--no-invoker-iam-check" in text
    assert "\n  --allow-unauthenticated\n" not in text
    assert "--no-allow-unauthenticated" in text
    assert "--build-service-account=" in text
    assert "roles/logging.logWriter" in text
    assert "roles/artifactregistry.writer" in text
    assert "roles/storage.objectViewer" in text
    assert "chown 10001:10001" in (ROOT / "deploy" / "gcp" / "prepare-share.sh").read_text(encoding="utf-8")
    assert "--performance=max-iops=2000" in text
    assert "prepare-share.sh" in text
    assert "gcloud compute zones describe" in text
    assert text.index("signops-db-password") < text.index("sql instances create")
    assert text.index("signops-db-password") < text.index("filestore instances create")
    assert "SIGNOPS_TRUSTED_PROXIES=169.254.0.0/16" in text
    assert "roles/file.editor" in text
    assert "signopsFilestoreBackup" in text
    assert "still has roles/file.editor" in text
    assert "get-iam-policy" in text
    assert "file.backups.create" in text
    assert "file.instances.delete" not in text
    assert "--max-instances=1" in text
    assert "signops-filestore-backup" in text
    assert "backupId=signops-daily" not in text
    assert "filestore backups create" in text
    assert "0.5.0" in text
    backup = (ROOT / "deploy" / "gcp" / "filestore-backup" / "main.py").read_text(encoding="utf-8")
    assert "signops-" in backup
    assert "%Y%m%d-%H%M%S" in backup
    reqs = (ROOT / "deploy" / "gcp" / "filestore-backup" / "requirements.txt").read_text(encoding="utf-8")
    assert "requests==" in reqs
    prepare = (ROOT / "deploy" / "gcp" / "prepare-share.sh").read_text(encoding="utf-8")
    assert "SIGNOPS_SHARE_READY" in prepare
    assert "TERMINATED" not in prepare
    assert "--subnet=default" not in text
    assert '--subnet="$SUBNET"' in text
    assert '"nfs-export-options"' in text
    assert '"ip-ranges"' in text
    assert '"--file-share"' in text
    assert "--flags-file=" in text
    assert "10.30.0.0/24" in text
    assert "--no-service-account" in prepare
    assert "--no-scopes" in prepare
    assert "trap cleanup EXIT" in prepare
    assert "Could not delete" in prepare
    assert "--max-run-duration=30m" in prepare
    assert "--instance-termination-action=DELETE" in prepare
    assert '--subnet="$SUBNET"' in prepare


def test_optional_template_linters_if_installed():
    if shutil.which("az"):
        subprocess.run(
            ["az", "bicep", "build", "--file", str(AZURE_BICEP), "--stdout"],
            check=True,
            capture_output=True,
            text=True,
        )
    cfn = shutil.which("cfn-lint")
    if cfn:
        result = subprocess.run([cfn, str(AWS_TEMPLATE)], capture_output=True, text=True)
        assert result.returncode in {0, 4}, result.stdout + result.stderr
    if shutil.which("shellcheck"):
        subprocess.run(["shellcheck", str(GCP_SCRIPT)], check=True, capture_output=True, text=True)
