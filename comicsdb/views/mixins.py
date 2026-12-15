"""
Mixins for comicsdb views to reduce code duplication.
"""

import logging
import operator
from functools import reduce

from django.core.exceptions import BadRequest
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views import View
from django.views.generic import RedirectView

from comicsdb.forms.attribution import AttributionFormSet
from comicsdb.forms.issue import MINIMUM_YEAR
from comicsdb.models.attribution import Attribution
from comicsdb.models.series import SeriesType
from comicsdb.views.constants import DETAIL_PAGINATE_BY
from comicsdb.views.issue_list_helpers import SORT_OPTIONS, build_active_filters

LOGGER = logging.getLogger(__name__)


class SortableIssueListMixin:
    """Add the issue sort dropdown (``sort_options`` / ``current_sort``) to the context.

    The view is still responsible for ordering its queryset with ``apply_sort``.
    """

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["sort_options"] = SORT_OPTIONS
        context["current_sort"] = self.request.GET.get("sort", "")
        return context


class FilterableIssueListMixin(SortableIssueListMixin):
    """Add the issue filter form choices and active-filter chips to the context.

    For views whose queryset is filtered with ``IssueViewFilter``.
    """

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        series_types = list(SeriesType.objects.values("id", "name").order_by("name"))
        context["series_type"] = series_types
        # Active filters = any GET param that isn't paging or sorting.
        context["has_active_filters"] = any(key not in ("page", "sort") for key in self.request.GET)
        type_names = {str(t["id"]): t["name"] for t in series_types}
        context["active_filters"] = build_active_filters(self.request, type_names=type_names)
        return context


class FormsetEditMixin:
    """Build and save a model form together with its inline formsets.

    Separates building the forms from saving them, so the same code can save a
    contributor's edit live (``form_valid``) or later on their behalf, e.g. when a held
    change is approved in review. Views implement ``get_formsets``; ``save_forms`` saves
    the form, then each formset against the saved object, in order.
    """

    #: Whether saving the form creates the object, which also sets ``created_by``.
    creates_object = False

    def get_formsets(self, data=None, files=None):
        """Return ``{context name: formset}`` for ``self.object``, bound to ``data`` and
        ``files`` when given.
        """
        raise NotImplementedError(f"{self.__class__.__name__} must define get_formsets()")

    def formsets_valid(self, form, formsets):
        """Validate every formset (each one, so all their errors are collected)."""
        return all([formset.is_valid() for formset in formsets.values()])

    def save_forms(self, form, formsets, user):
        """Save ``form`` and then ``formsets`` as ``user``; return the saved object.

        Callers run this inside a transaction, after ``form`` and ``formsets_valid``
        have passed.
        """
        if self.creates_object:
            form.instance.created_by = user
        form.instance.edited_by = user
        self.object = form.save()
        for formset in formsets.values():
            formset.instance = self.object
            formset.save()
        return self.object


class AttributionCreateMixin(FormsetEditMixin):
    """
    Mixin for CreateViews that handle attribution formsets.

    Expects the view to have:
    - model attribute set
    - form_class attribute set
    - template_name = "comicsdb/model_with_attribution_form.html"

    Optionally override:
    - title: String for the page title (defaults to "Add {ModelName}")
    - log_message: String for logging (defaults to "{model_name}: %s was created by %s")
    """

    creates_object = True
    title = None
    log_message = None

    def get_title(self):
        """Get the title for the create page."""
        if self.title:
            return self.title
        return f"Add {self.model.__name__}"

    def get_log_message(self):
        """Get the log message format string."""
        if self.log_message:
            return self.log_message
        return f"{self.model.__name__}: %s was created by %s"

    def get_formsets(self, data=None, files=None):
        return {"attribution": AttributionFormSet(data)}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.get_title()
        context["minimum_year"] = MINIMUM_YEAR
        context.update(self.get_formsets(self.request.POST or None))
        return context

    def form_valid(self, form):
        formsets = self.get_formsets(self.request.POST)
        with transaction.atomic():
            if not self.formsets_valid(form, formsets):
                return super().form_invalid(form)
            self.save_forms(form, formsets, self.request.user)

        LOGGER.info(self.get_log_message(), form.instance.name, self.request.user)
        # Not super().form_valid(): it would call form.save() a second time.
        return HttpResponseRedirect(self.get_success_url())


