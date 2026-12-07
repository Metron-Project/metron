from django import template

from moderation import conf, held, review

register = template.Library()


@register.simple_tag(takes_context=True)
def pending_change(context, obj):
    """The held change waiting for review on ``obj``, or ``None``.

    Its ``viewable`` says whether the current user may open it. Detail pages use it to
    show a link to the change in place of their Edit button, which would be refused.
    """
    if not conf.enabled():
        return None
    changeset = held.pending_change(obj)
    if changeset is not None:
        user = context.get("user")
        changeset.viewable = user is not None and review.can_view(user, changeset)
    return changeset
