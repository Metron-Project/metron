from django import template
from django.core.exceptions import FieldDoesNotExist
from django.utils.text import capfirst

from moderation import conf, held, permissions
from moderation.services import effective_tier

register = template.Library()


@register.simple_tag(takes_context=True)
def pending_change(context, obj):
    """The held change waiting for review on ``obj``, or ``None``.

    Its ``viewable`` says whether the current user may open it. Detail pages use it to
    show a link to the change in place of their Edit button, which would be refused.
    """
    request = context.get("request")
    # A request the authentication middleware hasn't seen (e.g. an error page's) has no
    # user: then the template's, if any.
    if getattr(request, "user", None) is not None:
        return held.pending_change_for(permissions.for_request(request), obj)
    user = context.get("user")
    return held.pending_change_for(permissions.Permissions(user) if user is not None else None, obj)


@register.simple_tag
def moderation_enabled():
    """Whether the review system is switched on."""
    return conf.enabled()


@register.simple_tag
def contributor_tier(user):
    """``user``'s contributor ``Tier``, for a badge, or ``None`` while the review system
    is off.
    """
    if not conf.enabled():
        return None
    return effective_tier(user)


@register.simple_tag
def field_label(record, name):
    """The label of the field ``name`` that history ``record`` changed: its model field's
    translated ``verbose_name`` (``Store date``), or, for a field the model no longer
    has, the name made readable (``store_date`` as ``Store date``).
    """
    try:
        return capfirst(record.instance_type._meta.get_field(name).verbose_name)
    except AttributeError, FieldDoesNotExist:
        return str(name).replace("_", " ").capitalize()
