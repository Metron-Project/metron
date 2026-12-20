from collections import Counter

from django.conf import settings
from django.urls import reverse
from django.utils.translation import get_language, gettext as _, override
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from api.v1_0.serializers.issue import IssueListSeriesSerializer
from comicsdb.models import Issue
from reading_lists.forms import MAX_ISSUE_ORDER_LENGTH
from reading_lists.models import ReadingList, ReadingListItem
from users.models import CustomUser


class UserSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ("id", "username")


class ReadingListIssueSerializer(serializers.ModelSerializer):
    """Serializer for issues in reading lists (without image and cover_hash)."""

    series = IssueListSeriesSerializer(read_only=True)

    class Meta:
        model = Issue
        fields = (
            "id",
            "series",
            "number",
            "cover_date",
            "store_date",
            "cv_id",
            "gcd_id",
            "modified",
        )


class ReadingListItemSerializer(serializers.ModelSerializer):
    issue = ReadingListIssueSerializer(read_only=True)
    issue_type = serializers.CharField(source="get_issue_type_display", read_only=True)

    class Meta:
        model = ReadingListItem
        fields = ("id", "issue", "order", "issue_type")


class ReadingListNavSerializer(serializers.ModelSerializer):
    """Minimal representation of a reading list used for previous/next links."""

    class Meta:
        model = ReadingList
        fields = ("id", "name")


class ReadingListListSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)
    list_type = serializers.CharField(source="get_list_type_display", read_only=True)
    average_rating = serializers.FloatField(read_only=True)
    rating_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = ReadingList
        fields = (
            "id",
            "name",
            "slug",
            "user",
            "list_type",
            "is_private",
            "attribution_source",
            "average_rating",
            "rating_count",
            "modified",
        )


class ReadingListReadSerializer(serializers.ModelSerializer):
    user = UserSerializer(read_only=True)
    list_type = serializers.CharField(source="get_list_type_display", read_only=True)
    attribution_source = serializers.CharField(
        source="get_attribution_source_display", read_only=True
    )
    resource_url = serializers.SerializerMethodField("get_resource_url")
    items_url = serializers.SerializerMethodField()
    average_rating = serializers.FloatField(read_only=True)
    rating_count = serializers.IntegerField(read_only=True)
    image = serializers.ImageField(read_only=True)
    previous = serializers.SerializerMethodField()
    next = serializers.SerializerMethodField()

    def _visible_nav(self, obj: ReadingList):
        # Cached per object so previous and next share one visibility query.
        cache = self.context.setdefault("_visible_nav", {})
        if obj.pk not in cache:
            cache[obj.pk] = obj.get_visible_nav(self.context["request"].user)
        return cache[obj.pk]

    @extend_schema_field(ReadingListNavSerializer(allow_null=True))
    def get_previous(self, obj: ReadingList) -> dict | None:
        previous, _next = self._visible_nav(obj)
        return ReadingListNavSerializer(previous).data if previous else None

    @extend_schema_field(ReadingListNavSerializer(allow_null=True))
    def get_next(self, obj: ReadingList) -> dict | None:
        _previous, next_list = self._visible_nav(obj)
        return ReadingListNavSerializer(next_list).data if next_list else None

    def get_resource_url(self, obj: ReadingList) -> str:
        return self.context["request"].build_absolute_uri(obj.get_absolute_url())

    def get_items_url(self, obj: ReadingList) -> str:
        """Get the URL to the paginated items endpoint."""

        path = reverse("api:reading_list-items", kwargs={"pk": obj.pk})
        return self.context["request"].build_absolute_uri(path)

    class Meta:
        model = ReadingList
        fields = (
            "id",
            "user",
            "name",
            "slug",
            "desc",
            "image",
            "list_type",
            "is_private",
            "attribution_source",
            "attribution_url",
            "previous",
            "next",
            "average_rating",
            "rating_count",
            "items_url",
            "resource_url",
            "modified",
        )


class CodeOrLabelChoiceField(serializers.ChoiceField):
    """A choice field that takes either a choice's code or its display label.

    The read serializers return labels (e.g. "Tie-In"), so accepting them lets a
    client send back a value it read; the stored value is always the code.
    Codes and labels are matched case-insensitively, and labels in every language
    the site offers, since the label a client read depends on the language of
    that request.
    """

    def _matching_code(self, data):
        wanted = data.casefold()
        for code in self.choices:
            if str(code).casefold() == wanted:
                return code
        for language in (get_language(), *(code for code, _name in settings.LANGUAGES)):
            with override(language):
                for code, label in self.choices.items():
                    if str(label).casefold() == wanted:
                        return code
        return None

    def to_internal_value(self, data):
        if isinstance(data, str) and data not in self.choices:
            if (code := self._matching_code(data)) is not None:
                return code
            if not (data == "" and self.allow_blank):
                codes = ", ".join(str(code) for code in self.choices if code != "")
                raise serializers.ValidationError(
                    _('"%(value)s" is not a valid choice. Use one of: %(codes)s.')
                    % {"value": data, "codes": codes}
                )
        return super().to_internal_value(data)


