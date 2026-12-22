from rest_framework import serializers

from api.v1_0.serializers.attribution import AttributionSerializer
from api.v1_0.serializers.fields import ResourceURLField
from api.v1_0.serializers.genre import GenreSerializer
from api.v1_0.serializers.imprint import BasicImprintSerializer
from api.v1_0.serializers.mixins import ManyToManyWriteMixin
from api.v1_0.serializers.publisher import BasicPublisherSerializer
from comicsdb.models import Series, SeriesType


class SeriesTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = SeriesType
        fields = ("id", "name")


class SeriesListSerializer(serializers.ModelSerializer):
    series = serializers.CharField(source="__str__")
    issue_count = serializers.IntegerField(source="num_issues", read_only=True)
    publisher = BasicPublisherSerializer(read_only=True)
    series_type = SeriesTypeSerializer(read_only=True)

    class Meta:
        model = Series
        fields = (
            "id",
            "series",
            "year_began",
            "year_end",
            "volume",
            "issue_count",
            "publisher",
            "series_type",
            "cv_id",
            "gcd_id",
            "modified",
        )


class AssociatedSeriesSerializer(serializers.ModelSerializer):
    series = serializers.CharField(source="__str__")

    class Meta:
        model = Series
        fields = ("id", "series")


class SeriesSerializer(ManyToManyWriteMixin, serializers.ModelSerializer):
    m2m_fields = ("genres", "associated")
    issue_count = serializers.IntegerField(read_only=True)
    resource_url = ResourceURLField()
    status = serializers.ChoiceField(choices=Series.Status.choices)

    class Meta:
        model = Series
        fields = (
            "id",
            "name",
            "sort_name",
            "alt_names",
            "language",
            "volume",
            "series_type",
            "status",
            "publisher",
            "imprint",
            "year_began",
            "year_end",
            "desc",
            "issue_count",
            "genres",
            "associated",
            "cv_id",
            "gcd_id",
            "resource_url",
            "modified",
        )


class SeriesReadSerializer(SeriesSerializer):
    publisher = BasicPublisherSerializer(read_only=True)
    imprint = BasicImprintSerializer(read_only=True)
    series_type = SeriesTypeSerializer(read_only=True)
    status = serializers.CharField(source="get_status_display", read_only=True)
    issue_count = serializers.IntegerField(source="num_issues", read_only=True)
    associated = AssociatedSeriesSerializer(many=True, read_only=True)
    genres = GenreSerializer(many=True, read_only=True)
    attribution = AttributionSerializer(many=True, read_only=True)

    class Meta(SeriesSerializer.Meta):
        fields = (*SeriesSerializer.Meta.fields, "attribution")
