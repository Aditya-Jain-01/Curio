import os
from contextlib import closing
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


@lru_cache(maxsize=1)
def client():
    return boto3.client(
        "s3",
        endpoint_url=os.environ["AWS_ENDPOINT_URL_S3"],
        region_name=os.environ["AWS_REGION"],
        aws_access_key_id=os.environ["AWS_ACCESS_KEY_ID"],
        aws_secret_access_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        config=Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            connect_timeout=10,
            read_timeout=15,
            retries={"total_max_attempts": 2},
        ),
    )


def put_image(bucket: str, key: str, data: bytes) -> None:
    client().put_object(Bucket=bucket, Key=key, Body=data, ContentType="image/png")


def delete_image(bucket: str, key: str) -> None:
    client().delete_object(Bucket=bucket, Key=key)


def get_image(bucket: str, key: str) -> bytes | None:
    try:
        result = client().get_object(Bucket=bucket, Key=key)
    except ClientError as error:
        if error.response["Error"]["Code"] in {"NoSuchKey", "NotFound", "404"}:
            return None
        raise

    with closing(result["Body"]) as body:
        return body.read()
