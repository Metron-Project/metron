import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from comicsdb.models import Issue
from moderation.models import ChangeSet, Flag


def _changeset(user, status):
    return ChangeSet.objects.create(
        contributor=user,
        content_type=ContentType.objects.get_for_model(Issue),
        mode=ChangeSet.Mode.LIVE,
        status=status,
    )


@pytest.mark.parametrize(
    ("target", "status", "valid"),
    [
        (Flag.Target.CHANGE, ChangeSet.Status.APPROVED, True),
        (Flag.Target.CHANGE, ChangeSet.Status.PENDING, False),
        (Flag.Target.CHANGE, ChangeSet.Status.REJECTED, False),
        (Flag.Target.CHANGE, ChangeSet.Status.WITHDRAWN, False),
        (Flag.Target.DECISION, ChangeSet.Status.APPROVED, True),
        (Flag.Target.DECISION, ChangeSet.Status.REJECTED, True),
        (Flag.Target.DECISION, ChangeSet.Status.REVERTED, True),
        (Flag.Target.DECISION, ChangeSet.Status.PENDING, False),
        (Flag.Target.DECISION, ChangeSet.Status.WITHDRAWN, False),
    ],
)
def test_flag_needs_a_flaggable_changeset(create_user, target, status, valid):
    user = create_user()
    flag = Flag(changeset=_changeset(user, status), target=target, reporter=user, reason="x")
    if valid:
        flag.full_clean()
    else:
        with pytest.raises(ValidationError) as excinfo:
            flag.full_clean()
        assert "changeset" in excinfo.value.message_dict


def test_filed_flag_stands_after_status_changes(create_user):
    user = create_user()
    changeset = _changeset(user, ChangeSet.Status.APPROVED)
    flag = Flag.objects.create(
        changeset=changeset, target=Flag.Target.CHANGE, reporter=user, reason="x"
    )
    ChangeSet.objects.filter(pk=changeset.pk).update(status=ChangeSet.Status.REVERTED)
    flag.refresh_from_db()
    flag.full_clean()


def test_flag_outlives_its_reporter(create_user):
    reporter = create_user()
    changeset = _changeset(create_user(), ChangeSet.Status.APPROVED)
    flag = Flag.objects.create(
        changeset=changeset, target=Flag.Target.CHANGE, reporter=reporter, reason="x"
    )
    reporter.delete()
    flag.refresh_from_db()
    assert flag.reporter is None
