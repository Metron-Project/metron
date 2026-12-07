from django import forms
from django.utils.translation import gettext_lazy as _

from moderation.models import ChangeSet, GuidelineIssue, ReviewComment
from moderation.services import ROOT_MODELS

#: The queue's age filter: changes at least this many days old.
AGE_CHOICES = (
    ("", _("Any age")),
    ("1", _("Over a day old")),
    ("7", _("Over a week old")),
    ("30", _("Over a month old")),
)


def _model_choices():
    names = sorted(label.split(".")[1] for label in ROOT_MODELS)
    return [("", _("All models")), *[(name, name.title()) for name in names]]


class QueueFilterForm(forms.Form):
    model = forms.ChoiceField(label=_("Model"), required=False, choices=_model_choices)
    contributor = forms.CharField(label=_("Contributor"), required=False, max_length=150)
    age = forms.ChoiceField(label=_("Age"), required=False, choices=AGE_CHOICES)
    mode = forms.ChoiceField(
        label=_("Mode"),
        required=False,
        choices=[("", _("Any mode")), *ChangeSet.Mode.choices],
    )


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
