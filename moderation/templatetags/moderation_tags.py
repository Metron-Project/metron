from django import template

from moderation import held

register = template.Library()


@register.simple_tag(takes_context=True)
def pending_change(context, obj):
    """The held change waiting for review on ``obj``, or ``None``.

    Its ``viewable`` says whether the current user may open it. Detail pages use it to
    show a link to the change in place of their Edit button, which would be refused.
    """
    return held.pending_change_for(context.get("user"), obj)
