import re

import pytest
from django.urls import reverse
from django.utils import timezone
from pytest_django.asserts import assertTemplateUsed

from comicsdb.forms.series import SeriesForm
from comicsdb.models import Genre, Imprint, Publisher, Series, SeriesType
from comicsdb.models.attribution import Attribution
from comicsdb.models.issue import Issue
from issue_ratings.models import IssueRating
from pull_list.models import PullList, PullListSeries

HTML_OK_CODE = 200
HTML_REDIRECT_CODE = 302

PAGINATE_TEST_VAL = 35
PAGINATE_DEFAULT_VAL = 28
PAGINATE_DIFF_VAL = PAGINATE_TEST_VAL - PAGINATE_DEFAULT_VAL


@pytest.fixture
def list_of_series(create_user, dc_comics):
    user = create_user()
    series_type = SeriesType.objects.create(name="Ongoing Series")
    for pub_num in range(PAGINATE_TEST_VAL):
        Series.objects.create(
            name=f"Series {pub_num}",
            slug=f"series-{pub_num}",
            sort_name=f"Series {pub_num}",
            year_began=2018,
            publisher=dc_comics,
            volume=f"{pub_num}",
            series_type=series_type,
            status=Series.Status.ONGOING,
            edited_by=user,
            created_by=user,
        )


