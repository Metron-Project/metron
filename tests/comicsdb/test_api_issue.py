from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from djmoney.money import Money
from PIL import Image as PILImage
from rest_framework import status

from api.v1_0.serializers import VariantSerializer
from comicsdb.models import Credits, Issue, Variant
from comicsdb.models.arc import Arc
from comicsdb.models.character import Character
from comicsdb.models.creator import Creator
from comicsdb.models.credits import Role
from comicsdb.models.series import Series
from comicsdb.models.team import Team
from comicsdb.models.universe import Universe
from comicsdb.models.variant import MAX_VARIANTS
from issue_ratings.models import IssueRating


@pytest.fixture
def create_issue_data(fc_series: Series, fc_arc: Arc, earth_2_universe: Universe):
    return {
        "series": fc_series.id,
        "name": ["This Man, This Monster"],
        "number": "1",
        "cover_date": date(2023, 1, 1),
        "store_date": date(2023, 1, 15),
        "price": Decimal("3.99"),
        "sku": "1022DC019",
        "upc": "76194137738400111",
        "page": 32,
        "arcs": [fc_arc.id],
        "universes": [earth_2_universe.id],
    }


@pytest.fixture
def create_put_data(earth_2_universe: Universe):
    return {
        "name": ["This Man, This Monster", "Blah, Blah"],
        "universes": [earth_2_universe.id],
    }


# Post Tests
def test_unauthorized_post_url(db, api_client, create_issue_data):
    resp = api_client.post(reverse("api:issue-list"), data=create_issue_data)
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


def test_user_post_url(api_client_with_credentials, create_issue_data):
    resp = api_client_with_credentials.post(reverse("api:issue-list"), data=create_issue_data)
    assert resp.status_code == status.HTTP_403_FORBIDDEN


# TODO: Fix Customuser foreign-key IntegrityError when *all* test are ran.
# def test_staff_user_post_url(db, api_client_with_staff_credentials, create_issue_data):
#     resp = api_client_with_staff_credentials.post(
#         reverse("api:issue-list"), data=create_issue_data
#     )
#     assert resp.status_code == status.HTTP_201_CREATED


# Put Tests
def test_unauthorized_put_url(db, api_client, issue_with_arc, create_put_data):
    resp = api_client.put(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk}), data=create_put_data
    )
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


def test_user_put_url(api_client_with_credentials, issue_with_arc, create_put_data):
    resp = api_client_with_credentials.put(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk}), data=create_put_data
    )
    assert resp.status_code == status.HTTP_403_FORBIDDEN


def test_staff_user_put_url(api_client_with_staff_credentials, issue_with_arc, create_put_data):
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk}), data=create_put_data
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data.get("universes") == create_put_data.get("universes")


def test_staff_user_post_invalid_upc(api_client_with_staff_credentials, create_issue_data):
    create_issue_data["upc"] = "76194137738500111"
    resp = api_client_with_staff_credentials.post(reverse("api:issue-list"), data=create_issue_data)
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.data["upc"][0].code == "upc_invalid_check_digit"


def test_staff_user_patch_invalid_upc(api_client_with_staff_credentials, issue_with_arc):
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk}), data={"upc": "12345"}
    )
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.data["upc"][0].code == "upc_invalid_length"


def test_variant_serializer_invalid_upc(basic_issue):
    variant = Variant.objects.create(issue=basic_issue, image="variants/test.jpg")
    serializer = VariantSerializer(variant, data={"upc": "UPC 123"}, partial=True)
    assert not serializer.is_valid()
    assert serializer.errors["upc"][0].code == "upc_not_numeric"


def test_staff_user_patch_legacy_upc(api_client_with_staff_credentials, issue_with_arc):
    url = reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk})
    resp = api_client_with_staff_credentials.patch(
        url, data={"cover_date": "1976-07-01", "upc": "0714860246207"}
    )
    assert resp.status_code == status.HTTP_200_OK

    # Moving the cover date past the legacy cutoff makes the stored UPC's check digit apply.
    resp = api_client_with_staff_credentials.patch(url, data={"cover_date": "1993-01-01"})
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.data["upc"][0].code == "upc_invalid_check_digit"