def duplicate_name_error() -> serializers.ValidationError:
    """The error for a list that clashes with one of its owner's other lists.

    The message is in a list, as is_valid() would put it, because the view also
    raises this outside is_valid() when it loses a race for the name.
    """
    return serializers.ValidationError(
        {"name": [_("This owner already has a reading list with this name and source.")]}
    )


def missing_issues_message(missing_ids) -> str:
    return _("Issues with these ids do not exist: %(ids)s.") % {
        "ids": ", ".join(str(pk) for pk in missing_ids)
    }


class ReadingListWriteSerializer(serializers.ModelSerializer):
    """Create or edit a reading list.

    The list's owner is always the requesting user. As on the site, only staff can
    set the attribution fields; for anyone else they are read-only and ignored.
    """

    ATTRIBUTION_FIELDS = ("attribution_source", "attribution_url")

    list_type = CodeOrLabelChoiceField(
        choices=ReadingList.ListType.choices,
        required=False,
        help_text="List type code (e.g. EVENT) or its display label. Defaults to EVENT.",
    )
    attribution_source = CodeOrLabelChoiceField(
        choices=ReadingList.AttributionSource.choices,
        required=False,
        allow_blank=True,
        help_text="Staff only; ignored for other users. Source code (e.g. CBRO) or its label.",
    )

    class Meta:
        model = ReadingList
        fields = (
            "name",
            "desc",
            "list_type",
            "is_private",
            "attribution_source",
            "attribution_url",
        )
        extra_kwargs = {"attribution_url": {"help_text": "Staff only; ignored for other users."}}

    def get_fields(self):
        fields = super().get_fields()
        # drf-spectacular builds the schema with the requesting user's request, so
        # document the fields as writable whoever fetches the schema.
        if getattr(self.context.get("view"), "swagger_fake_view", False):
            return fields
        request = self.context.get("request")
        if not (request and request.user.is_staff):
            for name in self.ATTRIBUTION_FIELDS:
                fields[name].read_only = True
        return fields

    def validate(self, attrs):
        # The (user, name, attribution_source) unique_together can't be checked by
        # DRF's own validator because ``user`` isn't a field here, so check it
        # explicitly. The view still catches the IntegrityError of a concurrent
        # request that passes this check at the same time.
        instance = self.instance
        user = instance.user if instance else self.context["request"].user
        name = attrs.get("name", instance.name if instance else "")
        source = attrs.get("attribution_source", instance.attribution_source if instance else "")
        duplicates = ReadingList.objects.filter(user=user, name=name, attribution_source=source)
        if instance:
            duplicates = duplicates.exclude(pk=instance.pk)
        if duplicates.exists():
            raise duplicate_name_error()
        return attrs


class ReadingListAddItemsSerializer(serializers.Serializer):
    """Issues to add to a reading list, in reading order."""

    issue_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=MAX_ISSUE_ORDER_LENGTH,
    )
    position = serializers.ChoiceField(choices=["end", "beginning"], default="end")

    def validate_issue_ids(self, value) -> list[Issue]:
        """Return the Issue objects, de-duplicated, in the order given."""
        # dict.fromkeys de-duplicates while keeping the first position of each id.
        issue_ids = list(dict.fromkeys(value))
        issues_by_pk = Issue.objects.in_bulk(issue_ids)
        if missing := [pk for pk in issue_ids if pk not in issues_by_pk]:
            raise serializers.ValidationError(missing_issues_message(missing))
        return [issues_by_pk[pk] for pk in issue_ids]


class ReadingListAddItemsResponseSerializer(serializers.Serializer):
    added_count = serializers.IntegerField()
    skipped_issue_ids = serializers.ListField(child=serializers.IntegerField())
    items = ReadingListItemSerializer(many=True)


class ReadingListItemUpdateSerializer(serializers.Serializer):
    """Move a reading list item and/or change its issue type."""

    order = serializers.IntegerField(min_value=1, required=False)
    issue_type = CodeOrLabelChoiceField(
        choices=ReadingListItem.IssueType.choices,
        allow_blank=True,
        required=False,
        help_text='Issue type code (e.g. TIE_IN) or its display label; "" clears it.',
    )

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError(_("Provide an order or an issue type."))
        return attrs


