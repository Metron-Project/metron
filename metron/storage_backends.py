import posixpath
import uuid
from datetime import datetime
from pathlib import PurePosixPath

from django.utils.deconstruct import deconstructible
from storages.backends.s3boto3 import S3Boto3Storage


@deconstructible
class UniqueUploadTo:
    """``upload_to`` that names each upload with a UUID, keeping only its extension.

    MediaStorage overwrites files with the same name, so names taken from the uploader would
    let one object's image replace another's.
    """

    def __init__(self, path: str) -> None:
        self.path = path

    def __call__(self, instance, filename: str) -> str:
        name = uuid.uuid4().hex + PurePosixPath(filename).suffix.lower()
        return posixpath.join(datetime.now().strftime(self.path), name)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, UniqueUploadTo) and self.path == other.path

    def __hash__(self) -> int:
        return hash(self.path)


class MediaStorage(S3Boto3Storage):
    location = "media"
    file_overwrite = True


class TemporaryUploadStorage(S3Boto3Storage):
    """Private storage for files heggra holds until their form is saved.

    AWS_S3_OBJECT_PARAMETERS makes every object public-read, so it's replaced here. heggra serves
    previews through its own view, so these files never need a public URL.
    """

    location = "uploads"
    default_acl = "private"
    object_parameters = {}
    custom_domain = None
    querystring_auth = True
