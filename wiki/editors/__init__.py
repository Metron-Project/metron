from functools import cache

from django.urls import get_callable

from wiki.conf import settings


@cache
def get_editor_class():
    return get_callable(settings.EDITOR)


@cache
def get_editor():
    return get_editor_class()()
