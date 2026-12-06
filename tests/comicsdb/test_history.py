"""Tests for django-simple-history integration."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.db.models import F
from django.test import RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from comicsdb import history_diff
from comicsdb.models import (
    Arc,
    Attribution,
    Character,
    Creator,
    Credits,
    Genre,
    Imprint,
    Issue,
    Publisher,
    Series,
    Team,
    Universe,
)
from comicsdb.models.credits import Role
from comicsdb.models.rating import Rating
from comicsdb.models.variant import Variant
from comicsdb.views.universe import UniverseHistory

User = get_user_model()


# Basic History Creation Tests


def test_publisher_history_created_on_save(create_user):
    """Test that a historical record is created when a Publisher is saved."""
    user = create_user()
    publisher = Publisher.objects.create(
        name="Test Publisher",
        slug="test-publisher",
        created_by=user,
        edited_by=user,
    )

    assert publisher.history.count() == 1
    history_record = publisher.history.first()
    assert history_record.name == "Test Publisher"
    assert history_record.history_type == "+"  # Created


def test_creator_history_created_on_save(create_user):
    """Test that a historical record is created when a Creator is saved."""
    user = create_user()
    creator = Creator.objects.create(
        name="John Doe",
        slug="john-doe",
        created_by=user,
        edited_by=user,
    )

    assert creator.history.count() == 1
    history_record = creator.history.first()
    assert history_record.name == "John Doe"
    assert history_record.history_type == "+"


def test_arc_history_created_on_save(create_user):
    """Test that a historical record is created when an Arc is saved."""
    user = create_user()
    arc = Arc.objects.create(
        name="Test Arc",
        slug="test-arc",
        created_by=user,
        edited_by=user,
    )

    assert arc.history.count() == 1
    history_record = arc.history.first()
    assert history_record.name == "Test Arc"
    assert history_record.history_type == "+"


def test_universe_history_created_on_save(create_user, dc_comics):
    """Test that a historical record is created when a Universe is saved."""
    user = create_user()
    universe = Universe.objects.create(
        name="Test Universe",
        slug="test-universe",
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    assert universe.history.count() == 1
    history_record = universe.history.first()
    assert history_record.name == "Test Universe"
    assert history_record.history_type == "+"


def test_genre_history_created_on_save(db):
    """Test that a historical record is created when a Genre is saved."""
    genre = Genre.objects.create(name="Science Fiction")

    assert genre.history.count() == 1
    history_record = genre.history.first()
    assert history_record.name == "Science Fiction"
    assert history_record.history_type == "+"


def test_imprint_history_created_on_save(create_user, dc_comics):
    """Test that a historical record is created when an Imprint is saved."""
    user = create_user()
    imprint = Imprint.objects.create(
        name="Test Imprint",
        slug="test-imprint",
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    assert imprint.history.count() == 1
    history_record = imprint.history.first()
    assert history_record.name == "Test Imprint"
    assert history_record.history_type == "+"


# Field Change Tracking Tests


def test_publisher_name_change_tracked(create_user):
    """Test that changing a Publisher name creates a new historical record."""
    user = create_user()
    publisher = Publisher.objects.create(
        name="Original Name",
        slug="original-name",
        created_by=user,
        edited_by=user,
    )

    # Change the name
    publisher.name = "Updated Name"
    publisher.save()

    assert publisher.history.count() == 2
    latest_history = publisher.history.first()
    assert latest_history.name == "Updated Name"
    assert latest_history.history_type == "~"  # Modified

    oldest_history = publisher.history.last()
    assert oldest_history.name == "Original Name"
    assert oldest_history.history_type == "+"


def test_creator_description_change_tracked(create_user):
    """Test that changing a Creator description creates a new historical record."""
    user = create_user()
    creator = Creator.objects.create(
        name="Jane Doe",
        slug="jane-doe",
        desc="Original description",
        created_by=user,
        edited_by=user,
    )

    creator.desc = "Updated description"
    creator.save()

    assert creator.history.count() == 2
    latest_history = creator.history.first()
    assert latest_history.desc == "Updated description"
    assert latest_history.history_type == "~"


def test_multiple_field_changes_tracked(create_user):
    """Test that multiple field changes are tracked in a single update."""
    user = create_user()
    publisher = Publisher.objects.create(
        name="Test Publisher",
        slug="test-publisher",
        desc="Original",
        created_by=user,
        edited_by=user,
    )

    publisher.name = "New Name"
    publisher.desc = "New Description"
    publisher.save()

    assert publisher.history.count() == 2
    latest_history = publisher.history.first()
    assert latest_history.name == "New Name"
    assert latest_history.desc == "New Description"


def test_multiple_sequential_changes_tracked(create_user):
    """Test that multiple sequential changes create separate history records."""
    user = create_user()
    arc = Arc.objects.create(
        name="Version 1",
        slug="version-1",
        created_by=user,
        edited_by=user,
    )

    arc.name = "Version 2"
    arc.save()

    arc.name = "Version 3"
    arc.save()

    arc.name = "Version 4"
    arc.save()

    assert arc.history.count() == 4

    # Verify the history in reverse chronological order
    history_records = list(arc.history.all())
    assert history_records[0].name == "Version 4"
    assert history_records[1].name == "Version 3"
    assert history_records[2].name == "Version 2"
    assert history_records[3].name == "Version 1"


# M2M History Tracking Tests


def test_character_creators_m2m_tracked(create_user, john_byrne, walter_simonson):
    """Test that adding creators to a Character is tracked in history."""
    user = create_user()
    character = Character.objects.create(
        name="Test Hero",
        slug="test-hero",
        created_by=user,
        edited_by=user,
    )

    # Add creators
    character.creators.add(john_byrne)
    assert character.history.count() == 2  # Create + M2M change

    character.creators.add(walter_simonson)
    assert character.history.count() == 3  # Previous + new M2M change


def test_character_teams_m2m_tracked(create_user, teen_titans, avengers):
    """Test that adding teams to a Character is tracked in history."""
    user = create_user()
    character = Character.objects.create(
        name="Test Hero",
        slug="test-hero",
        created_by=user,
        edited_by=user,
    )

    character.teams.add(teen_titans)
    assert character.history.count() == 2

    character.teams.add(avengers)
    assert character.history.count() == 3


def test_character_universes_m2m_tracked(create_user, earth_2_universe):
    """Test that adding universes to a Character is tracked in history."""
    user = create_user()
    character = Character.objects.create(
        name="Test Hero",
        slug="test-hero",
        created_by=user,
        edited_by=user,
    )

    character.universes.add(earth_2_universe)
    assert character.history.count() == 2


def test_team_creators_m2m_tracked(create_user, john_byrne):
    """Test that adding creators to a Team is tracked in history."""
    user = create_user()
    team = Team.objects.create(
        name="Test Team",
        slug="test-team",
        created_by=user,
        edited_by=user,
    )

    team.creators.add(john_byrne)
    assert team.history.count() == 2


def test_series_genres_m2m_tracked(create_user, dc_comics, single_issue_type):
    """Test that adding genres to a Series is tracked in history."""
    user = create_user()
    genre = Genre.objects.create(name="Action")

    series = Series.objects.create(
        name="Test Series",
        slug="test-series",
        sort_name="Test Series",
        volume=1,
        year_began=2024,
        series_type=single_issue_type,
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    series.genres.add(genre)
    assert series.history.count() == 2


def test_issue_arcs_m2m_tracked(create_user, fc_series, fc_arc):
    """Test that adding arcs to an Issue is tracked in history."""
    user = create_user()
    issue = Issue.objects.create(
        series=fc_series,
        number="1",
        slug=f"{fc_series.slug}-1",
        cover_date="2024-01-01",
        created_by=user,
        edited_by=user,
    )

    issue.arcs.add(fc_arc)
    assert issue.history.count() == 2


def test_issue_characters_m2m_tracked(create_user, fc_series, superman):
    """Test that adding characters to an Issue is tracked in history."""
    user = create_user()
    issue = Issue.objects.create(
        series=fc_series,
        number="1",
        slug=f"{fc_series.slug}-1",
        cover_date="2024-01-01",
        created_by=user,
        edited_by=user,
    )

    issue.characters.add(superman)
    assert issue.history.count() == 2


def test_m2m_removal_tracked(create_user, john_byrne):
    """Test that removing M2M relationships is tracked in history."""
    user = create_user()
    character = Character.objects.create(
        name="Test Hero",
        slug="test-hero",
        created_by=user,
        edited_by=user,
    )

    character.creators.add(john_byrne)
    initial_count = character.history.count()

    character.creators.remove(john_byrne)
    assert character.history.count() == initial_count + 1


# User Attribution Tests


def test_history_user_tracked(create_user):
    """Test that the user who made changes is tracked in history."""
    user1 = create_user()
    user2 = create_user()

    publisher = Publisher.objects.create(
        name="Test Publisher",
        slug="test-publisher",
        created_by=user1,
        edited_by=user1,
    )

    # Change made by user2
    publisher.name = "Updated Publisher"
    publisher.edited_by = user2
    publisher.save()

    assert publisher.history.count() == 2

    latest_history = publisher.history.first()
    assert latest_history.edited_by == user2

    oldest_history = publisher.history.last()
    assert oldest_history.created_by == user1


def test_different_users_create_separate_history(create_user):
    """Test that changes by different users create separate history records."""
    user1 = create_user()
    user2 = create_user()
    user3 = create_user()

    arc = Arc.objects.create(
        name="Test Arc",
        slug="test-arc",
        created_by=user1,
        edited_by=user1,
    )

    arc.desc = "Updated by user 2"
    arc.edited_by = user2
    arc.save()

    arc.desc = "Updated by user 3"
    arc.edited_by = user3
    arc.save()

    assert arc.history.count() == 3

    history_records = list(arc.history.all())
    assert history_records[0].edited_by == user3
    assert history_records[1].edited_by == user2
    assert history_records[2].created_by == user1


# History Deletion Tests


def test_publisher_deletion_tracked(create_user):
    """Test that deleting a Publisher creates a deletion history record."""
    user = create_user()
    publisher = Publisher.objects.create(
        name="To Be Deleted",
        slug="to-be-deleted",
        created_by=user,
        edited_by=user,
    )

    publisher_id = publisher.id
    publisher.delete()

    # History should still exist after deletion
    from comicsdb.models.publisher import HistoricalPublisher  # noqa: PLC0415

    deletion_record = HistoricalPublisher.objects.filter(id=publisher_id).first()
    assert deletion_record is not None
    assert deletion_record.history_type == "-"  # Deleted


def test_creator_deletion_tracked(create_user):
    """Test that deleting a Creator creates a deletion history record."""
    user = create_user()
    creator = Creator.objects.create(
        name="To Be Deleted",
        slug="to-be-deleted",
        created_by=user,
        edited_by=user,
    )

    creator_id = creator.id
    creator.delete()

    from comicsdb.models.creator import HistoricalCreator  # noqa: PLC0415

    deletion_record = HistoricalCreator.objects.filter(id=creator_id).first()
    assert deletion_record is not None
    assert deletion_record.history_type == "-"


# History Retrieval Tests


def test_as_of_date_retrieval(create_user):
    """Test retrieving an object's state as of a specific date."""
    user = create_user()
    publisher = Publisher.objects.create(
        name="Version 1",
        slug="version-1",
        created_by=user,
        edited_by=user,
    )

    # Get the timestamp after first save
    first_save_time = publisher.history.first().history_date

    # Make changes
    publisher.name = "Version 2"
    publisher.save()

    publisher.name = "Version 3"
    publisher.save()

    # Retrieve the state as of the first save
    historical_instance = publisher.history.as_of(first_save_time)
    assert historical_instance.name == "Version 1"


