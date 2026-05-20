import logging
import os
from datetime import datetime

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

APP_ENV = os.getenv("APP_ENV", "dev").lower()


class S3NotConfiguredError(Exception):
    pass


class S3Client:
    def __init__(self):
        self.bucket = os.getenv("S3_BUCKET_NAME", "")
        self.enabled = bool(self.bucket)

        if not self.enabled:
            if APP_ENV == "prod":
                raise RuntimeError(
                    "[prod] S3_BUCKET_NAME is required in production. "
                    "Set S3_BUCKET_NAME and ensure AWS credentials are available."
                )
            logger.warning(
                "S3_BUCKET_NAME not set — S3 upload disabled. "
                "Set APP_ENV=prod to make this a hard failure."
            )
            self.client = None
            return

        # boto3 credential chain:
        #   1. AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY env vars
        #   2. ~/.aws/credentials shared credentials file
        #   3. IAM instance/task role (EC2, ECS, Lambda) — no credentials needed
        self.client = boto3.client("s3")

        if APP_ENV == "prod":
            self._verify_connection()

    def _verify_connection(self):
        """Verify bucket exists and credentials are valid. Hard-fails in prod."""
        try:
            self.client.head_bucket(Bucket=self.bucket)
            logger.info("[prod] S3 connection verified — bucket: %s", self.bucket)
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code == "404":
                raise RuntimeError(
                    f"[prod] S3 bucket '{self.bucket}' does not exist."
                ) from e
            elif code in ("403", "401"):
                raise RuntimeError(
                    f"[prod] Access denied to S3 bucket '{self.bucket}'. "
                    "Check AWS credentials and IAM permissions."
                ) from e
            else:
                raise RuntimeError(
                    f"[prod] Cannot reach S3 bucket '{self.bucket}': {e}"
                ) from e
        except Exception as e:
            raise RuntimeError(f"[prod] S3 connectivity check failed: {e}") from e

    def upload(self, content: bytes, filename: str) -> str:
        if not self.enabled:
            raise S3NotConfiguredError("S3_BUCKET_NAME is not configured")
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
        if not self.enabled:
            logger.info("S3 not configured — skipping Glacier lifecycle setup")
            return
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
