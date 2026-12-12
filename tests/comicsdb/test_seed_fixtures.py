from io import StringIO

import pytest
from django.core.management import CommandError, call_command

from comicsdb.models.credits import Role
from comicsdb.models.series import SeriesType
from comicsdb.models.universe import Universe

ROLE_FIXTURE = """\
- model: comicsdb.role
  pk: 1
  fields:
    name: Writer
    order: 10
    notes: ''
    modified: 2026-01-01 00:00:00+00:00
"""

SERIES_TYPE_FIXTURE = """\
- model: comicsdb.seriestype
  pk: 500
  fields:
    name: Should Not Load
    notes: ''
    modified: 2026-01-01 00:00:00+00:00
"""

# Refers to a publisher that doesn't exist, like universes.yaml on a fresh database.
BROKEN_UNIVERSE_FIXTURE = """\
- model: comicsdb.universe
  pk: 1
  fields:
    name: Earth-X
    slug: earth-x
    publisher: 999999
    modified: 2026-01-01 00:00:00+00:00
"""


def run(directory) -> tuple[str, str]:
    out, err = StringIO(), StringIO()
    call_command("seed_fixtures", str(directory), stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


@pytest.mark.django_db
def test_loads_fixture_into_empty_table(tmp_path):
    (tmp_path / "role.yaml").write_text(ROLE_FIXTURE)

    out, err = run(tmp_path)

    assert "Loaded role.yaml." in out
    assert not err
    assert list(Role.objects.values_list("name", flat=True)) == ["Writer"]


@pytest.mark.django_db
def test_skips_fixture_whose_table_has_data(tmp_path):
    # The test database already has the series types from comicsdb/fixtures.
    assert SeriesType.objects.exists()
    (tmp_path / "series_type.yaml").write_text(SERIES_TYPE_FIXTURE)

    out, _ = run(tmp_path)

    assert "Skipping series_type.yaml: comicsdb_seriestype has data." in out
    assert not SeriesType.objects.filter(pk=500).exists()


@pytest.mark.django_db
def test_reports_broken_fixture_and_loads_the_rest(tmp_path):
    (tmp_path / "a_universes.yaml").write_text(BROKEN_UNIVERSE_FIXTURE)
    (tmp_path / "b_role.yaml").write_text(ROLE_FIXTURE)

    out, err = run(tmp_path)

    assert "Could not load a_universes.yaml" in err
    assert not Universe.objects.exists()
    assert "Loaded b_role.yaml." in out
    assert Role.objects.filter(name="Writer").exists()


@pytest.mark.django_db
def test_ignores_files_that_are_not_fixtures(tmp_path):
    (tmp_path / "README.md").write_text("# not a fixture")

    out, _ = run(tmp_path)

    assert out.startswith("No fixtures in")


@pytest.mark.django_db
def test_missing_directory_is_an_error(tmp_path):
    with pytest.raises(CommandError, match="Fixture directory not found"):
        run(tmp_path / "missing")
