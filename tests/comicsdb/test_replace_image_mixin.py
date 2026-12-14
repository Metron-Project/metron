"""The queries ReplaceImageMixin's save() takes to find the image it replaces."""

from django.db import connection
from django.test.utils import CaptureQueriesContext

from comicsdb.models import Arc, Issue
from tests.comicsdb.helpers import make_issue


def _image_lookups(ctx, table):
    """The queries that read just the stored image of one ``table`` row."""
    # Only compared with the captured SQL, never run.
    lookup = f'SELECT "{table}"."image" AS "image" FROM "{table}" WHERE "{table}"."id" = '  # noqa: S608
    return [q["sql"] for q in ctx.captured_queries if q["sql"].startswith(lookup)]


def test_creating_an_object_does_not_look_up_its_old_image(create_user):
    user = create_user()
    with CaptureQueriesContext(connection) as ctx:
        Arc.objects.create(name="New Arc", edited_by=user, created_by=user)
    assert _image_lookups(ctx, "comicsdb_arc") == []


def test_saving_without_the_image_does_not_look_it_up(fc_arc):
    fc_arc.desc = "Changed"
    with CaptureQueriesContext(connection) as ctx:
        fc_arc.save(update_fields=["desc"])
    assert _image_lookups(ctx, "comicsdb_arc") == []


def test_saving_an_issue_looks_up_its_image_once(create_user, fc_series):
    issue = make_issue(fc_series, 1, create_user())
    Issue.objects.filter(pk=issue.pk).update(image="issue/cover.jpg", cover_hash="ff00ff00ff00ff00")
    issue.refresh_from_db()

    issue.title = "Changed"
    with CaptureQueriesContext(connection) as ctx:
        issue.save()

    # One read, shared by save() and the cover hash; the unchanged cover isn't re-hashed.
    assert len(_image_lookups(ctx, "comicsdb_issue")) == 1
    issue.refresh_from_db()
    assert issue.cover_hash == "ff00ff00ff00ff00"


def test_update_fields_may_be_a_generator(create_user, fc_series):
    """update_fields is read once, so a generator still reaches Model.save() whole."""
    issue = make_issue(fc_series, 1, create_user())
    issue.title = "New title"
    issue.desc = "New desc"

    issue.save(update_fields=(field for field in ["title", "desc"]))

    issue.refresh_from_db()
    assert (issue.title, issue.desc) == ("New title", "New desc")