@pytest.mark.parametrize(
    ("cover_date", "valid"),
    [(date(1976, 7, 1), True), (date(2023, 1, 1), False)],
    ids=["before_cutoff", "from_cutoff"],
)
def test_variant_serializer_legacy_upc(basic_issue, cover_date, valid):
    Issue.objects.filter(pk=basic_issue.pk).update(cover_date=cover_date)
    basic_issue.refresh_from_db()
    variant = Variant.objects.create(issue=basic_issue, image="variants/test.jpg")
    serializer = VariantSerializer(variant, data={"upc": "0714860246207"}, partial=True)
    assert serializer.is_valid() is valid
    if not valid:
        assert serializer.errors["upc"][0].code == "upc_invalid_check_digit"


def test_variant_serializer_create_legacy_upc(basic_issue):
    Issue.objects.filter(pk=basic_issue.pk).update(cover_date=date(2023, 1, 1))
    image = BytesIO()
    PILImage.new("RGB", (1, 1)).save(image, format="PNG")
    image = SimpleUploadedFile("variant.png", image.getvalue(), "image/png")
    data = {"issue": basic_issue.pk, "image": image, "upc": "0714860246207"}
    serializer = VariantSerializer(data=data)
    assert not serializer.is_valid()
    assert set(serializer.errors) == {"upc"}
    assert serializer.errors["upc"][0].code == "upc_invalid_check_digit"


def test_variant_serializer_limits_variants(basic_issue):
    other_issue = Issue.objects.create(
        series=basic_issue.series,
        number="999",
        cover_date=basic_issue.cover_date,
        created_by=basic_issue.created_by,
        edited_by=basic_issue.edited_by,
    )
    Variant.objects.bulk_create(
        Variant(issue=basic_issue, image=f"variants/{i}.jpg") for i in range(MAX_VARIANTS)
    )
    image = BytesIO()
    PILImage.new("RGB", (1, 1)).save(image, format="PNG")
    image = SimpleUploadedFile("variant.png", image.getvalue(), "image/png")
    other = Variant.objects.create(issue=other_issue, image="variants/test.jpg")
    for serializer in (
        VariantSerializer(data={"issue": basic_issue.pk, "image": image}),
        VariantSerializer(other, data={"issue": basic_issue.pk}, partial=True),
    ):
        assert not serializer.is_valid()
        assert serializer.errors["issue"][0].code == "too_many_variants"

    # Variants the issue already has can still be changed.
    data = {"issue": basic_issue.pk, "name": "Cover B"}
    assert VariantSerializer(basic_issue.variants.first(), data=data, partial=True).is_valid()


def test_staff_user_patch_cover_date_rechecks_variant_upcs(
    api_client_with_staff_credentials, issue_with_arc
):
    Issue.objects.filter(pk=issue_with_arc.pk).update(cover_date=date(1976, 7, 1))
    Variant.objects.create(issue=issue_with_arc, image="variants/test.jpg", upc="0714860246207")
    url = reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk})

    # Still before the legacy cutoff, so the variant's UPC needs no check digit.
    resp = api_client_with_staff_credentials.patch(url, data={"cover_date": "1980-01-01"})
    assert resp.status_code == status.HTTP_200_OK

    resp = api_client_with_staff_credentials.patch(url, data={"cover_date": "1993-01-01"})
    assert resp.status_code == status.HTTP_400_BAD_REQUEST
    assert resp.data["cover_date"][0].code == "upc_invalid_check_digit"
    assert "0714860246207" in resp.data["cover_date"][0]

    # Updates that leave the cover date alone don't re-check the variants.
    resp = api_client_with_staff_credentials.patch(url, data={"title": "New Title"})
    assert resp.status_code == status.HTTP_200_OK


# Regular Tests
def test_view_url_accessible_by_name(api_client_with_credentials, list_of_issues):
    resp = api_client_with_credentials.get(reverse("api:issue-list"))
    assert resp.status_code == status.HTTP_200_OK


def test_unauthorized_view_url(api_client, list_of_issues):
    resp = api_client.get(reverse("api:issue-list"))
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


def test_view_url_includes_series_id(api_client_with_credentials, list_of_issues, fc_series):
    resp = api_client_with_credentials.get(reverse("api:issue-list"))
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["results"][0]["series"]["id"] == fc_series.id