def test_filter_by_history_type(create_user):
    """Test filtering historical records by history type."""
    user = create_user()
    arc = Arc.objects.create(
        name="Test Arc",
        slug="test-arc",
        created_by=user,
        edited_by=user,
    )

    arc.name = "Updated Arc"
    arc.save()

    # Filter for creation records
    created_records = arc.history.filter(history_type="+")
    assert created_records.count() == 1

    # Filter for modification records
    modified_records = arc.history.filter(history_type="~")
    assert modified_records.count() == 1


def test_get_previous_version(create_user):
    """Test getting the previous version of an object."""
    user = create_user()
    creator = Creator.objects.create(
        name="Version 1",
        slug="version-1",
        created_by=user,
        edited_by=user,
    )

    creator.name = "Version 2"
    creator.save()

    creator.name = "Version 3"
    creator.save()

    # Get the most recent history record
    current_history = creator.history.first()

    # Get the previous record
    previous_history = current_history.prev_record
    assert previous_history is not None
    assert previous_history.name == "Version 2"

    # Get the one before that
    initial_history = previous_history.prev_record
    assert initial_history is not None
    assert initial_history.name == "Version 1"


def test_get_next_version(create_user, dc_comics):
    """Test getting the next version of an object."""
    user = create_user()
    universe = Universe.objects.create(
        name="Version 1",
        slug="version-1",
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    universe.name = "Version 2"
    universe.save()

    universe.name = "Version 3"
    universe.save()

    # Get the oldest history record
    oldest_history = universe.history.last()

    # Get the next record
    next_history = oldest_history.next_record
    assert next_history is not None
    assert next_history.name == "Version 2"


# Edge Case Tests


def test_no_change_still_creates_history(create_user):
    """Test that saving without changes still creates a history record."""
    user = create_user()
    publisher = Publisher.objects.create(
        name="Test Publisher",
        slug="test-publisher",
        created_by=user,
        edited_by=user,
    )

    initial_count = publisher.history.count()

    # Save without making changes
    publisher.save()

    # History count should increase
    assert publisher.history.count() == initial_count + 1


def test_null_description_tracked(create_user):
    """Test that null/empty descriptions are properly tracked."""
    user = create_user()
    arc = Arc.objects.create(
        name="Test Arc",
        slug="test-arc",
        desc="",
        created_by=user,
        edited_by=user,
    )

    history = arc.history.first()
    assert history.desc == ""

    arc.desc = "Now has description"
    arc.save()

    latest_history = arc.history.first()
    assert latest_history.desc == "Now has description"


def test_empty_m2m_set_tracked(create_user):
    """Test that creating objects with no M2M relationships is tracked."""
    user = create_user()
    character = Character.objects.create(
        name="Solo Character",
        slug="solo-character",
        created_by=user,
        edited_by=user,
    )

    assert character.history.count() == 1
    assert character.creators.count() == 0
    assert character.teams.count() == 0
    assert character.universes.count() == 0


def test_bulk_m2m_addition(create_user, john_byrne, walter_simonson):
    """Test that bulk M2M additions are tracked."""
    user = create_user()
    character = Character.objects.create(
        name="Test Character",
        slug="test-character",
        created_by=user,
        edited_by=user,
    )

    # Add multiple creators at once
    character.creators.set([john_byrne, walter_simonson])

    # Should create history for the M2M change
    assert character.history.count() == 2


# ForeignKey History Tracking Tests


def test_universe_publisher_fk_tracked(create_user, dc_comics, marvel):
    """Test that changing a Universe's publisher ForeignKey is tracked in history."""
    user = create_user()
    universe = Universe.objects.create(
        name="Test Universe",
        slug="test-universe",
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    # Change the publisher
    universe.publisher = marvel
    universe.save()

    assert universe.history.count() == 2
    latest_history = universe.history.first()
    assert latest_history.history_type == "~"


def test_imprint_publisher_fk_tracked(create_user, dc_comics, marvel):
    """Test that changing an Imprint's publisher ForeignKey is tracked in history."""
    user = create_user()
    imprint = Imprint.objects.create(
        name="Test Imprint",
        slug="test-imprint",
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    # Change the publisher
    imprint.publisher = marvel
    imprint.save()

    assert imprint.history.count() == 2
    latest_history = imprint.history.first()
    assert latest_history.history_type == "~"


def test_issue_series_fk_tracked(create_user, fc_series, single_issue_type, dc_comics):
    """Test that changing an Issue's series ForeignKey is tracked in history."""
    user = create_user()
    issue = Issue.objects.create(
        series=fc_series,
        number="1",
        slug=f"{fc_series.slug}-1",
        cover_date="2024-01-01",
        created_by=user,
        edited_by=user,
    )

    # Create another series and change to it
    new_series = Series.objects.create(
        name="New Series",
        slug="new-series",
        sort_name="New Series",
        volume=1,
        year_began=2024,
        series_type=single_issue_type,
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    issue.series = new_series
    issue.save()

    assert issue.history.count() == 2
    latest_history = issue.history.first()
    assert latest_history.history_type == "~"


def test_issue_rating_fk_tracked(create_user, fc_series):
    """Test that changing an Issue's rating ForeignKey is tracked in history."""
    user = create_user()
    issue = Issue.objects.create(
        series=fc_series,
        number="1",
        slug=f"{fc_series.slug}-1",
        cover_date="2024-01-01",
        created_by=user,
        edited_by=user,
    )

    # Create a new rating and change to it
    new_rating = Rating.objects.create(name="Mature")

    initial_count = issue.history.count()
    issue.rating = new_rating
    issue.save()

    assert issue.history.count() == initial_count + 1


# ForeignKey History View Resolution Tests


def test_history_view_resolves_fk_names(create_user, dc_comics, marvel, no_history_merge):
    """Test that HistoryListView resolves ForeignKey IDs to names."""

    user = create_user()
    universe = Universe.objects.create(
        name="Test Universe",
        slug="test-universe",
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    # Change the publisher
    universe.publisher = marvel
    universe.save()

    # Create a view instance and get context
    factory = RequestFactory()
    request = factory.get(f"/universe/{universe.slug}/history/")
    request.user = user

    view = UniverseHistory()
    view.model = Universe
    view.request = request
    view.kwargs = {"slug": universe.slug}
    view.setup(request, slug=universe.slug)

    # Get the context data
    context = view.get_context_data(object_list=view.get_queryset())

    # Check that we have history records
    history_list = context["history_list"]
    assert len(history_list) >= 2

    # Get the latest history record (which has the change)
    latest_record = history_list[0]
    assert latest_record.delta is not None

    # Find the publisher change in the delta
    publisher_changes = [c for c in latest_record.delta.changes if c.field == "publisher"]
    assert len(publisher_changes) == 1

    change = publisher_changes[0]
    # The values should be resolved to names (strings), not IDs (integers)
    assert isinstance(change.old, str)
    assert isinstance(change.new, str)
    assert change.old == str(dc_comics)
    assert change.new == str(marvel)


def test_history_view_prefetch_fk_names(create_user, dc_comics, marvel, no_history_merge):
    """Test that prefetch_fk_names correctly batches queries."""

    user = create_user()

    # Create multiple universes with publisher changes
    universes = []
    for i in range(3):
        universe = Universe.objects.create(
            name=f"Test Universe {i}",
            slug=f"test-universe-{i}",
            publisher=dc_comics,
            created_by=user,
            edited_by=user,
        )
        universe.publisher = marvel
        universe.save()
        universes.append(universe)

    # Use the first universe for testing
    universe = universes[0]

    factory = RequestFactory()
    request = factory.get(f"/universe/{universe.slug}/history/")
    request.user = user

    view = UniverseHistory()
    view.model = Universe
    view.request = request
    view.kwargs = {"slug": universe.slug}
    view.setup(request, slug=universe.slug)

    # Get queryset and compute deltas
    history_list = list(view.get_queryset())
    for i, record in enumerate(history_list):
        if i < len(history_list) - 1:
            record.delta = record.diff_against(history_list[i + 1])
        else:
            record.delta = None

    fk_cache = history_diff.prefetch_fk_names(history_list)

    # Verify that the cache contains the expected publishers
    cache_key = (Publisher, "publisher")
    assert cache_key in fk_cache
    assert dc_comics.id in fk_cache[cache_key]
    assert marvel.id in fk_cache[cache_key]
    assert fk_cache[cache_key][dc_comics.id] == str(dc_comics)
    assert fk_cache[cache_key][marvel.id] == str(marvel)


def test_history_view_resolve_fk_value(dc_comics):
    """Test that resolve_fk_value correctly resolves ForeignKey IDs."""
    fk_cache = {(Publisher, "publisher"): {dc_comics.id: str(dc_comics)}}

    # A valid FK id resolves to the object's name.
    assert history_diff.resolve_fk_value(Universe, "publisher", dc_comics.id, fk_cache) == str(
        dc_comics
    )
    # An id missing from the field's names belongs to an object deleted since.
    assert history_diff.resolve_fk_value(Universe, "publisher", 99999, fk_cache) == (
        "#99999 (deleted)"
    )
    # If the field's lookup failed (no entry), the id is shown as stored.
    assert history_diff.resolve_fk_value(Universe, "publisher", 99999, {}) == 99999
    # None and a non-FK field are returned as-is.
    assert history_diff.resolve_fk_value(Universe, "publisher", None, fk_cache) is None
    assert history_diff.resolve_fk_value(Universe, "name", "Test", fk_cache) == "Test"


def test_multiple_fk_changes_in_one_update(create_user, dc_comics, marvel):
    """Test that multiple ForeignKey changes in one update are all tracked."""
    user1 = create_user()
    user2 = create_user()

    universe = Universe.objects.create(
        name="Test Universe",
        slug="test-universe",
        publisher=dc_comics,
        created_by=user1,
        edited_by=user1,
    )

    # Change both publisher and edited_by in one save
    universe.publisher = marvel
    universe.edited_by = user2
    universe.save()

    assert universe.history.count() == 2
    latest_history = universe.history.first()

    # Get the delta
    previous_history = universe.history.all()[1]
    delta = latest_history.diff_against(previous_history)

    # Should have changes for both FK fields
    field_names = {change.field for change in delta.changes}
    assert "publisher" in field_names
    assert "edited_by" in field_names


def test_fk_and_m2m_changes_together(create_user, john_byrne):
    """Test that ForeignKey and M2M changes in the same history are both resolved."""
    user = create_user()
    character = Character.objects.create(
        name="Test Character",
        slug="test-character",
        created_by=user,
        edited_by=user,
    )

    # Add a creator (M2M change)
    character.creators.add(john_byrne)

    # Change edited_by (FK change)
    user2 = create_user()
    character.edited_by = user2
    character.save()

    assert character.history.count() == 3  # Create + M2M + FK change


# Merged Issue + Variant Timeline Tests


def _issue_history(client, issue, page=None):
    url = reverse("issue:history", kwargs={"slug": issue.slug})
    return client.get(url, {"page": page} if page else {})


def test_issue_history_merges_variant_records(auto_login_user, basic_issue, no_history_merge):
    """Issue and variant records share one timeline, newest first, with labels."""
    client, _ = auto_login_user()
    Variant.objects.create(issue=basic_issue, name="Cover B", image="variants/b.jpg")
    basic_issue.title = "New Title"
    basic_issue.save()
    unnamed = Variant.objects.create(issue=basic_issue, image="variants/c.jpg")

    resp = _issue_history(client, basic_issue)

    targets = [record.history_target for record in resp.context["history_list"]]
    assert targets == ["Variant: #" + str(unnamed.pk), "Issue", "Variant: Cover B", "Issue"]
    assert b"Variant: Cover B" in resp.content
    assert b"<th>Item</th>" in resp.content


def test_issue_history_variant_delta_compares_same_variant(
    auto_login_user, basic_issue, no_history_merge
):
    """A variant's delta is against its own previous record, not an interleaved one."""
    client, _ = auto_login_user()
    variant = Variant.objects.create(issue=basic_issue, name="Cover B", image="variants/b.jpg")
    other = Variant.objects.create(issue=basic_issue, name="Cover X", image="variants/x.jpg")
    basic_issue.title = "New Title"
    basic_issue.save()
    variant.name = "Cover C"
    variant.save()

    history_list = _issue_history(client, basic_issue).context["history_list"]

    latest = history_list[0]
    assert latest.instance_type is Variant
    assert [(c.field, c.old, c.new) for c in latest.delta.changes] == [
        ("name", "Cover B", "Cover C")
    ]
    issue_update = history_list[1]
    assert issue_update.instance_type is Issue
    assert "title" in {c.field for c in issue_update.delta.changes}
    # Each object's first record has nothing to diff against.
    other_create = next(r for r in history_list if r.instance_type is Variant and r.id == other.pk)
    assert other_create.delta is None


def test_issue_history_includes_deleted_variants(auto_login_user, basic_issue, no_history_merge):
    client, _ = auto_login_user()
    variant = Variant.objects.create(issue=basic_issue, name="Cover B", image="variants/b.jpg")
    variant.delete()

    resp = _issue_history(client, basic_issue)
    history_list = resp.context["history_list"]

    assert [(r.history_type, r.history_target) for r in history_list[:2]] == [
        ("-", "Variant: Cover B"),
        ("+", "Variant: Cover B"),
    ]
    # A deletion changes no fields, so it offers no "View Changes" toggle.
    assert history_list[0].delta is not None
    assert not history_list[0].delta.changes
    assert b'onclick="showChanges(' not in resp.content


def test_issue_history_merged_pagination(auto_login_user, basic_issue, no_history_merge):
    """A page's last record diffs against its predecessor on the next page."""
    client, _ = auto_login_user()
    variant = Variant.objects.create(issue=basic_issue, name="V0", image="variants/v.jpg")
    for i in range(1, 30):
        variant.name = f"V{i}"
        variant.save()
    # 1 issue + 30 variant records = 31 records over 2 pages of 25.

    page1 = _issue_history(client, basic_issue)
    page2 = _issue_history(client, basic_issue, page=2)

    assert page1.context["is_paginated"]
    page1_list = page1.context["history_list"]
    assert len(page1_list) == 25
    # Page 1 ends with V5, whose predecessor V4 is on page 2.
    assert [(c.old, c.new) for c in page1_list[-1].delta.changes] == [("V4", "V5")]
    page2_list = page2.context["history_list"]
    assert len(page2_list) == 6
    # Page 2's first record is V4; it diffs against V3 on the same page.
    assert [(c.old, c.new) for c in page2_list[0].delta.changes] == [("V3", "V4")]
    # The last variant record (V0) and the issue's creation have no delta.
    assert page2_list[-2].delta is None
    assert page2_list[-1].history_target == "Issue"
    assert page2_list[-1].delta is None


def test_publisher_history_shows_attributions(auto_login_user, dc_comics, marvel):
    """Attributions show on their own object's page only, matched by content type and id."""
    client, _ = auto_login_user()
    dc_type = ContentType.objects.get_for_model(Publisher)
    attribution = Attribution.objects.create(
        content_type=dc_type, object_id=dc_comics.pk, url="https://en.wikipedia.org/wiki/DC"
    )
    # Same object id, different content type: an Arc's attribution, not the publisher's.
    Attribution.objects.create(
        content_type=ContentType.objects.get_for_model(Arc),
        object_id=dc_comics.pk,
        source=Attribution.Source.GCD,
        url="https://www.comics.org/",
    )
    Attribution.objects.create(
        content_type=dc_type, object_id=marvel.pk, url="https://en.wikipedia.org/wiki/Marvel"
    )
    attribution.delete()

    resp = client.get(reverse("publisher:history", kwargs={"slug": dc_comics.slug}))

    assert b"<th>Item</th>" in resp.content
    entries = [
        (r.history_target, r.display_history_type)
        for r in resp.context["history_list"]
        if r.instance_type is Attribution
    ]
    assert entries == [("Attribution: Wikipedia", "-")]


# Credits in the Issue Timeline


def test_issue_history_labels_credits_by_creator(
    auto_login_user, basic_issue, john_byrne, walter_simonson
):
    client, _ = auto_login_user()
    Credits.objects.create(issue=basic_issue, creator=john_byrne)
    Credits.objects.create(issue=basic_issue, creator=walter_simonson)

    history_list = _issue_history(client, basic_issue).context["history_list"]

    assert [r.history_target for r in history_list] == [
        "Credit: Walter Simonson",
        "Credit: John Byrne",
        "Issue",
    ]


def _age_history(queryset, minutes=10):
    """Move records back in time, so later edits fall outside the merge window."""
    queryset.update(history_date=F("history_date") - timedelta(minutes=minutes))


@pytest.fixture
def writer_and_artist(db):
    return Role.objects.create(name="Writer", order=10), Role.objects.create(
        name="Artist", order=20
    )


def test_issue_history_credit_role_change_is_one_entry(
    auto_login_user, basic_issue, john_byrne, writer_and_artist
):
    """role.set() writes a remove and an add record; they show as one Writer -> Artist change."""
    writer, artist = writer_and_artist
    client, _ = auto_login_user()
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit.role.add(writer)
    _age_history(Credits.history.all())
    _age_history(basic_issue.history.all(), minutes=20)
    credit.role.set([artist])

    history_list = _issue_history(client, basic_issue).context["history_list"]

    edit, create, _issue = history_list
    assert (edit.history_target, edit.display_history_type) == ("Credit: John Byrne", "~")
    assert [(c.field, c.old, c.new) for c in edit.delta.changes] == [("role", "Writer", "Artist")]
    # The credit's creation and first role add are one "Created" entry showing the role.
    assert create.display_history_type == "+"
    assert [(c.field, c.old, c.new) for c in create.delta.changes] == [("role", [], "Writer")]


def test_issue_history_new_credit_via_form_is_one_entry(
    auto_login_user, basic_issue, john_byrne, writer_and_artist
):
    writer, _artist = writer_and_artist
    _age_history(basic_issue.history.all())
    client, user = auto_login_user()
    data = {
        "series": basic_issue.series.pk,
        "number": basic_issue.number,
        "cover_date": basic_issue.cover_date,
        "rating": basic_issue.rating.pk,
        **{
            f"{prefix}-{field}": "0"
            for prefix in ("credits", "variants", "attribution")
            for field in ("TOTAL_FORMS", "INITIAL_FORMS")
        },
        "credits-TOTAL_FORMS": "1",
        "credits-0-creator": john_byrne.pk,
        "credits-0-role": [writer.pk],
    }
    client.post(reverse("issue:update", kwargs={"slug": basic_issue.slug}), data=data)

    history_list = _issue_history(client, basic_issue).context["history_list"]

    credit_entries = [r for r in history_list if r.instance_type is Credits]
    assert len(credit_entries) == 1
    (entry,) = credit_entries
    assert entry.display_history_type == "+"
    assert entry.history_user == user
    assert [(c.field, c.new) for c in entry.delta.changes] == [("role", "Writer")]


def test_issue_history_does_not_merge_other_users_or_later_edits(
    auto_login_user, basic_issue, john_byrne, create_user, writer_and_artist
):
    writer, artist = writer_and_artist
    client, _ = auto_login_user()
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    _age_history(Credits.history.all())
    # Outside the merge window: a separate entry.
    credit.role.add(writer)
    # Inside the window but by another user: also separate.
    credit._history_user = create_user()
    credit.role.add(artist)

    history_list = _issue_history(client, basic_issue).context["history_list"]

    credit_entries = [r for r in history_list if r.instance_type is Credits]
    assert [r.display_history_type for r in credit_entries] == ["~", "~", "+"]
    assert [[(c.old, c.new) for c in r.delta.changes] for r in credit_entries[:2]] == [
        [("Writer", "Writer, Artist")],
        [([], "Writer")],
    ]
    assert credit_entries[2].delta is None


def test_issue_history_deleted_credit_shows_deleted(
    auto_login_user, basic_issue, john_byrne, writer_and_artist
):
    writer, _artist = writer_and_artist
    client, _ = auto_login_user()
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit.role.add(writer)
    _age_history(Credits.history.all())
    credit.delete()

    history_list = _issue_history(client, basic_issue).context["history_list"]

    deleted = history_list[0]
    assert (deleted.history_target, deleted.display_history_type) == ("Credit: John Byrne", "-")
    # Deleting a credit removes its roles first, so the deletion shows them going.
    assert [(c.field, c.old, c.new) for c in deleted.delta.changes] == [("role", "Writer", [])]


def test_issue_history_credit_labels_constant_queries(auto_login_user, basic_issue, create_user):
    """Labelling credits looks up creator names in one query, however many credits."""
    client, _ = auto_login_user()
    user = create_user()

    def query_count():
        with CaptureQueriesContext(connection) as ctx:
            _issue_history(client, basic_issue)
        return len(ctx)

    def add_credits(start, count):
        for i in range(start, start + count):
            creator = Creator.objects.create(
                name=f"Creator {i}", slug=f"creator-{i}", created_by=user, edited_by=user
            )
            Credits.objects.create(issue=basic_issue, creator=creator)

    add_credits(0, 2)
    query_count()  # Warm caches, such as ContentType's.
    baseline = query_count()
    add_credits(2, 8)
    assert query_count() == baseline


def test_issue_history_untracked_credit_first_edit_has_no_diff(
    auto_login_user, basic_issue, john_byrne, writer_and_artist
):
    """A credit from before tracking has no baseline: its first edit shows no (wrong) diff."""
    writer, artist = writer_and_artist
    client, _ = auto_login_user()
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit.role.add(writer)
    Credits.history.filter(id=credit.pk).delete()
    credit.role.set([artist])  # A remove record, then an add record.

    history_list = _issue_history(client, basic_issue).context["history_list"]

    (entry,) = [r for r in history_list if r.instance_type is Credits]
    assert entry.display_history_type == "~"
    assert entry.delta is None


def test_issue_history_merge_window_measured_from_first_record(
    auto_login_user, basic_issue, john_byrne, writer_and_artist
):
    """Edits a few seconds apart can't chain into one entry spanning longer than the window."""
    writer, artist = writer_and_artist
    client, _ = auto_login_user()
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    _age_history(Credits.history.all())
    _age_history(basic_issue.history.all(), minutes=20)
    start = timezone.now()
    for seconds, change in ((0, "save"), (3, writer), (6, artist)):
        credit._history_date = start + timedelta(seconds=seconds)
        if change == "save":
            credit.save()
        else:
            credit.role.add(change)

    history_list = _issue_history(client, basic_issue).context["history_list"]

    edits = [r for r in history_list if r.instance_type is Credits][:-1]  # Drop the creation.
    assert [[(c.old, c.new) for c in r.delta.changes] for r in edits] == [
        [("Writer", "Writer, Artist")],
        [([], "Writer")],
    ]


def test_issue_history_labels_credit_of_deleted_creator(
    auto_login_user, basic_issue, john_byrne, no_history_merge
):
    client, _ = auto_login_user()
    Credits.objects.create(issue=basic_issue, creator=john_byrne)
    creator_id = john_byrne.pk
    john_byrne.delete()  # Cascades to the credit.

    history_list = _issue_history(client, basic_issue).context["history_list"]

    assert [r.history_target for r in history_list] == [
        f"Credit: #{creator_id} (deleted)",
        f"Credit: #{creator_id} (deleted)",
        "Issue",
    ]


def test_history_shows_choice_display_values(auto_login_user, dc_comics):
    """A source change shows "Wikipedia -> Grand Comics Database", not "W -> G"."""
    client, _ = auto_login_user()
    attribution = Attribution.objects.create(
        content_type=ContentType.objects.get_for_model(Publisher),
        object_id=dc_comics.pk,
        url="https://en.wikipedia.org/wiki/DC_Comics",
    )
    _age_history(Attribution.history.all())
    attribution.source = Attribution.Source.GCD
    attribution.save()

    resp = client.get(reverse("publisher:history", kwargs={"slug": dc_comics.slug}))

    edit = resp.context["history_list"][0]
    assert edit.history_target == "Attribution: Grand Comics Database"
    assert [(c.field, str(c.old), str(c.new)) for c in edit.delta.changes] == [
        ("source", "Wikipedia", "Grand Comics Database")
    ]
    assert b"Grand Comics Database" in resp.content


@pytest.mark.parametrize(
    "namespace",
    ["arc", "character", "creator", "imprint", "issue", "publisher", "series", "team", "universe"],
)
def test_history_unknown_slug_is_404(auto_login_user, namespace):
    client, _ = auto_login_user()
    resp = client.get(reverse(f"{namespace}:history", kwargs={"slug": "does-not-exist"}))
    assert resp.status_code == 404


def test_history_anonymous_is_sent_to_login_without_lookup(db, client, django_assert_num_queries):
    # The login check runs before the object is looked up, so even an unknown slug
    # redirects, and no query is made.
    with django_assert_num_queries(0):
        resp = client.get(reverse("series:history", kwargs={"slug": "does-not-exist"}))
    assert resp.status_code == 302
    assert "login" in resp.url


# Many-to-many names on history pages


def test_issue_history_names_reprints(auto_login_user, basic_issue, fc_series, no_history_merge):
    """Reprints link Issue to itself: its link table's columns are from_issue/to_issue."""
    client, _ = auto_login_user()
    reprinted = Issue.objects.create(
        series=fc_series,
        number="2",
        slug="final-crisis-2",
        cover_date=basic_issue.cover_date,
        edited_by=basic_issue.edited_by,
        created_by=basic_issue.created_by,
    )
    basic_issue.reprints.add(reprinted)

    history_list = _issue_history(client, basic_issue).context["history_list"]

    change = next(c for r in history_list if r.delta for c in r.delta.changes)
    assert change.field == "reprints"
    assert str(change.new) == str(reprinted)


def test_series_history_names_associated_series(
    auto_login_user, fc_series, dc_comics, single_issue_type, no_history_merge
):
    """Associated series link Series to itself, like reprints."""
    client, _ = auto_login_user()
    other = Series.objects.create(
        name="Batman",
        slug="batman",
        publisher=dc_comics,
        volume="1",
        year_began=1940,
        series_type=single_issue_type,
        edited_by=fc_series.edited_by,
        created_by=fc_series.created_by,
    )
    fc_series.associated.add(other)

    resp = client.get(reverse("series:history", kwargs={"slug": fc_series.slug}))

    change = next(c for r in resp.context["history_list"] if r.delta for c in r.delta.changes)
    assert change.field == "associated"
    assert str(change.new) == str(other)


def test_issue_history_names_characters(auto_login_user, basic_issue, superman, no_history_merge):
    """An ordinary many-to-many still shows names."""
    client, _ = auto_login_user()
    basic_issue.characters.add(superman)

    history_list = _issue_history(client, basic_issue).context["history_list"]

    change = next(c for r in history_list if r.delta for c in r.delta.changes)
    assert change.field == "characters"
    assert str(change.new) == str(superman)


def test_issue_history_shows_deleted_m2m_objects(
    auto_login_user, basic_issue, superman, batman, no_history_merge
):
    """A related object deleted since the change is shown as deleted, not dropped."""
    client, _ = auto_login_user()
    basic_issue.characters.add(superman, batman)
    basic_issue.characters.remove(batman)
    batman_id = batman.pk
    batman.delete()

    history_list = _issue_history(client, basic_issue).context["history_list"]

    changes = [c for r in history_list if r.delta for c in r.delta.changes]
    removal = next(c for c in changes if c.field == "characters" and str(c.new) == str(superman))
    assert str(removal.old) == f"{superman}, #{batman_id} (deleted)"
    assert str(removal.new) == str(superman)


def _character_rows(*characters):
    return [{"issue": 1, "character": character.pk} for character in characters]


def test_resolve_m2m_value_after_failed_lookup(superman):
    """No cache entry means the lookup failed: show the stored value, not "deleted"."""
    value = _character_rows(superman)
    assert history_diff.resolve_m2m_value(Issue, "characters", value, {}) == value


def test_resolve_m2m_value_empty_name_shows_id(superman, batman):
    """An object whose name is empty still exists: it's shown by id, not as deleted."""
    m2m_cache = {(Character, "characters"): {superman.pk: "", batman.pk: str(batman)}}
    value = _character_rows(superman, batman)
    assert history_diff.resolve_m2m_value(Issue, "characters", value, m2m_cache) == (
        f"#{superman.pk}, {batman}"
    )


def test_failed_name_lookup_is_logged_and_skipped(monkeypatch, caplog, superman):
    """A lookup that raises leaves the field out of the cache instead of empty."""
    record = SimpleNamespace(
        instance_type=Issue,
        delta=SimpleNamespace(
            changes=[SimpleNamespace(field="characters", old=[], new=_character_rows(superman))]
        ),
    )

    def fail(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(Character._base_manager, "filter", fail)

    assert history_diff.prefetch_m2m_names([record]) == {}
    assert "Could not look up Character names" in caplog.text


def test_issue_history_shows_deleted_fk_object(
    auto_login_user, basic_issue, fc_series, dc_comics, single_issue_type, no_history_merge
):
    """A foreign key to an object deleted since reads "#<id> (deleted)", not a number."""
    client, _ = auto_login_user()
    old_series = Series.objects.create(
        name="Old Series",
        slug="old-series",
        publisher=dc_comics,
        volume="1",
        year_began=1950,
        series_type=single_issue_type,
        edited_by=fc_series.edited_by,
        created_by=fc_series.created_by,
    )
    basic_issue.series = old_series
    basic_issue.save()
    basic_issue.series = fc_series
    basic_issue.save()
    old_series_id = old_series.pk
    old_series.delete()

    history_list = _issue_history(client, basic_issue).context["history_list"]

    changes = [c for r in history_list if r.delta for c in r.delta.changes]
    series_change = next(c for c in changes if c.field == "series" and str(c.new) == str(fc_series))
    assert str(series_change.old) == f"#{old_series_id} (deleted)"
    assert str(series_change.new) == str(fc_series)


def _reprint_history_queries(client, issue, fc_series, count):
    # One add, so both cases have the same history records and differ only in names.
    issue.reprints.add(
        *(
            Issue.objects.create(
                series=fc_series,
                number=f"R{issue.pk}-{number}",
                slug=f"reprint-{issue.pk}-{number}",
                cover_date=issue.cover_date,
                edited_by=issue.edited_by,
                created_by=issue.created_by,
            )
            for number in range(count)
        )
    )
    with CaptureQueriesContext(connection) as queries:
        _issue_history(client, issue)
    return len(queries)


def test_issue_history_reprint_names_constant_queries(
    auto_login_user, basic_issue, fc_series, no_history_merge
):
    """Naming reprinted issues loads their series in the same query, not one per issue."""
    client, _ = auto_login_user()
    other = Issue.objects.create(
        series=fc_series,
        number="99",
        slug="final-crisis-99",
        cover_date=basic_issue.cover_date,
        edited_by=basic_issue.edited_by,
        created_by=basic_issue.created_by,
    )

    # Unmeasured: a first history request makes one-off queries (caches filling), for the
    # worker and possibly per issue, that would otherwise be counted in only one case.
    _issue_history(client, basic_issue)
    _issue_history(client, other)

    one = _reprint_history_queries(client, basic_issue, fc_series, 1)
    many = _reprint_history_queries(client, other, fc_series, 5)

    assert many == one


def test_label_records_null_label_fk():
    """A child record whose label FK is NULL is labelled by its own id, not "#None"."""
    record = SimpleNamespace(instance_type=Credits, creator_id=None, id=7)

    history_diff.label_records([record], Issue, [(Credits, "issue", "creator")])

    assert record.history_target.endswith(": #7")
    assert "None" not in record.history_target


def test_label_records_empty_name_shows_related_id(john_byrne):
    """A label FK to an object with an empty name shows that object's id, as the change
    values do, not the child record's own id."""
    Creator.objects.filter(pk=john_byrne.pk).update(name="")
    record = SimpleNamespace(instance_type=Credits, creator_id=john_byrne.pk, id=7)

    history_diff.label_records([record], Issue, [(Credits, "issue", "creator")])

    assert record.history_target.endswith(f": #{john_byrne.pk}")


def test_label_records_failed_lookup_is_logged(monkeypatch, caplog, john_byrne):
    """A label lookup that raises leaves the label unresolved instead of failing."""
    record = SimpleNamespace(instance_type=Credits, creator_id=john_byrne.pk, id=7)

    def fail(*args, **kwargs):
        raise RuntimeError

    monkeypatch.setattr(Creator._base_manager, "filter", fail)

    history_diff.label_records([record], Issue, [(Credits, "issue", "creator")])

    assert record.history_target.endswith(f": #{john_byrne.pk}")
    assert "deleted" not in record.history_target
    assert "Could not look up Creator names" in caplog.text
