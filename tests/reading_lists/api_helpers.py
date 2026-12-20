"""URL and lookup helpers shared by the Reading List API write tests."""

from django.urls import reverse


def detail_url(reading_list):
    return reverse("api:reading_list-detail", kwargs={"pk": reading_list.pk})


def add_items_url(reading_list):
    return reverse("api:reading_list-add-items", kwargs={"pk": reading_list.pk})


def update_item_url(reading_list, item):
    return reverse(
        "api:reading_list-update-item", kwargs={"pk": reading_list.pk, "item_pk": item.pk}
    )


def remove_item_url(reading_list, item):
    return reverse(
        "api:reading_list-remove-item", kwargs={"pk": reading_list.pk, "item_pk": item.pk}
    )


def set_order_url(reading_list):
    return reverse("api:reading_list-set-order", kwargs={"pk": reading_list.pk})


def update_items_url(reading_list):
    return reverse("api:reading_list-update-items", kwargs={"pk": reading_list.pk})


def remove_items_url(reading_list):
    return reverse("api:reading_list-remove-items", kwargs={"pk": reading_list.pk})


def item_ids(reading_list):
    return list(reading_list.reading_list_items.order_by("order").values_list("pk", flat=True))


def item_orders(reading_list):
    return list(reading_list.reading_list_items.order_by("order").values_list("order", flat=True))


def item_issue_ids(reading_list):
    return list(
        reading_list.reading_list_items.order_by("order").values_list("issue_id", flat=True)
    )
