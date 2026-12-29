from django.core.exceptions import ValidationError
from django.forms import (
    BaseInlineFormSet,
    ClearableFileInput,
    ModelForm,
    TextInput,
    inlineformset_factory,
)

from comicsdb.forms.widgets import BulmaMoneyWidget
from comicsdb.models import Variant
from comicsdb.models.issue import Issue
from comicsdb.models.variant import MAX_VARIANTS, TOO_MANY_VARIANTS


class VariantForm(ModelForm):
    class Meta:
        model = Variant
        fields = ("image", "name", "price", "sku", "upc")
        widgets = {
            "name": TextInput(attrs={"class": "input"}),
            "price": BulmaMoneyWidget(),
            "sku": TextInput(attrs={"class": "input"}),
            "upc": TextInput(attrs={"class": "input"}),
            "image": ClearableFileInput(),
        }


class BaseVariantFormset(BaseInlineFormSet):
    def clean(self):
        """Limit the issue to MAX_VARIANTS.

        Not the formset's validate_max: it would refuse every edit to an issue that already
        has more, where this only keeps the issue from gaining any.
        """
        super().clean()
        kept = sum(
            1
            for form in self.forms
            if (form.instance.pk or form.has_changed()) and not self._should_delete_form(form)
        )
        if kept > MAX_VARIANTS and kept > self.get_queryset().count():
            raise ValidationError(
                TOO_MANY_VARIANTS, code="too_many_variants", params={"max": MAX_VARIANTS}
            )


VariantFormset = inlineformset_factory(
    Issue,
    Variant,
    form=VariantForm,
    formset=BaseVariantFormset,
    extra=3,
    max_num=MAX_VARIANTS,
    can_delete=True,
)
