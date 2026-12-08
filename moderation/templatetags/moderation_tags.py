from django import template

from moderation import conf, held
from moderation.services import effective_tier

register = template.Library()


@register.simple_tag(takes_context=True)
def pending_change(context, obj):
    """The held change waiting for review on ``obj``, or ``None``.

    Its ``viewable`` says whether the current user may open it. Detail pages use it to
    show a link to the change in place of their Edit button, which would be refused.
    """
    return held.pending_change_for(context.get("user"), obj)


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
