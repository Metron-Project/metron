import contextlib
from http import HTTPStatus

import pytest
from django.urls import reverse
from django.utils import timezone
from simple_history.models import HistoricalRecords

from comicsdb.models import Character, Creator, Issue, Publisher, Series
from comicsdb.models.credits import Role
from moderation import conf
from moderation.models import Tier
from moderation.services import get_profile, recalculate_tier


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
