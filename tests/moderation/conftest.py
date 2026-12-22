import contextlib
from http import HTTPStatus

import pytest
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone
from simple_history.models import HistoricalRecords

from comicsdb.models import Arc, Character, Creator, Credits, Issue, Publisher, Series
from comicsdb.models.credits import Role
from moderation import conf, held
from moderation.models import ChangeSet, Tier
from moderation.services import get_profile, recalculate_tier
from notifications.models import Notification
from tests.moderation.helpers import client_for, gif, held_changeset, png


@pytest.fixture
def publisher(create_user):
    user = create_user()
    return Publisher.objects.create(
        name="DC Comics", slug="dc-comics", edited_by=user, created_by=user
    )


@pytest.fixture
def series(create_user, publisher, single_issue_type):
    user = create_user()
    return Series.objects.create(
        name="Final Crisis",
        slug="final-crisis",
        publisher=publisher,
        volume="1",
        year_began=2008,
        series_type=single_issue_type,
        status=Series.Status.COMPLETED,
        edited_by=user,
        created_by=user,
    )


@pytest.fixture
def issue(create_user, series):
    user = create_user()
    return Issue.objects.create(
        series=series,
        number="1",
        slug="final-crisis-1",
        cover_date=timezone.now().date(),
        edited_by=user,
        created_by=user,
    )


@pytest.fixture
def creator(create_user):
    user = create_user()
    return Creator.objects.create(
        name="Grant Morrison", slug="grant-morrison", edited_by=user, created_by=user
    )


@pytest.fixture
def writer(db):
    return Role.objects.create(name="Writer", order=20)


@pytest.fixture
def moderation_on(settings):
    settings.MODERATION_ENABLED = True
    return settings


@pytest.fixture
def user_at(create_user):
    """Create a user whose points and accuracy are the given tier's minimums."""

    def make(tier, **kwargs):
        user = create_user(**kwargs)
        profile = get_profile(user)
        minimums = {t: (points, accuracy) for t, points, accuracy in conf.get("TIERS")}
        profile.points, profile.accuracy = minimums.get(tier, (0, 100))
        recalculate_tier(profile)
        profile.save()
        assert profile.tier == tier
        return user

    return make


@pytest.fixture
def character(create_user):
    user = create_user()
    return Character.objects.create(
        name="Superman", slug="superman", edited_by=user, created_by=user
    )


@pytest.fixture
def artist(db):
    return Role.objects.create(name="Artist", order=30)


def loaded_base(client, obj):
    """``held.BASE_FIELD``'s value in ``obj``'s edit form, as opened by ``client``, or
    ``""`` if it isn't offered (e.g. while a change to it is pending).
    """
    url_name = f"{obj._meta.model_name}:update"
    page = client.get(reverse(url_name, kwargs={"slug": obj.slug}))
    form = page.context.get("form") if page.context else None
    if form is None or held.BASE_FIELD not in form.fields:
        return ""
    return form[held.BASE_FIELD].value()


def issue_form_data(issue, **fields):
    """POST data for the issue edit form that keeps ``issue`` as it is, plus ``fields``."""
    return {
        "series": issue.series.pk,
        "number": issue.number,
        "cover_date": issue.cover_date,
        "rating": issue.rating_id,
        "title": issue.title,
        "desc": issue.desc,
        "characters": [c.pk for c in issue.characters.all()],
        **{
            f"{prefix}-{field}": "0"
            for prefix in ("credits", "variants", "attribution")
            for field in ("TOTAL_FORMS", "INITIAL_FORMS")
        },
        **fields,
    }


@pytest.fixture
def edit_issue(client):
    """POST the issue edit form as the logged-in client; return the response."""

    def post(issue, **fields):
        issue.refresh_from_db()
        response = client.post(
            reverse("issue:update", kwargs={"slug": issue.slug}),
            data=issue_form_data(issue, **fields),
        )
        # On a validation error the form is shown again: report its errors.
        assert response.status_code == HTTPStatus.FOUND, response.context["form"].errors
        return response

    return post


@pytest.fixture
def website_request(moderation_on, rf, user_at):
    """Make history records look like they were written during a T1 user's request."""
    request = rf.post("/issue/some-issue/update/")
    request.user = user_at(Tier.T1)
    HistoricalRecords.context.request = request
    yield request
    # A test client request in the test also clears it (HistoryRequestMiddleware).
    with contextlib.suppress(AttributeError):
        del HistoricalRecords.context.request


@pytest.fixture
def contributor(auto_login_user, user_at):
    _client, user = auto_login_user(user_at(Tier.T1))
    return user


