from django import forms
from django.utils.translation import gettext_lazy as _
from izaya import LookupWidget

from comicsdb.forms.widgets import BulmaMoneyWidget
from comicsdb.lookups import IssueLookup, SeriesLookup
from comicsdb.models.series import Series
from comicsdb.views.issue_list_helpers import is_reversed_range
from user_collection.models import CollectionItem


class CollectionItemForm(forms.ModelForm):
    """Form for creating and editing collection items."""

    class Meta:
        model = CollectionItem
        fields = (
            "issue",
            "quantity",
            "book_format",
            "grade",
            "grading_company",
            "purchase_date",
            "purchase_price",
            "purchase_store",
            "storage_location",
            "notes",
            "is_read",
        )
        widgets = {
            "issue": LookupWidget(IssueLookup, attrs={"placeholder": _("Search for an issue...")}),
            "quantity": forms.NumberInput(attrs={"min": 1, "placeholder": "1"}),
            "book_format": forms.Select(),
            "grade": forms.Select(attrs={"class": "select"}),
            "grading_company": forms.Select(attrs={"class": "select"}),
            "purchase_date": forms.DateInput(
                attrs={
                    "type": "date",
                    "data-bulma-calendar": "on",
                }
            ),
            "purchase_price": BulmaMoneyWidget(
                attrs={
                    "step": "0.01",
                    "min": "0",
                    "placeholder": "0.00",
                }
            ),
            "purchase_store": forms.TextInput(
                attrs={
                    "placeholder": _("Local Comic Shop"),
                }
            ),
            "storage_location": forms.TextInput(
                attrs={
                    "placeholder": _("Long Box 3"),
                }
            ),
            "notes": forms.Textarea(
                attrs={
                    "placeholder": _("Additional notes (optional)"),
                    "rows": 4,
                }
            ),
        }
        labels = {
            "book_format": _("Format"),
            "grade": _("Grade"),
            "grading_company": _("Grading Company"),
            "purchase_date": _("Date Purchased"),
            "purchase_price": _("Price Paid"),
            "purchase_store": _("Store/Vendor"),
            "is_read": _("Have you read this issue?"),
        }
        help_texts = {
            "issue": _("Search using 'Series Name (Year) #Number' format."),
            "quantity": _("Number of copies you own"),
            "book_format": _("Physical print, digital, or both"),
            "grade": _("Comic book condition grade (CGC scale)"),
            "grading_company": _("Professional grading company (leave blank if user-assessed)"),
            "purchase_date": _("When did you purchase this issue?"),
            "purchase_price": _("How much did you pay?"),
            "purchase_store": _("Where did you buy it?"),
            "storage_location": _("Where is it stored?"),
            "notes": _("Any additional notes about this item"),
            "is_read": _("Mark this if you've read the issue (read dates managed in detail view)"),
        }

    def __init__(self, *args, **kwargs):
        """Initialize form with user context for validation."""
        self.user = kwargs.pop("user", None)
        super().__init__(*args, **kwargs)

    def clean_issue(self):
        """Validate that the issue isn't already in the user's collection.

        On an update the item itself is excluded, so keeping its issue is fine but
        switching to another issue the user already owns is rejected.
        """
        issue = self.cleaned_data.get("issue")
        if self.user and issue:
            duplicates = CollectionItem.objects.filter(user=self.user, issue=issue)
            if self.instance.pk:
                duplicates = duplicates.exclude(pk=self.instance.pk)
            if duplicates.exists():
                raise forms.ValidationError(_("This issue is already in your collection."))
        return issue

    def clean_is_read(self):
        """Refuse to mark an item unread while it still has read dates.

        Read dates are the record of reads, so they're managed on the detail page;
        unticking the box here would otherwise contradict them.
        """
        is_read = self.cleaned_data.get("is_read")
        if not is_read and self.instance.pk and self.instance.read_dates.exists():
            raise forms.ValidationError(
                _("This item has read dates. Remove them on its detail page to mark it as unread.")
            )
        return is_read


class AddIssuesFromSeriesForm(forms.Form):
    """Form for adding multiple issues from a series to a collection."""

    RANGE_CHOICES = [
        ("all", _("All issues")),
        ("range", _("Issue range")),
    ]

    series = forms.ModelChoiceField(
        queryset=Series.objects.select_related("series_type").all(),
        required=True,
        widget=LookupWidget(SeriesLookup, attrs={"placeholder": _("Search for a series...")}),
        label=_("Series"),
        help_text=_("Select the series to add issues from"),
    )

    range_type = forms.ChoiceField(
        choices=RANGE_CHOICES,
        initial="all",
        widget=forms.RadioSelect(),
        label=_("Which issues?"),
        help_text=_("Choose whether to add all issues or specify a range"),
    )

    start_number = forms.CharField(
        required=False,
        max_length=25,
        widget=forms.TextInput(
            attrs={
                "placeholder": _("e.g., 1 or 1.1"),
                "class": "input",
            }
        ),
        label=_("Start Issue Number"),
        help_text=_("Optional: Issue number to start from (leave blank to start from beginning)"),
    )

    end_number = forms.CharField(
        required=False,
        max_length=25,
        widget=forms.TextInput(
            attrs={
                "placeholder": _("e.g., 50"),
                "class": "input",
            }
        ),
        label=_("End Issue Number"),
        help_text=_("Optional: Issue number to end at (leave blank to go to end)"),
    )

    default_format = forms.ChoiceField(
        choices=CollectionItem.BookFormat.choices,
        initial=CollectionItem.BookFormat.PRINT,
        required=False,
        widget=forms.Select(attrs={"class": "select"}),
        label=_("Default Format"),
        help_text=_("The format to use for all added issues"),
    )

    mark_as_read = forms.BooleanField(
        required=False,
        initial=False,
        label=_("Mark as read"),
        help_text=_("Check this to mark all added issues as read"),
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("range_type") != "range":
            return cleaned_data

        start_number = cleaned_data.get("start_number")
        end_number = cleaned_data.get("end_number")
        if not start_number and not end_number:
            raise forms.ValidationError(
                _("Please specify at least a start or end issue number for the range.")
            )
        if is_reversed_range(start_number, end_number):
            raise forms.ValidationError(
                _("The start issue number must not be greater than the end issue number.")
            )
        return cleaned_data
