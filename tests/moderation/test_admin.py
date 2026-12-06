from django.contrib.admin.sites import site
from django.contrib.contenttypes.models import ContentType
from django.test import RequestFactory
from django.urls import reverse

from comicsdb.models import Issue
from moderation.models import (
    ChangeSet,
    ContributorProfile,
    Flag,
    ReviewComment,
    ScoreEvent,
    Tier,
)
from moderation.services import get_profile


def test_profile_scores_are_read_only():
    # Points and accuracy change only through score events; the tier is computed.
    readonly = site._registry[ContributorProfile].readonly_fields
    assert {"tier", "points", "accuracy"} <= set(readonly)


def test_current_tier_follows_settings(settings, create_user):
    profile = get_profile(create_user())
    profile.points, profile.accuracy, profile.tier = 12_000, 100, Tier.T2
    profile.save()
    model_admin = site._registry[ContributorProfile]
    assert model_admin.current_tier(profile) == Tier.T2.label

    settings.MODERATION = {"TIERS": ((1, 1_000, 90), (2, 20_000, 95), (3, 50_000, 95))}

    assert model_admin.current_tier(profile) == Tier.T1.label
    assert model_admin.stored_tier(profile) == Tier.T2.label


def test_score_events_are_view_only(create_user):
    request = RequestFactory().get("/")
    request.user = create_user(is_superuser=True, is_staff=True)
    model_admin = site._registry[ScoreEvent]
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_change_permission(request)
    assert not model_admin.has_delete_permission(request)
    assert model_admin.has_view_permission(request)


def test_changesets_are_read_only(create_user):
    # Written by the moderation code; staff may only comment on or delete them.
    model_admin = site._registry[ChangeSet]
    editable = {
        field.name
        for field in ChangeSet._meta.concrete_fields
        if not field.primary_key and field.name not in model_admin.readonly_fields
    }
    assert editable == set()
    request = RequestFactory().get("/")
    request.user = create_user(is_superuser=True, is_staff=True)
    assert not model_admin.has_add_permission(request)
    assert model_admin.has_delete_permission(request)


def test_flag_outcomes_are_read_only():
    # Set by the review code, which also applies the penalty.
    flag_readonly = set(site._registry[Flag].readonly_fields)
    assert {"upheld", "resolved_by", "resolved_at"} <= flag_readonly


def test_moderation_admin_pages_render(client, create_user):
    admin_user = create_user(is_superuser=True, is_staff=True)
    client.force_login(admin_user)
    changeset = ChangeSet.objects.create(
        contributor=admin_user,
        content_type=ContentType.objects.get_for_model(Issue),
        mode=ChangeSet.Mode.LIVE,
    )
    flag = Flag.objects.create(
        changeset=changeset, target=Flag.Target.CHANGE, reporter=admin_user, reason="Wrong."
    )
    get_profile(admin_user)
    pages = [
        reverse("admin:moderation_changeset_change", args=[changeset.pk]),
        reverse("admin:moderation_flag_change", args=[flag.pk]),
        reverse("admin:moderation_flag_add"),
    ]
    pages += [
        reverse(f"admin:moderation_{model._meta.model_name}_changelist")
        for model in (ChangeSet, Flag, ScoreEvent, ContributorProfile)
    ]
    for url in pages:
        assert client.get(url).status_code == 200, url


def _superuser_request(create_user):
    request = RequestFactory().get("/")
    request.user = create_user(is_superuser=True, is_staff=True)
    return request


def test_profile_user_is_read_only_once_created(create_user):
    request = _superuser_request(create_user)
    model_admin = site._registry[ContributorProfile]
    assert "user" not in model_admin.get_readonly_fields(request)
    profile = get_profile(create_user())
    assert "user" in model_admin.get_readonly_fields(request, profile)


def test_flag_details_are_read_only_once_filed(create_user):
    request = _superuser_request(create_user)
    model_admin = site._registry[Flag]
    assert "changeset" not in model_admin.get_readonly_fields(request)
    changeset = ChangeSet.objects.create(
        contributor=request.user,
        content_type=ContentType.objects.get_for_model(Issue),
        mode=ChangeSet.Mode.LIVE,
    )
    flag = Flag.objects.create(
        changeset=changeset, target=Flag.Target.CHANGE, reporter=request.user, reason="Wrong."
    )
    readonly = set(model_admin.get_readonly_fields(request, flag))
    assert {"changeset", "target", "reporter", "reason"} <= readonly


def test_review_comment_author_is_the_staff_member(client, create_user):
    staff = create_user(is_superuser=True, is_staff=True)
    other = create_user()
    client.force_login(staff)
    changeset = ChangeSet.objects.create(
        contributor=other,
        content_type=ContentType.objects.get_for_model(Issue),
        mode=ChangeSet.Mode.LIVE,
    )
    url = reverse("admin:moderation_changeset_change", args=[changeset.pk])
    prefix = client.get(url).context["inline_admin_formsets"][0].formset.prefix
    data = {
        f"{prefix}-TOTAL_FORMS": "1",
        f"{prefix}-INITIAL_FORMS": "0",
        f"{prefix}-0-body": "Please cite a source.",
        # Ignored: the author field is read-only.
        f"{prefix}-0-author": other.pk,
    }

    resp = client.post(url, data)

    assert resp.status_code == 302
    comment = ReviewComment.objects.get(changeset=changeset)
    assert comment.author == staff
    changeset.refresh_from_db()
    assert changeset.contributor == other
