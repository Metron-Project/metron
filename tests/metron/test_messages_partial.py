"""The site's messages: which go away on their own."""

import pytest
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
