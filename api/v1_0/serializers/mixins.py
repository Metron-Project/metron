import copy

from django.db.models import Model

# The mixins below are described in comments, not docstrings: drf-spectacular uses
# an inherited class docstring as the schema description of every serializer that
# has none of its own.


# Run the model's clean() when validating a serializer, since DRF doesn't call it.
#
# The request's values are applied to a copy of the instance being updated (or a new
# instance on create), so a partial update is checked against the stored values for any
# fields it leaves out. A Django ValidationError raised from validate() is converted
# by DRF into a serializer error, keeping its field keys and error codes.
class ModelCleanMixin:
    def build_instance(self, attrs) -> Model:
        """Return an unsaved model instance with the validated values in `attrs` applied."""
        model = self.Meta.model
        instance = copy.copy(self.instance) if self.instance is not None else model()
        for name, value in attrs.items():
            field = model._meta.get_field(name)
            # Many-to-many values can't be assigned to an instance, and clean() doesn't use them.
            if field.concrete and not field.many_to_many:
                setattr(instance, name, value)
        return instance

    def validate(self, attrs):
        self.build_instance(attrs).clean()
        return attrs


# create()/update() for a ModelSerializer with writable many-to-many fields.
# Unlike ModelSerializer's own, update() writes the many-to-many fields before
# save(), so the history record save() makes holds the whole edit, many-to-many
# values included. List the fields in `m2m_fields`; one left out of a partial
# update keeps its values.
class ManyToManyWriteMixin:
    m2m_fields: tuple[str, ...] = ()

    def _pop_m2m(self, validated_data) -> dict:
        return {
            name: validated_data.pop(name) for name in self.m2m_fields if name in validated_data
        }

    def create(self, validated_data):
        m2m = self._pop_m2m(validated_data)
        instance = self.Meta.model.objects.create(**validated_data)
        for name, values in m2m.items():
            if values:
                getattr(instance, name).add(*values)
        return instance

    def update(self, instance, validated_data):
        m2m = self._pop_m2m(validated_data)
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        for name, values in m2m.items():
            getattr(instance, name).set(values)
        instance.save()
        return instance
