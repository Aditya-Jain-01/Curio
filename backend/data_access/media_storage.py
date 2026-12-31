from botocore.exceptions import ClientError

from . import local_storage, object_storage


def read(asset, key=None):
    key = key or asset["storage_key"]
    if asset["object_bucket"]:
        return object_storage.get_object(asset["object_bucket"], key)
    path = local_storage.get_image_path(key)
    return local_storage.read_image(path) if path is not None else None


def write_thumbnail(asset, key, data):
    if asset["object_bucket"]:
        object_storage.put_object(asset["object_bucket"], key, data, "image/webp")
    else:
        local_storage.write_object(key, data)


def delete_abandoned_upload(reservation):
    bucket, key, upload_id = (
        reservation["object_bucket"], reservation["object_key"], reservation["upload_id"],
    )
    if not bucket:
        local_storage.delete_object(key)
        return
    if upload_id:
        try:
            object_storage.abort_multipart_upload(bucket, key, upload_id)
        except ClientError as error:
            if error.response["Error"]["Code"] not in {"NoSuchUpload", "404"}:
                raise
    object_storage.delete_object(bucket, key)
