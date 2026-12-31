import os
from contextlib import closing, contextmanager
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


_REQUIRED_SETTINGS = (
    "AWS_ENDPOINT_URL_S3", "AWS_REGION", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
)
_MAX_PARTS = 10_000
_MAX_URL_LIFETIME = 7 * 24 * 60 * 60


def is_configured() -> bool:
    return all(os.environ.get(name, "").strip() for name in _REQUIRED_SETTINGS)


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


def _object_params(bucket: str, key: str) -> dict:
    if not bucket.strip() or not key.strip():
        raise ValueError("Bucket and object key are required")
    return {"Bucket": bucket, "Key": key}


def _upload_params(bucket: str, key: str, upload_id: str) -> dict:
    if not upload_id.strip():
        raise ValueError("Upload ID is required")
    return {**_object_params(bucket, key), "UploadId": upload_id}


def put_object(bucket: str, key: str, data: bytes, content_type: str) -> None:
    client_params = _object_params(bucket, key)
    client().put_object(**client_params, Body=data, ContentType=content_type)


def delete_object(bucket: str, key: str) -> None:
    params = _object_params(bucket, key)
    client().delete_object(**params)


def get_object(bucket: str, key: str) -> bytes | None:
    params = _object_params(bucket, key)
    try:
        result = client().get_object(**params)
    except ClientError as error:
        if error.response["Error"]["Code"] in {"NoSuchKey", "NotFound", "404"}:
            return None
        raise

    with closing(result["Body"]) as body:
        return body.read()


def head_object(bucket: str, key: str) -> dict | None:
    try:
        return client().head_object(**_object_params(bucket, key))
    except ClientError as error:
        if error.response["Error"]["Code"] in {"NoSuchKey", "NotFound", "404"}:
            return None
        raise


@contextmanager
def open_object(bucket: str, key: str, *, etag: str):
    result = client().get_object(**_object_params(bucket, key), IfMatch=etag)
    with closing(result["Body"]) as body:
        yield body


def _presign(operation: str, params: dict, expires_in: int) -> str:
    if type(expires_in) is not int or not 1 <= expires_in <= _MAX_URL_LIFETIME:
        raise ValueError("URL lifetime must be between 1 and 604800 seconds")
    return client().generate_presigned_url(operation, Params=params, ExpiresIn=expires_in)


def presign_put(
    bucket: str, key: str, content_type: str, *, expires_in: int = 900,
    content_length: int | None = None, create_only: bool = False,
) -> str:
    params = {**_object_params(bucket, key), "ContentType": content_type}
    if content_length is not None:
        params["ContentLength"] = content_length
    if create_only:
        params["IfNoneMatch"] = "*"
    return _presign("put_object", params, expires_in)


def presign_get(bucket: str, key: str, *, expires_in: int = 900) -> str:
    return _presign("get_object", _object_params(bucket, key), expires_in)


def create_multipart_upload(bucket: str, key: str, content_type: str) -> str:
    params = _object_params(bucket, key)
    return client().create_multipart_upload(**params, ContentType=content_type)["UploadId"]


def _validate_part_number(part_number: int) -> None:
    if type(part_number) is not int or not 1 <= part_number <= _MAX_PARTS:
        raise ValueError("Part number must be between 1 and 10000")


def presign_upload_part(
    bucket: str, key: str, upload_id: str, part_number: int, *, expires_in: int = 900,
    content_length: int | None = None,
) -> str:
    _validate_part_number(part_number)
    params = {**_upload_params(bucket, key, upload_id), "PartNumber": part_number}
    if content_length is not None:
        params["ContentLength"] = content_length
    return _presign("upload_part", params, expires_in)


def complete_multipart_upload(
    bucket: str, key: str, upload_id: str, parts: list[dict], *, create_only: bool = False,
) -> dict:
    params = _upload_params(bucket, key, upload_id)
    if not parts:
        raise ValueError("At least one uploaded part is required")
    previous_number = 0
    for part in parts:
        number = part.get("PartNumber")
        _validate_part_number(number)
        etag = part.get("ETag")
        if number <= previous_number or not isinstance(etag, str) or not etag.strip():
            raise ValueError("Uploaded parts require ascending, unique numbers and ETags")
        previous_number = number
    if create_only:
        params["IfNoneMatch"] = "*"
    return client().complete_multipart_upload(**params, MultipartUpload={"Parts": parts})


def abort_multipart_upload(bucket: str, key: str, upload_id: str) -> None:
    params = _upload_params(bucket, key, upload_id)
    client().abort_multipart_upload(**params)


def put_image(bucket: str, key: str, data: bytes) -> None:
    put_object(bucket, key, data, "image/png")


def delete_image(bucket: str, key: str) -> None:
    delete_object(bucket, key)


def get_image(bucket: str, key: str) -> bytes | None:
    return get_object(bucket, key)