def _ids_text(ids) -> str:
    return ", ".join(str(pk) for pk in ids)


def _duplicates(ids) -> list[int]:
    return sorted(pk for pk, count in Counter(ids).items() if count > 1)


def duplicate_items_message(duplicate_ids) -> str:
    return _("These item ids are given more than once: %(ids)s.") % {
        "ids": _ids_text(duplicate_ids)
    }


def unknown_items_message(item_ids) -> str:
    return _("These items are not on this reading list: %(ids)s.") % {"ids": _ids_text(item_ids)}


def item_set_mismatch_messages(unknown, missing) -> list[str]:
    """The messages for a new order that doesn't list exactly the list's items."""
    messages = []
    if unknown:
        messages.append(unknown_items_message(unknown))
    if missing:
        messages.append(
            _("These items of the reading list are missing; list every item: %(ids)s.")
            % {"ids": _ids_text(missing)}
        )
    return messages


class ReadingListSetOrderSerializer(serializers.Serializer):
    """Every item of a reading list, in its new reading order.

    The order must name every item, and nothing caps how many items a list can
    have (items/add/ can be called again and again), so the usual 5000-id cap
    can't apply here: up to as many ids as the list has items are accepted,
    whichever is more. Pass the list's item count as ``item_count`` in the
    context.
    """

    item_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        help_text=(
            "The ids of all of the list's items, each once, in the new reading order. "
            "Up to 5000 ids, or as many as the list has items if that's more."
        ),
    )

    def validate_item_ids(self, value):
        limit = max(MAX_ISSUE_ORDER_LENGTH, self.context.get("item_count", 0))
        if len(value) > limit:
            raise serializers.ValidationError(
                serializers.ListField.default_error_messages["max_length"].format(max_length=limit)
            )
        if duplicates := _duplicates(value):
            raise serializers.ValidationError(duplicate_items_message(duplicates))
        return value


class ReadingListItemIssueTypeListSerializer(serializers.ListSerializer):
    def validate(self, attrs):
        if duplicates := _duplicates(entry["id"] for entry in attrs):
            raise serializers.ValidationError(duplicate_items_message(duplicates))
        return attrs


class ReadingListItemIssueTypeSerializer(serializers.Serializer):
    """The new issue type of one item, in a bulk issue type update."""

    id = serializers.IntegerField(min_value=1, help_text="The reading list item's id.")
    issue_type = CodeOrLabelChoiceField(
        choices=ReadingListItem.IssueType.choices,
        allow_blank=True,
        help_text='Issue type code (e.g. TIE_IN) or its display label; "" clears it.',
    )

    class Meta:
        list_serializer_class = ReadingListItemIssueTypeListSerializer

    def to_internal_value(self, data):
        # A serializer ignores keys it doesn't know, so an entry with an "order"
        # would succeed without moving anything. Refuse unknown keys instead.
        if isinstance(data, dict):
            errors = {}
            for key in data.keys() - self.fields.keys():
                if key == "order":
                    errors[key] = [_("Items can't be moved here; use PUT items/order/ instead.")]
                else:
                    errors[key] = [_("Unknown field.")]
            if errors:
                raise serializers.ValidationError(errors)
        return super().to_internal_value(data)


class ReadingListBulkUpdateResponseSerializer(serializers.Serializer):
    updated_count = serializers.IntegerField(
        help_text="How many items' issue type changed (items already set to it don't count)."
    )


class ReadingListRemoveItemsSerializer(serializers.Serializer):
    """The items to remove from a reading list, by issue id or by item id."""

    issue_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=MAX_ISSUE_ORDER_LENGTH,
        required=False,
        help_text="Remove the items of these issues. Give this or item_ids, not both.",
    )
    item_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=MAX_ISSUE_ORDER_LENGTH,
        required=False,
        help_text="Remove these reading list items. Give this or issue_ids, not both.",
    )

    def validate(self, attrs):
        if len(attrs) != 1:
            raise serializers.ValidationError(_("Provide either issue_ids or item_ids, not both."))
        return attrs


class ReadingListRemoveItemsResponseSerializer(serializers.Serializer):
    removed_count = serializers.IntegerField()
    skipped_ids = serializers.ListField(
        child=serializers.IntegerField(),
        help_text="Ids given that matched no item of this list, so nothing was removed for them.",
    )
