from jobkb.adapters.blob.base import BlobStore
from jobkb.adapters.blob.local_fs import LocalFsBlobStore
from jobkb.adapters.blob.s3 import S3BlobStore
from jobkb.config import Settings


def build_blob_store(settings: Settings) -> BlobStore:
    if settings.blob_backend == "filesystem":
        return LocalFsBlobStore(settings.blob_fs_root)

    return S3BlobStore(
        bucket=settings.s3_bucket,
        region=settings.s3_region,
        endpoint_url=settings.s3_endpoint_url,
        public_endpoint_url=settings.s3_public_endpoint_url,
        access_key_id=(
            settings.s3_access_key_id.get_secret_value() if settings.s3_access_key_id else None
        ),
        secret_access_key=(
            settings.s3_secret_access_key.get_secret_value()
            if settings.s3_secret_access_key
            else None
        ),
        force_path_style=settings.s3_force_path_style,
    )
