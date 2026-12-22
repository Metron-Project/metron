"""The site's messages: which go away on their own."""

import re

import pytest
from django.conf import settings
from django.contrib.messages import constants
from django.contrib.messages.storage.base import Message
from django.template.loader import render_to_string


def render(level, extra_tags=""):
    message = Message(level, "Something happened.", extra_tags=extra_tags)
    return render_to_string("partials/messages.html", {"messages": [message]})


@pytest.mark.parametrize("level", [constants.SUCCESS, constants.INFO, constants.DEBUG])
def test_success_and_info_messages_go_away_on_their_own(level):
    assert "data-auto-dismiss" in render(level)


@pytest.mark.parametrize("level", [constants.WARNING, constants.ERROR])
def test_warnings_and_errors_stay_until_closed(level):
    # E.g. the wiki's warning that an article's text wasn't saved.
    assert "data-auto-dismiss" not in render(level)


def test_an_extra_tag_does_not_change_it():
    assert "data-auto-dismiss" not in render(constants.WARNING, extra_tags="wiki")
    assert "data-auto-dismiss" in render(constants.SUCCESS, extra_tags="wiki")


def test_messages_use_soft_colours():
    # Theme-aware soft colours, not Bulma's is-light, which is faint and ignores dark mode.
    content = render(constants.SUCCESS)

    assert "notification is-success is-soft" in content
    assert "is-light" not in content


def test_a_debug_message_is_shown_as_info():
    assert "notification is-info is-soft" in render(constants.DEBUG)


def test_the_stylesheet_has_every_soft_colour():
    css = (settings.BASE_DIR / "static/site/css/base.css").read_text()

    for colour in ("primary", "link", "info", "success", "warning", "danger"):
        assert f".notification.is-soft.is-{colour} {{" in css
        assert f"var(--bulma-{colour}-soft-invert)" in css


def test_no_template_uses_a_light_notification():
    pattern = re.compile(r'class="[^"]*\bnotification\b[^"]*\bis-light\b')
    offenders = [
        str(path.relative_to(settings.BASE_DIR))
        for path in settings.BASE_DIR.glob("**/templates/**/*.html")
        if ".venv" not in path.parts and pattern.search(path.read_text())
    ]

    assert offenders == []