def test_filter_by_series_alt_names(api_client_with_credentials, issue_with_arc, fc_series):
    fc_series.alt_names = ["The Crisis"]
    fc_series.save()

    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"series_alt_names": "Crisis"}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == issue_with_arc.id


def test_filter_by_series_q(api_client_with_credentials, issue_with_arc, fc_series):
    # Matches via the primary series name
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"series_q": "final crisis"})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == issue_with_arc.id

    # Matches via the series alt_names
    fc_series.alt_names = ["Crisis on Infinite Worlds"]
    fc_series.save()
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"series_q": "infinite worlds"}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == issue_with_arc.id


def test_get_valid_single_arc(api_client_with_credentials, issue_with_arc):
    resp = api_client_with_credentials.get(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk})
    )
    assert resp.status_code == status.HTTP_200_OK


def test_detail_view_includes_series_alt_names(
    api_client_with_credentials, issue_with_arc, fc_series
):
    fc_series.alt_names = ["Crisis on Infinite Worlds"]
    fc_series.save()

    resp = api_client_with_credentials.get(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk})
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["series"]["alt_names"] == ["Crisis on Infinite Worlds"]


def test_detail_view_includes_series_language(
    api_client_with_credentials, issue_with_arc, fc_series
):
    fc_series.language = "it"
    fc_series.save()

    resp = api_client_with_credentials.get(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk})
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["series"]["language"] == "it"


def test_get_invalid_single_arc(api_client_with_credentials):
    resp = api_client_with_credentials.get(reverse("api:issue-detail", kwargs={"pk": "10"}))
    assert resp.status_code == status.HTTP_404_NOT_FOUND


def test_unauthorized_detail_view_url(api_client, issue_with_arc):
    resp = api_client.get(reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk}))
    assert resp.status_code == status.HTTP_401_UNAUTHORIZED


