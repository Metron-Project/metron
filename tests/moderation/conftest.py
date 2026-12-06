import pytest
from django.utils import timezone

from comicsdb.models import Creator, Issue, Publisher, Series
from comicsdb.models.credits import Role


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
