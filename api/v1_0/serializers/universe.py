from rest_framework import serializers

from api.v1_0.serializers import BasicPublisherSerializer
from api.v1_0.serializers.attribution import AttributionSerializer
from api.v1_0.serializers.fields import ResourceURLField
from comicsdb.models import Universe


class UniverseListSerializer(serializers.ModelSerializer):
    class Meta:
        model = Universe
        fields = ("id", "name", "modified")


class UniverseSerializer(serializers.ModelSerializer):
    resource_url = ResourceURLField()

    def update(self, instance: Universe, validated_data):
        """
        Update and return an existing `Universe` instance, given the validated data.
        """
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        return instance

    class Meta:
        model = Universe
        fields = (
            "id",
            "publisher",
            "name",
            "designation",
            "desc",
            "gcd_id",
            "image",
            "resource_url",
            "modified",
        )


class UniverseReadSerializer(UniverseSerializer):
    publisher = BasicPublisherSerializer(read_only=True)
    attribution = AttributionSerializer(many=True, read_only=True)

    class Meta(UniverseSerializer.Meta):
        fields = (*UniverseSerializer.Meta.fields, "attribution")