@pytest.mark.django_db
class TestIssuePriceField:
    @pytest.fixture
    def usd_issue(self, create_user, fc_series):
        user = create_user()
        return Issue.objects.create(
            series=fc_series,
            number="10",
            slug="final-crisis-10",
            cover_date=timezone.now().date(),
            price=Money(Decimal("3.99"), "USD"),
            edited_by=user,
            created_by=user,
        )

    @pytest.fixture
    def gbp_issue(self, create_user, fc_series):
        user = create_user()
        return Issue.objects.create(
            series=fc_series,
            number="11",
            slug="final-crisis-11",
            cover_date=timezone.now().date(),
            price=Money(Decimal("3.99"), "GBP"),
            edited_by=user,
            created_by=user,
        )

    @pytest.fixture
    def base_issue_data(self, fc_series):
        return {
            "series": fc_series.id,
            "number": "99",
            "cover_date": date(2024, 1, 1),
        }

    # Retrieve tests

    def test_retrieve_usd_price_amount(self, api_client_with_credentials, usd_issue):
        resp = api_client_with_credentials.get(
            reverse("api:issue-detail", kwargs={"pk": usd_issue.pk})
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["price"] == "3.99"

    def test_retrieve_usd_price_currency(self, api_client_with_credentials, usd_issue):
        resp = api_client_with_credentials.get(
            reverse("api:issue-detail", kwargs={"pk": usd_issue.pk})
        )
        assert resp.data["price_currency"] == "USD"

    def test_retrieve_gbp_price_amount(self, api_client_with_credentials, gbp_issue):
        resp = api_client_with_credentials.get(
            reverse("api:issue-detail", kwargs={"pk": gbp_issue.pk})
        )
        assert resp.status_code == status.HTTP_200_OK
        assert resp.data["price"] == "3.99"

    def test_retrieve_gbp_price_currency(self, api_client_with_credentials, gbp_issue):
        resp = api_client_with_credentials.get(
            reverse("api:issue-detail", kwargs={"pk": gbp_issue.pk})
        )
        assert resp.data["price_currency"] == "GBP"

    # Patch tests

    def test_patch_usd_string_price(self, api_client_with_staff_credentials, usd_issue):
        url = reverse("api:issue-detail", kwargs={"pk": usd_issue.pk})
        resp = api_client_with_staff_credentials.patch(url, data={"price": "4.99"})
        assert resp.status_code == status.HTTP_200_OK
        detail = api_client_with_staff_credentials.get(url)
        assert detail.data["price"] == "4.99"
        assert detail.data["price_currency"] == "USD"

    def test_patch_gbp_dict_price(self, api_client_with_staff_credentials, usd_issue):
        url = reverse("api:issue-detail", kwargs={"pk": usd_issue.pk})
        resp = api_client_with_staff_credentials.patch(
            url,
            data={"price": {"amount": 3.99, "currency": "GBP"}},
            format="json",
        )
        assert resp.status_code == status.HTTP_200_OK
        detail = api_client_with_staff_credentials.get(url)
        assert detail.data["price"] == "3.99"
        assert detail.data["price_currency"] == "GBP"

    def test_patch_invalid_currency_returns_400(self, api_client_with_staff_credentials, usd_issue):
        resp = api_client_with_staff_credentials.patch(
            reverse("api:issue-detail", kwargs={"pk": usd_issue.pk}),
            data={"price": {"amount": 3.99, "currency": "JPY"}},
            format="json",
        )
        assert resp.status_code == status.HTTP_400_BAD_REQUEST

    # Post tests

    def test_post_usd_string_price(self, api_client_with_staff_credentials, base_issue_data):
        base_issue_data["price"] = "3.99"
        resp = api_client_with_staff_credentials.post(
            reverse("api:issue-list"), data=base_issue_data
        )
        assert resp.status_code == status.HTTP_201_CREATED
        detail = api_client_with_staff_credentials.get(
            reverse("api:issue-detail", kwargs={"pk": resp.data["id"]})
        )
        assert detail.data["price"] == "3.99"
        assert detail.data["price_currency"] == "USD"

    def test_post_gbp_dict_price(self, api_client_with_staff_credentials, base_issue_data):
        base_issue_data["price"] = {"amount": 3.99, "currency": "GBP"}
        resp = api_client_with_staff_credentials.post(
            reverse("api:issue-list"), data=base_issue_data, format="json"
        )
        assert resp.status_code == status.HTTP_201_CREATED
        detail = api_client_with_staff_credentials.get(
            reverse("api:issue-detail", kwargs={"pk": resp.data["id"]})
        )
        assert detail.data["price"] == "3.99"
        assert detail.data["price_currency"] == "GBP"

    def test_post_invalid_currency_returns_400(
        self, api_client_with_staff_credentials, base_issue_data
    ):
        base_issue_data["price"] = {"amount": 3.99, "currency": "JPY"}
        resp = api_client_with_staff_credentials.post(
            reverse("api:issue-list"), data=base_issue_data, format="json"
        )
        assert resp.status_code == status.HTTP_400_BAD_REQUEST


def test_filter_by_creator_id(
    api_client_with_credentials, issue_with_arc: Issue, john_byrne: Creator, writer: Role
):
    credit = Credits.objects.create(issue=issue_with_arc, creator=john_byrne)
    credit.role.add(writer)
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"creator_id": john_byrne.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == issue_with_arc.id


def test_filter_by_creator_id_no_match(
    api_client_with_credentials, issue_with_arc: Issue, john_byrne: Creator
):
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"creator_id": john_byrne.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_filter_by_character_id(
    api_client_with_credentials, basic_issue: Issue, superman: Character
):
    basic_issue.characters.add(superman)
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"character_id": superman.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_character_id_no_match(
    api_client_with_credentials, basic_issue: Issue, superman: Character
):
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"character_id": superman.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_filter_by_team_id(api_client_with_credentials, basic_issue: Issue, teen_titans: Team):
    basic_issue.teams.add(teen_titans)
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"team_id": teen_titans.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_team_id_no_match(
    api_client_with_credentials, basic_issue: Issue, teen_titans: Team
):
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"team_id": teen_titans.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_filter_by_universe_id(
    api_client_with_credentials, basic_issue: Issue, earth_2_universe: Universe
):
    basic_issue.universes.add(earth_2_universe)
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"universe_id": earth_2_universe.id}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_universe_id_no_match(
    api_client_with_credentials, basic_issue: Issue, earth_2_universe: Universe
):
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"universe_id": earth_2_universe.id}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_filter_by_role_id(
    api_client_with_credentials, basic_issue: Issue, john_byrne: Creator, writer: Role
):
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit.role.add(writer)
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"role_id": writer.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_role_id_no_match(api_client_with_credentials, basic_issue: Issue, writer: Role):
    resp = api_client_with_credentials.get(reverse("api:issue-list"), {"role_id": writer.id})
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_list_excludes_rating_fields(api_client_with_credentials, list_of_issues):
    """The list endpoint is high-traffic; rating fields are only exposed on detail."""
    resp = api_client_with_credentials.get(reverse("api:issue-list"))
    assert resp.status_code == status.HTTP_200_OK
    assert "average_rating" not in resp.data["results"][0]
    assert "rating_count" not in resp.data["results"][0]