class AttributionUpdateMixin(FormsetEditMixin):
    """
    Mixin for UpdateViews that handle attribution formsets.

    Expects the view to have:
    - model attribute set
    - form_class attribute set
    - template_name = "comicsdb/model_with_attribution_form.html"
    - attribution_field: Name of the field in Attribution model (e.g., "arcs", "characters")

    Optionally override:
    - get_title(): Method that returns title string
    - log_message: String for logging (defaults to "{model_name}: %s was updated by %s")
    """

    attribution_field = None
    log_message = None

    def get_title(self):
        """
        Get the title for the update page.
        Override this method to customize the title.
        """
        obj = self.object
        return f"Edit information for {obj}"

    def get_log_message(self):
        """Get the log message format string."""
        if self.log_message:
            return self.log_message
        return f"{self.model.__name__}: %s was updated by %s"

    def get_attribution_queryset(self):
        """Get the queryset for existing attributions."""
        if not self.attribution_field:
            raise NotImplementedError(
                f"{self.__class__.__name__} must define 'attribution_field' attribute"
            )
        filter_kwargs = {self.attribution_field: self.object}
        return Attribution.objects.filter(**filter_kwargs)

    def get_formsets(self, data=None, files=None):
        attribution = AttributionFormSet(
            data,
            instance=self.object,
            queryset=self.get_attribution_queryset(),
            prefix="attribution",
        )
        if data is not None:
            attribution.full_clean()
        return {"attribution": attribution}

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["title"] = self.get_title()
        context["minimum_year"] = MINIMUM_YEAR
        context.update(self.get_formsets(self.request.POST or None))
        return context

    def form_valid(self, form):
        formsets = self.get_formsets(self.request.POST)
        with transaction.atomic():
            if not self.formsets_valid(form, formsets):
                return super().form_invalid(form)
            self.save_forms(form, formsets, self.request.user)

        LOGGER.info(self.get_log_message(), form.instance.name, self.request.user)
        # Not super().form_valid(): it would call form.save() a second time, outside the
        # transaction.
        return HttpResponseRedirect(self.get_success_url())


class NavigationMixin:
    """
    Mixin for DetailViews that adds next/previous navigation.

    Adds a "navigation" dict to context with next_{model} and previous_{model} keys.
    Override get_navigation_queryset() to customize the base queryset.
    Override get_ordering_field() to change the field used for ordering (default: "name").
    """

    def get_ordering_field(self):
        """Get the field name used for ordering. Default is 'name'."""
        return "name"

    def get_navigation_queryset(self):
        """Get the base queryset for navigation. Default is all objects."""
        return self.model.objects.all()

    def get_navigation_context(self):
        """Get the navigation context dict."""
        obj = self.object
        ordering_field = self.get_ordering_field()
        qs = self.get_navigation_queryset().order_by(ordering_field)

        # Build filter kwargs dynamically
        gt_filter = {f"{ordering_field}__gt": getattr(obj, ordering_field)}
        lt_filter = {f"{ordering_field}__lt": getattr(obj, ordering_field)}

        next_obj = qs.filter(**gt_filter).first()
        previous_obj = qs.filter(**lt_filter).last()

        model_name = self.model.__name__.lower()
        return {
            f"next_{model_name}": next_obj,
            f"previous_{model_name}": previous_obj,
        }

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["navigation"] = self.get_navigation_context()
        return context


class SearchMixin:
    """
    Mixin for ListView that adds search functionality.

    Searches for query parameter 'q' in GET request.
    Override get_search_fields() to specify which fields to search.
    Override get_search_operator() to change AND/OR logic (default: AND).
    """

    def get_search_fields(self):
        """
        Return a list of field lookups to search.
        Example: ["name__icontains", "alias__icontains"]
        """
        return ["name__icontains"]

    def get_search_operator(self):
        """Get the operator to combine search terms. Default is operator.and_"""
        return operator.and_

    def get_search_queryset(self, queryset, query):
        """Apply search filters to the queryset."""
        query_list = query.split()
        search_fields = self.get_search_fields()
        operator_func = self.get_search_operator()

        # Build Q objects for each query term across all search fields
        q_objects = []
        for q_term in query_list:
            # For each term, create Q objects for all search fields (OR together)
            field_q_objects = [Q(**{field: q_term}) for field in search_fields]
            # Combine field Q objects with OR
            if len(field_q_objects) > 1:
                combined_field_q = reduce(lambda a, b: a | b, field_q_objects)
            else:
                combined_field_q = field_q_objects[0]
            q_objects.append(combined_field_q)

        # Combine term Q objects with the specified operator (AND by default)
        if q_objects:
            final_q = reduce(operator_func, q_objects)
            return queryset.filter(final_q)

        return queryset

    def get_queryset(self):
        result = super().get_queryset()
        if query := self.request.GET.get("q"):
            result = self.get_search_queryset(result, query)
        return result


class SlugRedirectView(RedirectView):
    """
    Generic redirect view that redirects from pk-based URL to slug-based URL.

    Set the model and url_name attributes on the subclass.

    Example:
        class ArcDetailRedirect(SlugRedirectView):
            model = Arc
            url_name = "arc:detail"
    """

    model = None
    url_name = None

    def get_redirect_url(self, pk):
        if not self.model:
            raise NotImplementedError(f"{self.__class__.__name__} must define 'model' attribute")
        if not self.url_name:
            raise NotImplementedError(f"{self.__class__.__name__} must define 'url_name' attribute")
        obj = get_object_or_404(self.model, pk=pk)
        return reverse(self.url_name, kwargs={"slug": obj.slug})


