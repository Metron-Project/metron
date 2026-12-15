"""Permissions: one user's permission checks for a request, sharing one tier lookup."""

from django.contrib.contenttypes.models import ContentType
from django.template import Context, Template

from comicsdb.models import Issue, Series
from moderation.models import ChangeSet, Tier
from moderation.permissions import Permissions, for_request
from moderation.services import EditMode


def test_the_tier_is_looked_up_once(moderation_on, user_at, django_assert_num_queries):
    user = user_at(Tier.T2)
    permissions = Permissions(user)

    with django_assert_num_queries(1):
        assert permissions.is_reviewer
        assert permissions.can_review_model(Issue)
        assert not permissions.can_review_model(Series)
        assert permissions.edit_mode(Issue) == EditMode.LIVE_TRUSTED


def test_a_check_that_needs_no_tier_looks_none_up(
    moderation_on, user_at, issue, django_assert_num_queries
):
    """The rules are given a function returning the tier, called only if they need it."""
    user = user_at(Tier.T1)
    changeset = ChangeSet.objects.create(
        contributor=user,
        content_type=ContentType.objects.get_for_model(Issue),
        object_id=issue.pk,
        mode=ChangeSet.Mode.LIVE,
    )
    permissions = Permissions(user)

    with django_assert_num_queries(0):
        # High impact: always held, whatever the tier.
        assert permissions.edit_mode(Series) == EditMode.HELD
        # Their own change.
        assert permissions.can_comment(changeset)
        assert permissions.can_view(changeset)


def test_set_tier_spares_the_lookup(moderation_on, user_at, django_assert_num_queries):
    permissions = Permissions(user_at(Tier.T2))
    permissions.set_tier(Tier.T2)

    with django_assert_num_queries(0):
        assert permissions.is_reviewer


def test_for_request_is_shared_until_the_user_changes(rf, user_at, create_user):
    request = rf.get("/")
    request.user = user_at(Tier.T1)

    first = for_request(request)
    assert for_request(request) is first

    request.user = create_user()
    assert for_request(request) is not first


def test_pending_change_tag_renders_for_a_request_without_a_user(moderation_on, rf, issue):
    """E.g. an error page's request, which the authentication middleware hasn't seen."""
    template = Template(
        "{% load moderation_tags %}{% pending_change obj as change %}[{{ change|default:'' }}]"
    )

    assert template.render(Context({"request": rf.get("/"), "obj": issue})) == "[]"


def test_set_tier_forgets_answers_worked_out_from_the_old_tier(moderation_on, user_at):
    permissions = Permissions(user_at(Tier.T1))
    assert not permissions.is_reviewer
    assert not permissions.can_resolve_any

    permissions.set_tier(Tier.T3)

    assert permissions.is_reviewer
    assert permissions.can_resolve_any