@pytest.fixture
def reviewer(user_at):
    return user_at(Tier.T2)


@pytest.fixture
def other_creator(create_user):
    user = create_user()
    return Creator.objects.create(
        name="Walter Simonson", slug="walter-simonson", edited_by=user, created_by=user
    )


@pytest.fixture
def credited_issue(issue, creator, other_creator, writer):
    """``issue`` with two credits, both made before any review began."""
    for credit_creator in (creator, other_creator):
        Credits.objects.create(issue=issue, creator=credit_creator).role.add(writer)
    return issue


@pytest.fixture
def big_edit(moderation_on, contributor, edit_issue, credited_issue, creator, other_creator):
    """The contributor rewrites the issue's description, adds a character, changes one
    credit's roles, deletes the other and adds a third.
    """

    def run(character, writer, artist):
        changed = Credits.objects.get(issue=credited_issue, creator=creator)
        deleted = Credits.objects.get(issue=credited_issue, creator=other_creator)
        new_creator = Creator.objects.create(
            name="New Creator", slug="new-creator", edited_by=contributor, created_by=contributor
        )
        edit_issue(
            credited_issue,
            desc="Wrong description",
            characters=[character.pk],
            **{
                "credits-TOTAL_FORMS": "3",
                "credits-INITIAL_FORMS": "2",
                "credits-0-id": changed.pk,
                "credits-0-issue": credited_issue.pk,
                "credits-0-creator": creator.pk,
                "credits-0-role": [artist.pk],
                "credits-1-id": deleted.pk,
                "credits-1-issue": credited_issue.pk,
                "credits-1-creator": other_creator.pk,
                "credits-1-role": [writer.pk],
                "credits-1-DELETE": "on",
                "credits-2-creator": new_creator.pk,
                "credits-2-role": [writer.pk],
            },
        )
        return changed, deleted, new_creator

    return run


@pytest.fixture
def arc_with_image(settings, tmp_path, create_user):
    settings.MEDIA_ROOT = str(tmp_path)
    user = create_user()
    return Arc.objects.create(
        name="Final Crisis",
        slug="final-crisis",
        image=gif("good.gif"),
        edited_by=user,
        created_by=user,
    )


# Held changes.


@pytest.fixture
def media(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    return tmp_path


@pytest.fixture
def t0_user(moderation_on, user_at):
    return user_at(Tier.T0, username="newcomer")


@pytest.fixture
def t0_client(t0_user):
    return client_for(t0_user)


@pytest.fixture
def submit_issue_edit(t0_client):
    """Open the issue edit form as the T0 user and POST it; return the response.

    The form's base (``held.BASE_FIELD``) is sent as the page gave it, unless ``fields``
    sets it.
    """

    def post(issue, files=None, **fields):
        issue.refresh_from_db()
        url = reverse("issue:update", kwargs={"slug": issue.slug})
        data = {held.BASE_FIELD: loaded_base(t0_client, issue), **issue_form_data(issue, **fields)}
        if files:
            data.update(files)
        return t0_client.post(url, data=data)

    return post


@pytest.fixture
def held_with_image(media, submit_issue_edit, issue):
    submit_issue_edit(
        issue,
        files={"variants-0-image": png()},
        **{
            "variants-TOTAL_FORMS": "1",
            "variants-INITIAL_FORMS": "0",
            "variants-0-name": "Virgin Cover",
        },
    )
    changeset = held_changeset()
    [pending] = changeset.files.values()
    return changeset, pending


@pytest.fixture
def make_stale_changeset(user_at):
    """Make a changeset whose model no longer exists (a stale content type), by default
    an approved live one by a T1 contributor, reviewed by a T2.
    """
    gone = ContentType.objects.get_or_create(app_label="comicsdb", model="gonemodel")[0]

    def make(**fields):
        defaults = {
            "content_type": gone,
            "object_id": 1,
            "mode": ChangeSet.Mode.LIVE,
            "status": ChangeSet.Status.APPROVED,
        }
        if "contributor" not in fields:
            defaults["contributor"] = user_at(Tier.T1)
        if "reviewer" not in fields:
            defaults["reviewer"] = user_at(Tier.T2)
        return ChangeSet.objects.create(**{**defaults, **fields})

    return make


@pytest.fixture
def make_raw_notification(create_user):
    """Write a notification as ``notify()`` never would, unchecked: to test that a bad
    row can't break the notifications page.
    """

    def make(**fields):
        if "recipient" not in fields:
            fields["recipient"] = create_user()
        return Notification.objects.create(**fields)

    return make
