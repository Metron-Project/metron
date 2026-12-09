from django.conf import settings
from django.contrib.postgres.forms import SimpleArrayField
from django.forms import (
    CharField,
    ModelChoiceField,
    ModelForm,
    NumberInput,
    Select,
    ValidationError,
)
from django.utils.translation import gettext_lazy as _
from izaya import LookupWidget

from comicsdb.lookups import ImprintLookup, PublisherLookup, SeriesLookup
from comicsdb.models import Imprint, Publisher, Series, SeriesType

# Series_Type objects id's
HC = 8
OMNI = 15
TPB = 10

# Years must be after this one.
MINIMUM_YEAR = 1900

# Series types that never have an ending year, so "Year Ended" is blanked and disabled.
NO_YEAR_END_TYPES = (SeriesType.ONE_SHOT, SeriesType.ANNUAL_SERIES)

YEAR_TOO_EARLY_MSG = _("This year is too far in the past. It must be a year after 1900.")
YEAR_END_BEFORE_BEGAN_MSG = _("The ending year needs to be after the begin year.")


SeriesWidget = LookupWidget(SeriesLookup)

MultiSeriesWidget = LookupWidget(SeriesLookup, multiple=True)


class LanguageSelect(Select):
    """Lists the languages in settings.LANGUAGES first, then the rest disabled."""

    template_name = "comicsdb/widgets/language_select.html"

    def get_context(self, name, value, attrs):
        context = super().get_context(name, value, attrs)
        supported_codes = {code for code, _ in settings.LANGUAGES}
        supported, unsupported = [], []
        for _group, options, _index in context["widget"]["optgroups"]:
            for option in options:
                if option["value"] in ("", None) or option["value"] in supported_codes:
                    supported.append(option)
                else:
                    # Leave an already-selected legacy value enabled so it is submitted
                    # and clean_language() reports it, rather than silently blanking it.
                    if not option["selected"]:
                        option["attrs"]["disabled"] = True
                    unsupported.append(option)
        context["widget"]["supported_options"] = supported
        context["widget"]["unsupported_options"] = unsupported
        return context


class SeriesForm(ModelForm):
    required_css_class = "required"

    publisher = ModelChoiceField(
        queryset=Publisher.objects.all(),
        label=_("Publisher"),
        widget=LookupWidget(PublisherLookup),
    )
    imprint = ModelChoiceField(
        queryset=Imprint.objects.all(),
        label=_("Imprint"),
        widget=LookupWidget(ImprintLookup),
        required=False,
    )
    alt_names = SimpleArrayField(
        CharField(max_length=255),
        delimiter=";",
        label=_("Alternative Names"),
        help_text=_("Separate multiple alternative names with a semicolon"),
        required=False,
    )

    class Meta:
        model = Series
        fields = [
            "name",
            "sort_name",
            "alt_names",
            "language",
            "volume",
            "year_began",
            "year_end",
            "series_type",
            "status",
            "collection",
            "publisher",
            "imprint",
            "cv_id",
            "gcd_id",
            "desc",
            "genres",
            "associated",
        ]
        widgets = {
            "associated": MultiSeriesWidget,
            "language": LanguageSelect(attrs={"class": "language-select"}),
            # Read by static/site/js/series-form-validation.js for live validation.
            "year_began": NumberInput(
                attrs={"data-year-began": "", "data-year-min-error": YEAR_TOO_EARLY_MSG}
            ),
            "year_end": NumberInput(
                attrs={
                    "data-year-end": "",
                    "data-year-min-error": YEAR_TOO_EARLY_MSG,
                    "data-year-order-error": YEAR_END_BEFORE_BEGAN_MSG,
                }
            ),
            "series_type": Select(
                attrs={"data-no-year-end-types": ",".join(str(t) for t in NO_YEAR_END_TYPES)}
            ),
        }
        help_texts = {
            "volume": _(
                "This is <strong>not</strong> the year the series began. "
                "If you have a question, contact the site administrator."
            ),
            "sort_name": _(
                'The series name without these articles at the beginning: "A", "An", or "The".'
            ),
            "year_end": _(
                "Leave blank if this series is ongoing, for a One-Shot, or for an Annual."
            ),
            "associated": _(
                "Associate the series with another series. For example, "
                "an annual with it's primary series."
            ),
            "genres": _("Hold down “Control”, or “Command” on a Mac, to select more than one."),
            "collection": _(
                "Whether a series has a collection title. "
                "Normally this only applies to Trade Paperbacks. "
                "For example, the 2015 Deathstroke Trade Paperback which has a collection "
                "title of 'Gods of War'."
            ),
        }
        labels = {"associated": _("Associated Series"), "collection": _("Allow collection title?")}

        field_order = [
            "name",
            "sort_name",
            "alt_names",
            "language",
            "volume",
            "year_began",
            "year_end",
            "series_type",
            "status",
            "collection",
            "publisher",
            "imprint",
            "cv_id",
            "gcd_id",
            "desc",
            "genres",
            "associated",
        ]

    @staticmethod
    def _check_year(year):
        if year is not None and year <= MINIMUM_YEAR:
            raise ValidationError(YEAR_TOO_EARLY_MSG)
        return year

    def clean_year_began(self):
        return self._check_year(self.cleaned_data.get("year_began"))

    def clean_year_end(self):
        return self._check_year(self.cleaned_data.get("year_end"))

    def clean(self):
        cleaned_data = super().clean()
        series_type = cleaned_data.get("series_type")
        if series_type is not None and series_type.id in NO_YEAR_END_TYPES:
            # These types have no ending year: drop any value (and its errors) instead.
            cleaned_data["year_end"] = None
            self.errors.pop("year_end", None)
            return cleaned_data
        year_began = cleaned_data.get("year_began")
        year_end = cleaned_data.get("year_end")
        if year_began is not None and year_end is not None and year_end < year_began:
            self.add_error("year_end", YEAR_END_BEFORE_BEGAN_MSG)
        return cleaned_data

    def clean_cv_id(self):
        cvid = self.cleaned_data["cv_id"]
        if cvid:
            try:
                series_type = self.cleaned_data["series_type"]
            except KeyError:
                return None
            # Don't allow cv_id information for Trade Paperbacks. Refer to:
            # https://github.com/Metron-Project/metron/issues/219
            if series_type.id == TPB:
                msg = _(
                    "Adding a Comic Vine ID  is not allowed for Trade Paperbacks, "
                    "due to the consolidation work being done there."
                )
                raise ValidationError(msg)
        return cvid

    def clean_language(self):
        language = self.cleaned_data.get("language")
        allowed = {code for code, _ in settings.LANGUAGES}
        if language and language not in allowed:
            raise ValidationError(
                _("Currently only English and Italian language Series are supported")
            )
        return language

    def clean_associated(self):
        assoc = self.cleaned_data["associated"]
        if assoc:
            series_type = self.cleaned_data.get("series_type")
            if series_type is None:
                return assoc
            # If adding an associated series and self.series_type is a TPB, OMNI, or HC
            # raise a validation error.
            if series_type.id in [HC, OMNI, TPB]:
                raise ValidationError(
                    _("Collections are not allowed to have an associated series.")
                )
        return assoc