def test_series_detail(sandman_series, auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(f"/series/{sandman_series.slug}/")
    assert resp.status_code == HTML_OK_CODE


def test_series_redirect(sandman_series, auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(f"/series/{sandman_series.pk}/")
    assert resp.status_code == HTML_REDIRECT_CODE


def test_series_detail_on_pull_list_false_when_not_on_list(sandman_series, auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(f"/series/{sandman_series.slug}/")
    assert resp.status_code == HTML_OK_CODE
    assert resp.context["on_pull_list"] is False


def test_series_detail_on_pull_list_true_when_on_list(sandman_series, auto_login_user):
    client, user = auto_login_user()
    pull_list = PullList.objects.create(user=user)
    PullListSeries.objects.create(pull_list=pull_list, series=sandman_series)
    resp = client.get(f"/series/{sandman_series.slug}/")
    assert resp.status_code == HTML_OK_CODE
    assert resp.context["on_pull_list"] is True


def test_series_detail_average_rating_no_ratings(sandman_series, auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(f"/series/{sandman_series.slug}/")
    assert resp.status_code == HTML_OK_CODE
    assert resp.context["series"].average_rating is None
    assert resp.context["series"].rating_count is None


def test_series_detail_average_rating_across_issues(sandman_series, auto_login_user, create_user):
    client, user = auto_login_user()
    other_user = create_user(username="other_rater")

    issue_one = Issue.objects.create(
        series=sandman_series,
        number="1",
        slug="sandman-1",
        cover_date=timezone.now().date(),
        edited_by=user,
        created_by=user,
    )
    issue_two = Issue.objects.create(
        series=sandman_series,
        number="2",
        slug="sandman-2",
        cover_date=timezone.now().date(),
        edited_by=user,
        created_by=user,
    )
    IssueRating.objects.create(issue=issue_one, user=user, rating=4)
    IssueRating.objects.create(issue=issue_two, user=other_user, rating=2)

    resp = client.get(f"/series/{sandman_series.slug}/")
    assert resp.status_code == HTML_OK_CODE
    assert resp.context["series"].average_rating == 3.0
    assert resp.context["series"].rating_count == 2


def test_series_search_view_url_exists_at_desired_location(auto_login_user):
    client, _ = auto_login_user()
    resp = client.get("/series/search")
    assert resp.status_code == HTML_OK_CODE


def test_series_search_view_url_accessible_by_name(auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(reverse("series:search"))
    assert resp.status_code == HTML_OK_CODE


def test_series_search_view_uses_correct_template(auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(reverse("series:search"))
    assert resp.status_code == HTML_OK_CODE
    assertTemplateUsed(resp, "comicsdb/series_list.html")


def test_series_search_pagination_is_thirty(auto_login_user, list_of_series):
    client, _ = auto_login_user()
    resp = client.get("/series/search?q=seri")
    assert resp.status_code == HTML_OK_CODE
    assert "is_paginated" in resp.context
    assert resp.context["is_paginated"] is True
    assert len(resp.context["series_list"]) == PAGINATE_DEFAULT_VAL


def test_series_search_lists_all_series(auto_login_user, list_of_series):
    client, _ = auto_login_user()
    # Get second page and confirm it has (exactly) remaining 5 items
    resp = client.get("/series/search?page=2&q=ser")
    assert resp.status_code == HTML_OK_CODE
    assert "is_paginated" in resp.context
    assert resp.context["is_paginated"] is True
    assert len(resp.context["series_list"]) == PAGINATE_DIFF_VAL


def test_series_listview_url_exists_at_desired_location(auto_login_user):
    client, _ = auto_login_user()
    resp = client.get("/series/")
    assert resp.status_code == HTML_OK_CODE


def test_series_listview_url_accessible_by_name(auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(reverse("series:list"))
    assert resp.status_code == HTML_OK_CODE


def test_series_listview_uses_correct_template(auto_login_user):
    client, _ = auto_login_user()
    resp = client.get(reverse("series:list"))
    assert resp.status_code == HTML_OK_CODE
    assertTemplateUsed(resp, "comicsdb/series_list.html")


def test_series_listpagination_is_thirty(auto_login_user, list_of_series):
    client, _ = auto_login_user()
    resp = client.get(reverse("series:list"))
    assert resp.status_code == HTML_OK_CODE
    assert "is_paginated" in resp.context
    assert resp.context["is_paginated"] is True
    assert len(resp.context["series_list"]) == PAGINATE_DEFAULT_VAL


def test_series_listlists_second_page(auto_login_user, list_of_series):
    # Get second page and confirm it has (exactly) remaining 7 items
    client, _ = auto_login_user()
    resp = client.get(reverse("series:list") + "?page=2")
    assert resp.status_code == HTML_OK_CODE
    assert "is_paginated" in resp.context
    assert resp.context["is_paginated"] is True
    assert len(resp.context["series_list"]) == PAGINATE_DIFF_VAL


def test_valid_form(dc_comics, single_issue_type):
    form = SeriesForm(
        data={
            "name": "Batman",
            "sort_name": "Batman",
            "slug": "batman",
            "volume": 3,
            "year_began": 2017,
            "year_end": "",
            "series_type": single_issue_type,
            "status": Series.Status.ONGOING,
            "publisher": dc_comics,
            "desc": "The Dark Knight.",
        }
    )
    assert form.is_valid() is True


def test_valid_form_with_alt_names(dc_comics, single_issue_type):
    """alt_names should be parsed as a semicolon-delimited list, tolerating commas in names."""
    form = SeriesForm(
        data={
            "name": "Batman",
            "sort_name": "Batman",
            "slug": "batman",
            "volume": 3,
            "year_began": 2017,
            "year_end": "",
            "series_type": single_issue_type,
            "status": Series.Status.ONGOING,
            "publisher": dc_comics,
            "desc": "The Dark Knight.",
            "alt_names": "Batman, the Dark Knight; Batman & Robin",
        }
    )
    assert form.is_valid() is True
    assert form.cleaned_data["alt_names"] == ["Batman, the Dark Knight", "Batman & Robin"]


@pytest.mark.parametrize("language", ["en", "it"])
def test_valid_form_with_supported_language(dc_comics, single_issue_type, language):
    form = SeriesForm(
        data={
            "name": "Batman",
            "sort_name": "Batman",
            "slug": "batman",
            "volume": 3,
            "year_began": 2017,
            "year_end": "",
            "series_type": single_issue_type,
            "status": Series.Status.ONGOING,
            "publisher": dc_comics,
            "desc": "The Dark Knight.",
            "language": language,
        }
    )
    assert form.is_valid() is True


def test_invalid_form_with_unsupported_language(dc_comics, single_issue_type):
    form = SeriesForm(
        data={
            "name": "Batman",
            "sort_name": "Batman",
            "slug": "batman",
            "volume": 3,
            "year_began": 2017,
            "year_end": "",
            "series_type": single_issue_type,
            "status": Series.Status.ONGOING,
            "publisher": dc_comics,
            "desc": "The Dark Knight.",
            "language": "fr",
        }
    )
    assert form.is_valid() is False
    assert "language" in form.errors
    assert (
        "Currently only English and Italian language Series are supported"
        in form.errors["language"]
    )


def test_language_select_lists_supported_languages_first():
    html = str(SeriesForm()["language"])
    caption = html.index("Not yet supported")
    assert html.index('<option value="en"') < html.index("<hr>") < caption
    assert html.index('<option value="it"') < caption
    assert re.search(r'<option value="en"(?![^>]*disabled)[^>]*>', html)
    assert re.search(r'<option value="fr" disabled>', html)
    assert html.index('<option value="fr"') > caption


def test_language_select_keeps_selected_unsupported_language_enabled():
    html = str(SeriesForm(initial={"language": "fr"})["language"])
    assert '<option value="fr" selected>' in html


def test_form_invalid(dc_comics, single_issue_type):
    form = SeriesForm(
        data={
            "name": "",
            "sort_name": "",
            "slug": "bad-data",
            "volume": "",
            "year_began": "",
            "series_type": single_issue_type,
            "status": Series.Status.ONGOING,
            "publisher": dc_comics,
            "desc": "",
        }
    )
    assert form.is_valid() is False


def _series_form_data(publisher, series_type, **overrides):
    data = {
        "name": "Batman",
        "sort_name": "Batman",
        "volume": 3,
        "year_began": 2017,
        "year_end": "",
        "series_type": series_type,
        "status": Series.Status.ONGOING,
        "publisher": publisher,
        "desc": "The Dark Knight.",
    }
    data.update(overrides)
    return data


@pytest.mark.parametrize(("year_began", "year_end"), [(2017, 2017), (2017, 2018), (1901, "")])
def test_form_valid_years(dc_comics, single_issue_type, year_began, year_end):
    form = SeriesForm(
        data=_series_form_data(
            dc_comics, single_issue_type, year_began=year_began, year_end=year_end
        )
    )
    assert form.is_valid() is True


def test_form_year_end_before_year_began(dc_comics, single_issue_type):
    form = SeriesForm(
        data=_series_form_data(dc_comics, single_issue_type, year_began=2017, year_end=2016)
    )
    assert form.is_valid() is False
    assert form.errors["year_end"] == ["The ending year needs to be after the begin year."]
    assert "year_began" not in form.errors


@pytest.mark.parametrize("field", ["year_began", "year_end"])
@pytest.mark.parametrize("year", [1900, 1850])
def test_form_year_too_early(dc_comics, single_issue_type, field, year):
    form = SeriesForm(data=_series_form_data(dc_comics, single_issue_type, **{field: year}))
    assert form.is_valid() is False
    assert form.errors[field] == ["This year is too far in the past. It must be a year after 1900."]


@pytest.mark.parametrize(
    ("pk", "name"), [(SeriesType.ONE_SHOT, "One-Shot"), (SeriesType.ANNUAL_SERIES, "Annual Series")]
)
@pytest.mark.parametrize("year_end", [2018, 2016, 1850])
def test_form_no_year_end_types_blank_year_end(dc_comics, db, pk, name, year_end):
    series_type, _ = SeriesType.objects.update_or_create(pk=pk, defaults={"name": name})
    form = SeriesForm(
        data=_series_form_data(dc_comics, series_type, year_began=2017, year_end=year_end)
    )
    assert form.is_valid() is True
    assert form.cleaned_data["year_end"] is None


def test_create_series_view(auto_login_user):
    client, _ = auto_login_user()
    response = client.get(reverse("series:create"))
    assert response.status_code == HTML_OK_CODE
    assertTemplateUsed(response, "comicsdb/model_with_attribution_form.html")
    content = response.content.decode()
    # Required fields are marked so the label shows an asterisk.
    assert re.search(r'<label class="label required"\s+for="id_year_began">', content)
    assert re.search(r'<label class="label"\s+for="id_year_end">', content)
    assert "data-year-began" in content
    assert "data-year-end" in content
    assert 'data-no-year-end-types="5,6"' in content


def test_create_series_validform_view(
    auto_login_user, single_issue_type, dc_comics, vertigo_imprint
):
    s_name = "Doom Patrol"
    s_slug = "doom-patrol-2017"
    data = {
        "name": s_name,
        "sort_name": s_name,
        "slug": s_slug,
        "volume": 3,
        "year_began": 2017,
        "year_end": 2018,
        "series_type": single_issue_type.id,
        "status": Series.Status.ONGOING,
        "publisher": dc_comics.id,
        "imprint": vertigo_imprint.id,
        "desc": "Bunch of Misfits",
        "comicsdb-attribution-content_type-object_id-TOTAL_FORMS": 1,
        "comicsdb-attribution-content_type-object_id-INITIAL_FORMS": 0,
        "comicsdb-attribution-content_type-object_id-0-source": "W",
        "comicsdb-attribution-content_type-object_id-0-url": "https://en.wikipedia.org/wiki/Doom_Patrol",
    }
    client, _ = auto_login_user()
    response = client.post(
        reverse("series:create"),
        data=data,
    )
    assert response.status_code == HTML_REDIRECT_CODE
    assert Series.objects.count() == 1
    assert Attribution.objects.count() == 1
    dp = Series.objects.get(slug=s_slug)
    assert dp.name == s_name
    assert dp.sort_name == s_name
    assert dp.slug == s_slug
    assert dp.imprint == vertigo_imprint


def test_series_update_view(auto_login_user, fc_series):
    client, _ = auto_login_user()
    k = {"slug": fc_series.slug}
    response = client.get(reverse("series:update", kwargs=k))
    assert response.status_code == HTML_OK_CODE
    assertTemplateUsed(response, "comicsdb/model_with_attribution_form.html")


# def test_series_update_validform_view(auto_login_user, fc_series, cancelled_type, dc_comics):
#     client, _ = auto_login_user()
#     k = {"slug": fc_series.slug}
#     series_count = Series.objects.count()
#     response = client.post(
#         reverse("series:update", kwargs=k),
#         {
#             "name": "Final Crisis",
#             "sort_name": "Final Crisis",
#             "slug": fc_series.slug,
#             "volume": 3,
#             "year_began": 2017,
#             "year_end": "",
#             "series_type": cancelled_type.id,
#             "publisher": dc_comics.id,
#             "desc": "Blah, Blah.",
#         },
#     )
#     assert response.status_code == HTML_REDIRECT_CODE
#     assert Series.objects.count() == series_count


# Series History Views
def test_series_history_view_requires_login(client, fc_series):
    """Test that history view requires authentication."""
    resp = client.get(reverse("series:history", kwargs={"slug": fc_series.slug}))
    assert resp.status_code == HTML_REDIRECT_CODE


def test_series_history_view_accessible(auto_login_user, fc_series):
    """Test that history view is accessible by name."""
    client, _ = auto_login_user()
    resp = client.get(reverse("series:history", kwargs={"slug": fc_series.slug}))
    assert resp.status_code == HTML_OK_CODE


def test_series_history_uses_correct_template(auto_login_user, fc_series):
    """Test that history view uses the correct template."""
    client, _ = auto_login_user()
    resp = client.get(reverse("series:history", kwargs={"slug": fc_series.slug}))
    assert resp.status_code == HTML_OK_CODE
    assertTemplateUsed(resp, "comicsdb/history_list.html")


def test_series_history_shows_creation(auto_login_user, fc_series):
    """Test that history shows the initial creation record."""
    client, _ = auto_login_user()
    resp = client.get(reverse("series:history", kwargs={"slug": fc_series.slug}))
    assert resp.status_code == HTML_OK_CODE
    assert "history_list" in resp.context
    assert len(resp.context["history_list"]) >= 1


def test_series_history_context(auto_login_user, fc_series):
    """Test that history view context includes object and model name."""
    client, _ = auto_login_user()
    resp = client.get(reverse("series:history", kwargs={"slug": fc_series.slug}))
    assert resp.status_code == HTML_OK_CODE
    assert "object" in resp.context
    assert resp.context["object"] == fc_series
    assert "model_name" in resp.context
    assert resp.context["model_name"] == "series"


def test_series_history_m2m_shows_names(
    auto_login_user, create_user, dc_comics, single_issue_type, no_history_merge
):
    """Test that M2M field changes show object names instead of IDs."""
    user = create_user()
    genre1 = Genre.objects.create(name="Action")
    genre2 = Genre.objects.create(name="Adventure")

    series = Series.objects.create(
        name="Test Series",
        slug="test-series",
        sort_name="Test Series",
        volume=1,
        year_began=2024,
        series_type=single_issue_type,
        publisher=dc_comics,
        created_by=user,
        edited_by=user,
    )

    # Add a genre to trigger M2M history
    series.genres.add(genre1)

    # Add another genre
    series.genres.add(genre2)

    client, _ = auto_login_user()
    resp = client.get(reverse("series:history", kwargs={"slug": series.slug}))
    assert resp.status_code == HTML_OK_CODE

    # Check that the history list has delta information
    history_list = resp.context["history_list"]
    assert len(history_list) >= 2

    # Find a record with delta changes for genres
    found_genre_change = False
    for history_record in history_list:
        if history_record.delta:
            for change in history_record.delta.changes:
                if change.field == "genres":
                    found_genre_change = True
                    # Verify that the change shows names, not just IDs
                    # The values should contain the genre names
                    if change.new:
                        assert "Action" in str(change.new) or "Adventure" in str(change.new)
                    break
        if found_genre_change:
            break

    assert found_genre_change, "Should have found at least one genre change in history"


# Series Filter Tests
def test_series_filter_quick_search(auto_login_user, create_user, dc_comics, single_issue_type):
    """Test quick search filters series names with multi-word support."""
    user = create_user()
    Series.objects.create(
        name="Batman",
        slug="batman-2024",
        sort_name="Batman",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        desc="The Dark Knight detective",
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Superman",
        slug="superman-2024",
        sort_name="Superman",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        desc="Man of Steel",
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Search by name
    resp = client.get("/series/?q=batman")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].name == "Batman"

    # Multi-word search
    resp = client.get("/series/?q=bat+man")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].name == "Batman"


def test_series_filter_multi_word_name_search(
    auto_login_user, create_user, dc_comics, single_issue_type
):
    """Test multi-word series name search."""
    user = create_user()
    Series.objects.create(
        name="Amazing Spider-Man",
        slug="amazing-spider-man",
        sort_name="Amazing Spider-Man",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Spider-Man 2099",
        slug="spider-man-2099",
        sort_name="Spider-Man 2099",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Amazing Fantasy",
        slug="amazing-fantasy",
        sort_name="Amazing Fantasy",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Search for "Amazing Spider" should only match "Amazing Spider-Man"
    resp = client.get("/series/?name=Amazing+Spider")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].name == "Amazing Spider-Man"


def test_series_filter_by_alt_names(auto_login_user, create_user, dc_comics, single_issue_type):
    """Test the dedicated alt_names filter and that quick search also matches it."""
    user = create_user()
    series = Series.objects.create(
        name="Betty and Veronica Spectacular",
        slug="betty-and-veronica-spectacular",
        sort_name="Betty and Veronica Spectacular",
        year_began=1992,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        alt_names=["Betty & Veronica Spectacular"],
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Superman",
        slug="superman-1992",
        sort_name="Superman",
        year_began=1992,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Dedicated alt_names filter
    resp = client.get("/series/?alt_names=Veronica+Spectacular")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].id == series.id

    # Quick search should also match alt_names
    resp = client.get("/series/?q=Betty+%26+Veronica+Spectacular")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].id == series.id


def test_series_filter_by_series_type(auto_login_user, create_user, dc_comics):
    """Test filtering by series type."""
    user = create_user()
    ongoing_type = SeriesType.objects.create(name="Ongoing Series")
    limited_type = SeriesType.objects.create(name="Limited Series")

    Series.objects.create(
        name="Batman",
        slug="batman-ongoing",
        sort_name="Batman",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=ongoing_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Crisis",
        slug="crisis-limited",
        sort_name="Crisis",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=limited_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Filter by ongoing series type
    resp = client.get(f"/series/?series_type={ongoing_type.id}")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].series_type == ongoing_type


def test_series_filter_by_publisher(auto_login_user, create_user, dc_comics, single_issue_type):
    """Test filtering by publisher name."""
    user = create_user()
    marvel = Publisher.objects.create(name="Marvel Comics", slug="marvel-comics", founded=1939)

    Series.objects.create(
        name="Batman",
        slug="batman-dc",
        sort_name="Batman",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Spider-Man",
        slug="spider-man-marvel",
        sort_name="Spider-Man",
        year_began=2024,
        volume=1,
        publisher=marvel,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Filter by publisher name
    resp = client.get("/series/?publisher_name=Marvel")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].publisher == marvel


def test_series_filter_by_year_range(auto_login_user, create_user, dc_comics, single_issue_type):
    """Test filtering by year began range."""
    user = create_user()

    Series.objects.create(
        name="Golden Age Series",
        slug="golden-age",
        sort_name="Golden Age Series",
        year_began=1945,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Silver Age Series",
        slug="silver-age",
        sort_name="Silver Age Series",
        year_began=1965,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Modern Series",
        slug="modern",
        sort_name="Modern Series",
        year_began=2020,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Filter by year range (1960-2000)
    resp = client.get("/series/?year_began_gte=1960&year_began_lte=2000")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].year_began == 1965


def test_series_filter_by_status(auto_login_user, create_user, dc_comics, single_issue_type):
    """Test filtering by series status."""
    user = create_user()

    Series.objects.create(
        name="Ongoing Series",
        slug="ongoing-series",
        sort_name="Ongoing Series",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Cancelled Series",
        slug="cancelled-series",
        sort_name="Cancelled Series",
        year_began=2024,
        volume=1,
        year_end=2024,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.CANCELLED,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Filter by ongoing status
    resp = client.get(f"/series/?status={Series.Status.ONGOING}")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].status == Series.Status.ONGOING


def test_series_filter_by_volume(auto_login_user, create_user, dc_comics, single_issue_type):
    """Test filtering by volume number."""
    user = create_user()

    Series.objects.create(
        name="Batman",
        slug="batman-v1",
        sort_name="Batman",
        volume=1,
        year_began=1940,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Batman",
        slug="batman-v2",
        sort_name="Batman",
        volume=2,
        year_began=2011,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Filter by volume 2
    resp = client.get("/series/?volume=2")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].volume == 2


def test_series_filter_combined(auto_login_user, create_user, dc_comics):
    """Test combining multiple filters."""
    user = create_user()
    ongoing_type = SeriesType.objects.create(name="Ongoing Series")

    Series.objects.create(
        name="Batman",
        slug="batman-2020",
        sort_name="Batman",
        year_began=2020,
        volume=1,
        publisher=dc_comics,
        series_type=ongoing_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Superman",
        slug="superman-2020",
        sort_name="Superman",
        year_began=2020,
        volume=1,
        publisher=dc_comics,
        series_type=ongoing_type,
        status=Series.Status.CANCELLED,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Combine publisher, year, and status filters
    resp = client.get(
        f"/series/?publisher_name=DC&year_began_gte=2020&status={Series.Status.ONGOING}"
    )
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].name == "Batman"


def test_series_list_context_data(auto_login_user):
    """Test that series list provides correct context data for filters."""
    client, _ = auto_login_user()

    # Create a series type
    SeriesType.objects.create(name="Test Type")

    resp = client.get("/series/")
    assert resp.status_code == HTML_OK_CODE

    # Check context has filter data
    assert "series_types" in resp.context
    assert "status_choices" in resp.context
    assert "has_active_filters" in resp.context

    # Check has_active_filters is False when no filters
    assert resp.context["has_active_filters"] is False


def test_series_list_has_active_filters_indicator(auto_login_user):
    """Test that has_active_filters is True when filters are applied."""
    client, _ = auto_login_user()

    resp = client.get("/series/?q=batman")
    assert resp.status_code == HTML_OK_CODE
    assert resp.context["has_active_filters"] is True

    # Check that 'page' parameter doesn't count as active filter
    resp = client.get("/series/?page=1")
    assert resp.status_code == HTML_OK_CODE
    assert resp.context["has_active_filters"] is False


def test_series_filter_by_imprint(auto_login_user, create_user, dc_comics, single_issue_type):
    """Test filtering by imprint name."""
    user = create_user()
    vertigo = Imprint.objects.create(
        name="Vertigo", slug="vertigo", founded=1993, publisher=dc_comics
    )

    Series.objects.create(
        name="Sandman",
        slug="sandman",
        sort_name="Sandman",
        year_began=1989,
        volume=1,
        publisher=dc_comics,
        imprint=vertigo,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )
    Series.objects.create(
        name="Batman",
        slug="batman",
        sort_name="Batman",
        year_began=2024,
        volume=1,
        publisher=dc_comics,
        series_type=single_issue_type,
        status=Series.Status.ONGOING,
        created_by=user,
        edited_by=user,
    )

    client, _ = auto_login_user()

    # Filter by imprint name
    resp = client.get("/series/?imprint_name=Vertigo")
    assert resp.status_code == HTML_OK_CODE
    assert len(resp.context["series_list"]) == 1
    assert resp.context["series_list"][0].imprint == vertigo
