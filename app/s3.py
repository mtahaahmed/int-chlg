import logging
import os
from datetime import datetime

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)


class S3Client:
    def __init__(self):
        bucket = os.getenv("S3_BUCKET_NAME")
        if not bucket:
            raise ValueError("S3_BUCKET_NAME environment variable is required")
        self.bucket = bucket
        # boto3 credential chain (in order):
        #   1. AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY env vars
        #   2. ~/.aws/credentials shared credentials file
        #   3. IAM instance/task role (EC2, ECS, Lambda) — no credentials needed
        self.client = boto3.client("s3")

    def upload(self, content: bytes, filename: str) -> str:
        key = f"csv/{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}_{filename}"
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=content,
            ContentType="text/csv",
            ContentDisposition=f'attachment; filename="{filename}"',
        )
        logger.info("Uploaded %s → s3://%s/%s", filename, self.bucket, key)
        return key

    def configure_glacier_lifecycle(self):
        """Apply lifecycle rule: transition csv/ objects to Glacier after 30 days."""
        try:
            self.client.put_bucket_lifecycle_configuration(
                Bucket=self.bucket,
                LifecycleConfiguration={
                    "Rules": [
                        {
                            "ID": "csv-to-glacier",
                            "Status": "Enabled",
                            "Filter": {"Prefix": "csv/"},
                            "Transitions": [
                                {"Days": 30, "StorageClass": "GLACIER"}
                            ],
                        }
                    ]
                },
            )
            logger.info("Glacier lifecycle policy applied to bucket %s", self.bucket)
        except ClientError as e:
            logger.warning("Could not set lifecycle policy: %s", e)
