from django import forms
from django.apps import apps
from django.core.exceptions import NON_FIELD_ERRORS
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _

from moderation.models import ChangeSet, Flag, GuidelineIssue, ReviewComment
from moderation.services import ROOT_MODELS

#: The queue's age filter: changes at least this many days old.
AGE_CHOICES = (
    ("", _("Any age")),
    ("1", _("Over a day old")),
    ("7", _("Over a week old")),
    ("30", _("Over a month old")),
)


def error_messages(form):
    """``form``'s errors as messages, each field's named by its label (or its name, if it
    has none).
    """
    return [
        str(error)
        if name == NON_FIELD_ERRORS or name not in form.fields
        else f"{form.fields[name].label or capfirst(name)}: {error}"
        for name, errors in form.errors.items()
        for error in errors
    ]


def _model_choices():
    """The root models, by name, labelled with their (translated) verbose names."""
    models = sorted(
        (apps.get_model(label) for label in ROOT_MODELS), key=lambda m: m._meta.model_name
    )
    return [
        ("", _("All models")),
        *[(model._meta.model_name, capfirst(model._meta.verbose_name)) for model in models],
    ]


class QueueFilterForm(forms.Form):
    mode = forms.ChoiceField(
        label=_("Mode"),
        required=False,
        choices=[("", _("Held and live")), *ChangeSet.Mode.choices],
    )
    model = forms.ChoiceField(label=_("Model"), required=False, choices=_model_choices)
    contributor = forms.CharField(label=_("Contributor"), required=False, max_length=150)
    age = forms.ChoiceField(label=_("Age"), required=False, choices=AGE_CHOICES)


class ReviewCommentForm(forms.ModelForm):
    class Meta:
        model = ReviewComment
        fields = ("guideline", "body")
        labels = {"guideline": _("Guideline"), "body": _("Comment")}
        widgets = {"body": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["guideline"].queryset = GuidelineIssue.objects.filter(active=True)
        self.fields["guideline"].required = False
        self.fields["body"].required = False

    def clean(self):
        cleaned = super().clean()
        if not (cleaned.get("body") or "").strip() and not cleaned.get("guideline"):
            raise forms.ValidationError(_("Write a comment or pick a guideline."))
        return cleaned


class FlagForm(forms.Form):
    target = forms.ChoiceField(label=_("What is wrong"), choices=Flag.Target.choices)
    reason = forms.CharField(
        label=_("Why"), max_length=2000, widget=forms.Textarea(attrs={"rows": 3})
    )

    def __init__(self, *args, targets=None, **kwargs):
        """``targets``: the ``Flag.Target`` values the user may flag, if not all."""
        super().__init__(*args, **kwargs)
        if targets is not None:
            self.fields["target"].choices = [
                choice for choice in Flag.Target.choices if choice[0] in targets
            ]


class ResolveFlagForm(forms.Form):
    #: The submit button pressed: "uphold" or "dismiss".
    decision = forms.ChoiceField(choices=[("uphold", _("Uphold")), ("dismiss", _("Dismiss"))])
    note = forms.CharField(
        label=_("Note"),
        required=False,
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 2}),
    )
    revert = forms.BooleanField(label=_("Also revert the change"), required=False)
