from django.core.exceptions import ValidationError
from rest_framework import serializers

from api.v1_0.serializers.mixins import ModelCleanMixin
from comicsdb.models import Variant
from comicsdb.models.variant import MAX_VARIANTS, TOO_MANY_VARIANTS


class VariantSerializer(ModelCleanMixin, serializers.ModelSerializer):
    def validate(self, attrs):
        attrs = super().validate(attrs)
        issue = attrs.get("issue")
        # Only when the issue gains a variant: a new one, or one moved from another issue.
        if (
            issue
            and (self.instance is None or self.instance.issue_id != issue.pk)
            and issue.variants.count() >= MAX_VARIANTS
        ):
            raise ValidationError(
                {
                    "issue": ValidationError(
                        TOO_MANY_VARIANTS, code="too_many_variants", params={"max": MAX_VARIANTS}
                    )
                }
            )
        return attrs

    def update(self, instance: Variant, validated_data):
        """
        Update and return an existing `Variant` instance, given the validated data.
        """
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        return instance

    class Meta:
        model = Variant
        fields = "__all__"
