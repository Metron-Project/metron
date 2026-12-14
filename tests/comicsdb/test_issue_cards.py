"""The queries the issue lists take to show their cards."""

import pytest
from django.urls import reverse

from comicsdb.models import Publisher
from tests.comicsdb.helpers import count_queries, make_issue, make_series


@pytest.mark.parametrize("relation", ["characters", "arcs"])
def test_issue_lists_take_no_query_per_issue(
    client, create_user, superman, fc_arc, single_issue_type, relation
):
    """Issues from several publishers don't each load their series' publisher."""
    user = create_user()
    parent = {"characters": superman, "arcs": fc_arc}[relation]
    url_name = {"characters": "character:issue", "arcs": "arc:issue"}[relation]
    url = reverse(url_name, args=[parent.slug])

    def add_issue(index):
        publisher = Publisher.objects.create(
            name=f"Publisher {index}", slug=f"publisher-{index}", edited_by=user, created_by=user
        )
        series = make_series(f"Series {index}", publisher, single_issue_type, user)
        getattr(make_issue(series, 1, user), relation).add(parent)

    add_issue(0)
    one = count_queries(client, url)
    for index in range(1, 4):
        add_issue(index)
    assert count_queries(client, url) == one
