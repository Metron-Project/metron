from django.urls import reverse
from rest_framework import serializers

from api.v1_0.serializers.issue import IssueListSerializer
from api.v1_0.serializers.series import SeriesListSerializer
from pull_list.models import PullList, PullListSeries


class PullListIssueSerializer(IssueListSerializer):
    class Meta(IssueListSerializer.Meta):
        fields = tuple(f for f in IssueListSerializer.Meta.fields if f != "cover_hash")


class PullListSeriesInfoSerializer(SeriesListSerializer):
    class Meta(SeriesListSerializer.Meta):
        fields = (
            "id",
            "series",
            "year_began",
            "year_end",
            "volume",
            "modified",
        )


class PullListSeriesSerializer(serializers.ModelSerializer):
    series = PullListSeriesInfoSerializer(read_only=True)

    class Meta:
        model = PullListSeries
        fields = ("id", "series", "added_on")


class PullListReadSerializer(serializers.ModelSerializer):
    series_count = serializers.IntegerField(read_only=True)
    series_url = serializers.SerializerMethodField()

    def get_series_url(self, obj: PullList) -> str:
        return self.context["request"].build_absolute_uri(reverse("api:pull_list-series"))

    class Meta:
        model = PullList
        fields = ("id", "series_count", "series_url", "modified")


class PullListIssuesQuerySerializer(serializers.Serializer):
    """Validates the issues action's optional store-date query parameters."""

    store_date_after = serializers.DateField(required=False)
    store_date_before = serializers.DateField(required=False)


class PullListAddSeriesSerializer(serializers.Serializer):
    """The series to add to the pull list."""

    series_id = serializers.IntegerField()
