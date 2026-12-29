"""Create a uniquely named Filestore backup when Cloud Scheduler calls this function."""

import json
import os
import time

import functions_framework
import google.auth
from google.auth.transport.requests import AuthorizedSession


@functions_framework.http
def create_backup(request):
    project = os.environ["PROJECT_ID"]
    region = os.environ["BACKUP_REGION"]
    instance_location = os.environ["INSTANCE_LOCATION"]
    instance = os.environ["INSTANCE_NAME"]
    share = os.environ["SHARE_NAME"]
    backup_id = "signops-" + time.strftime("%Y%m%d-%H%M%S")
    url = (
        f"https://file.googleapis.com/v1/projects/{project}/locations/{region}"
        f"/backups?backupId={backup_id}"
    )
    credentials, _ = google.auth.default()
    session = AuthorizedSession(credentials)
    response = session.post(
        url,
        headers={"Content-Type": "application/json"},
        data=json.dumps(
            {
                "sourceInstance": (
                    f"projects/{project}/locations/{instance_location}/instances/{instance}"
                ),
                "sourceFileShare": share,
            }
        ),
        timeout=60,
    )
    if response.status_code >= 300:
        raise RuntimeError(response.text)
    return f"Backup {backup_id} started", 200