# PostgreSQL's OFFSET and LIMIT are bigints.
MAX_SQL_OFFSET = 2**63 - 1
_OFFSET_ERROR = "offset must be a non-negative integer within range"


class LazyLoadMixin(View):
    """
    Base mixin for HTMX lazy-loading endpoints.

    Handles common pagination logic for detail view load-more buttons.
    Reduces code duplication across load-more view classes.

    Required attributes:
    - model: The parent model class (e.g., Universe, Team)
    - relation_name: Name of the relation to paginate (e.g., "characters", "teams")
    - template_name: Path to the partial template
      (e.g., "comicsdb/partials/universe_character_items.html")
    - context_object_name: Key for items in template context (e.g., "characters")
    - slug_context_name: Key for parent slug in template context (e.g., "universe_slug")

    Override methods for custom behavior:
    - get_parent_object(): Customize how the parent is looked up (e.g. to restrict access)
    - get_queryset(): Customize the queryset (useful for complex queries with annotations)
    - get_total_count(): Customize how total count is calculated
    - get_limit(): Change pagination size (defaults to DETAIL_PAGINATE_BY)

    Example:
        class UniverseCharactersLoadMore(LazyLoadMixin):
            model = Universe
            relation_name = "characters"
            template_name = "comicsdb/partials/universe_character_items.html"
            context_object_name = "characters"
            slug_context_name = "universe_slug"
    """

    model = None
    relation_name = None
    template_name = None
    context_object_name = None
    slug_context_name = None

    def get_limit(self):
        """Get the pagination limit. Override to customize."""
        return DETAIL_PAGINATE_BY

    def get_offset(self):
        """Parse the ``offset`` query parameter; a missing one is 0.

        Like ``int()``, surrounding whitespace and a leading ``+`` are allowed.
        Raises BadRequest (400) for anything but a non-negative integer small
        enough that ``offset + limit`` fits the database's bigint OFFSET/LIMIT.
        Anything else would fail as a 500 when converted or used to slice.
        """
        raw = self.request.GET.get("offset", "0").strip().removeprefix("+")
        # The length check keeps int() well inside Python's digit limit.
        if not (raw.isascii() and raw.isdigit()) or len(raw) > len(str(MAX_SQL_OFFSET)):
            raise BadRequest(_OFFSET_ERROR)
        offset = int(raw)
        if offset + self.get_limit() > MAX_SQL_OFFSET:
            raise BadRequest(_OFFSET_ERROR)
        return offset

    def get_parent_object(self, slug):
        """Look up the parent object. Override to restrict which objects are served."""
        return get_object_or_404(self.model, slug=slug)

    def get_queryset(self, parent_object, offset, limit):
        """
        Get the paginated queryset.
        Override for complex queries (e.g., with select_related, annotations).
        Default uses the relation name to get items.
        """
        if not self.relation_name:
            raise NotImplementedError(
                f"{self.__class__.__name__} must define 'relation_name' attribute"
            )
        relation = getattr(parent_object, self.relation_name)
        return relation.all()[offset : offset + limit]

    def get_total_count(self, parent_object):
        """
        Get total count for has_more calculation.
        Override for custom count logic.
        """
        if not self.relation_name:
            raise NotImplementedError(
                f"{self.__class__.__name__} must define 'relation_name' attribute"
            )
        relation = getattr(parent_object, self.relation_name)
        return relation.count()

    def get_context_data(self, parent_object, items, has_more, next_offset, slug):
        """
        Build the context dict for rendering.
        Override to add additional context variables.
        """
        if not self.context_object_name:
            raise NotImplementedError(
                f"{self.__class__.__name__} must define 'context_object_name' attribute"
            )
        if not self.slug_context_name:
            raise NotImplementedError(
                f"{self.__class__.__name__} must define 'slug_context_name' attribute"
            )

        return {
            self.context_object_name: items,
            "has_more": has_more,
            "next_offset": next_offset,
            self.slug_context_name: slug,
        }

    def get(self, request, slug):
        """Handle GET request for lazy loading."""
        if not self.model:
            raise NotImplementedError(f"{self.__class__.__name__} must define 'model' attribute")
        if not self.template_name:
            raise NotImplementedError(
                f"{self.__class__.__name__} must define 'template_name' attribute"
            )

        parent_object = self.get_parent_object(slug)
        offset = self.get_offset()
        limit = self.get_limit()

        items = self.get_queryset(parent_object, offset, limit)
        total_count = self.get_total_count(parent_object)
        has_more = total_count > offset + limit

        context = self.get_context_data(parent_object, items, has_more, offset + limit, slug)
        return render(request, self.template_name, context)
