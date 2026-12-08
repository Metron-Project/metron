"""Helpers shared by the review tests."""

from io import BytesIO

from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError
from django.test import Client
from PIL import Image

from moderation.models import ChangeSet


def changeset_for(obj):
    return ChangeSet.objects.get(
        content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk
    )


def role_ids(credit):
    return set(credit.role.values_list("pk", flat=True))


def gif(name):
    return SimpleUploadedFile(name, b"not really a gif", content_type="image/gif")


def replace_image(arc, callbacks_capture):
    with callbacks_capture(execute=True):
        arc.image = gif("wrong.gif")
        arc.save()
    return changeset_for(arc)


class _DeadlockError(Exception):
    sqlstate = "40P01"


def deadlock(*args, **kwargs):
    """Raise the error Django gives for a Postgres deadlock."""
    error = OperationalError("deadlock detected")
    error.__cause__ = _DeadlockError()
    raise error


def png(name="cover.png"):
    image = BytesIO()
    Image.new("RGB", (2, 2), "red").save(image, format="PNG")
    return SimpleUploadedFile(name, image.getvalue(), content_type="image/png")


def client_for(user):
    client = Client()
    client.force_login(user)
    return client


def credit_fields(creator, role):
    return {
        "credits-TOTAL_FORMS": "1",
        "credits-INITIAL_FORMS": "0",
        "credits-0-creator": creator.pk,
        "credits-0-role": [role.pk],
    }


def held_changeset():
    return ChangeSet.objects.get(mode=ChangeSet.Mode.HELD)