def test_detail_rating_fields_no_ratings(api_client_with_credentials, issue_with_arc: Issue):
    resp = api_client_with_credentials.get(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk})
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["average_rating"] is None
    assert resp.data["rating_count"] == 0


def test_detail_rating_fields_with_ratings(
    api_client_with_credentials, issue_with_arc: Issue, create_user
):
    user1 = create_user(username="api_rater_1")
    user2 = create_user(username="api_rater_2")
    IssueRating.objects.create(issue=issue_with_arc, user=user1, rating=5)
    IssueRating.objects.create(issue=issue_with_arc, user=user2, rating=3)

    resp = api_client_with_credentials.get(
        reverse("api:issue-detail", kwargs={"pk": issue_with_arc.pk})
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["average_rating"] == 4.0
    assert resp.data["rating_count"] == 2


def test_filter_by_multiple_role_ids(
    api_client_with_credentials, basic_issue: Issue, john_byrne: Creator, writer: Role
):
    penciller = Role.objects.create(name="Penciller", notes="", order=30)
    credit = Credits.objects.create(issue=basic_issue, creator=john_byrne)
    credit.role.add(writer, penciller)
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"role_id": f"{writer.id},{penciller.id}"}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_upc_starts_with(api_client_with_credentials, basic_issue: Issue):
    basic_issue.upc = "76194137738400111"
    basic_issue.save()
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"upc_starts_with": "761941377384"}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_upc_starts_with_no_match(api_client_with_credentials, basic_issue: Issue):
    basic_issue.upc = "76194137738400111"
    basic_issue.save()
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"upc_starts_with": "000000000000"}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_filter_by_cover_date_range(api_client_with_credentials, basic_issue: Issue, fc_series):
    basic_issue.cover_date = date(2024, 1, 1)
    basic_issue.save()
    Issue.objects.create(
        series=fc_series,
        number="2",
        cover_date=date(2024, 6, 1),
        edited_by=basic_issue.edited_by,
        created_by=basic_issue.created_by,
    )
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"),
        {"cover_date_range_after": "2024-01-01", "cover_date_range_before": "2024-01-31"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_cover_date_range_no_match(api_client_with_credentials, basic_issue: Issue):
    basic_issue.cover_date = date(2024, 1, 1)
    basic_issue.save()
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"),
        {"cover_date_range_after": "2024-02-01", "cover_date_range_before": "2024-02-28"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_filter_by_store_date_range(api_client_with_credentials, basic_issue: Issue, fc_series):
    basic_issue.store_date = date(2024, 1, 15)
    basic_issue.save()
    Issue.objects.create(
        series=fc_series,
        number="2",
        cover_date=date(2024, 6, 1),
        store_date=date(2024, 6, 15),
        edited_by=basic_issue.edited_by,
        created_by=basic_issue.created_by,
    )
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"),
        {"store_date_range_after": "2024-01-01", "store_date_range_before": "2024-01-31"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_store_date_range_no_match(api_client_with_credentials, basic_issue: Issue):
    basic_issue.store_date = date(2024, 1, 15)
    basic_issue.save()
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"),
        {"store_date_range_after": "2024-02-01", "store_date_range_before": "2024-02-28"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_filter_by_foc_date_range(api_client_with_credentials, basic_issue: Issue, fc_series):
    basic_issue.foc_date = date(2024, 1, 8)
    basic_issue.save()
    Issue.objects.create(
        series=fc_series,
        number="2",
        cover_date=date(2024, 6, 1),
        foc_date=date(2024, 6, 8),
        edited_by=basic_issue.edited_by,
        created_by=basic_issue.created_by,
    )
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"),
        {"foc_date_range_after": "2024-01-01", "foc_date_range_before": "2024-01-31"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 1
    assert resp.data["results"][0]["id"] == basic_issue.id


def test_filter_by_foc_date_range_no_match(api_client_with_credentials, basic_issue: Issue):
    basic_issue.foc_date = date(2024, 1, 8)
    basic_issue.save()
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"),
        {"foc_date_range_after": "2024-02-01", "foc_date_range_before": "2024-02-28"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == 0


def test_detail_includes_desc_is_solicitation(api_client_with_credentials, solicited_issue):
    resp = api_client_with_credentials.get(
        reverse("api:issue-detail", kwargs={"pk": solicited_issue.pk})
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["desc_is_solicitation"] is True


@pytest.mark.parametrize(("value", "expected_count"), [("true", 1), ("false", 0)])
def test_filter_by_desc_is_solicitation(
    api_client_with_credentials, solicited_issue, value, expected_count
):
    resp = api_client_with_credentials.get(
        reverse("api:issue-list"), {"desc_is_solicitation": value}
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["count"] == expected_count


def test_staff_user_patch_desc_clears_solicitation(
    api_client_with_staff_credentials, solicited_issue
):
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": solicited_issue.pk}),
        data={"desc": "Rewritten by an editor"},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["desc_is_solicitation"] is False
    solicited_issue.refresh_from_db()
    assert solicited_issue.desc_is_solicitation is False


def test_staff_user_patch_lf_copy_of_crlf_desc_keeps_solicitation(
    api_client_with_staff_credentials, solicited_issue
):
    # Descriptions saved through the web form are stored with CRLF newlines.
    solicited_issue.desc = "Line one\r\nLine two"
    solicited_issue.save()
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": solicited_issue.pk}),
        data={"desc": "Line one\nLine two"},
        format="json",
    )
    assert resp.status_code == status.HTTP_200_OK
    solicited_issue.refresh_from_db()
    assert solicited_issue.desc_is_solicitation is True


def test_staff_user_patch_desc_keeps_explicit_solicitation(
    api_client_with_staff_credentials, solicited_issue
):
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": solicited_issue.pk}),
        data={"desc": "Updated solicitation text", "desc_is_solicitation": True},
    )
    assert resp.status_code == status.HTTP_200_OK
    solicited_issue.refresh_from_db()
    assert solicited_issue.desc_is_solicitation is True


def test_staff_user_patch_other_field_keeps_solicitation(
    api_client_with_staff_credentials, solicited_issue
):
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": solicited_issue.pk}), data={"page": 32}
    )
    assert resp.status_code == status.HTTP_200_OK
    solicited_issue.refresh_from_db()
    assert solicited_issue.desc_is_solicitation is True


def test_staff_user_patch_empty_desc_clears_explicit_solicitation(
    api_client_with_staff_credentials, solicited_issue
):
    resp = api_client_with_staff_credentials.patch(
        reverse("api:issue-detail", kwargs={"pk": solicited_issue.pk}),
        data={"desc": "", "desc_is_solicitation": True},
    )
    assert resp.status_code == status.HTTP_200_OK
    assert resp.data["desc_is_solicitation"] is False
    solicited_issue.refresh_from_db()
    assert solicited_issue.desc_is_solicitation is False


def test_detail_includes_credits_of_creators_sharing_a_name(
    api_client_with_credentials, create_user, basic_issue: Issue, john_byrne: Creator
):
    user = create_user()
    namesake = Creator.objects.create(
        name=john_byrne.name, slug="john-byrne-2", edited_by=user, created_by=user
    )
    Credits.objects.create(issue=basic_issue, creator=john_byrne)
    Credits.objects.create(issue=basic_issue, creator=namesake)
    resp = api_client_with_credentials.get(
        reverse("api:issue-detail", kwargs={"pk": basic_issue.pk})
    )
    assert resp.status_code == status.HTTP_200_OK
    assert {credit["id"] for credit in resp.data["credits"]} == {john_byrne.id, namesake.id}
