"""Links to the Comic Vine and GCD pages an object's external ids name."""

#: ``{model label: {field name: URL with a {} for the id}}``.
EXTERNAL_URLS = {
    "comicsdb.arc": {
        "cv_id": "https://comicvine.gamespot.com/story-arc/4045-{}/",
        "gcd_id": "https://www.comics.org/story_arc/{}/",
    },
    "comicsdb.character": {
        "cv_id": "https://comicvine.gamespot.com/character/4005-{}/",
        "gcd_id": "https://www.comics.org/character/{}/",
    },
    "comicsdb.creator": {
        "cv_id": "https://comicvine.gamespot.com/person/4040-{}/",
        "gcd_id": "https://www.comics.org/creator/{}/",
    },
    "comicsdb.imprint": {
        "cv_id": "https://comicvine.gamespot.com/publisher/4010-{}/",
        "gcd_id": "https://www.comics.org/brand_group/{}/",
    },
    "comicsdb.issue": {
        "cv_id": "https://comicvine.gamespot.com/issue/4000-{}/",
        "gcd_id": "https://www.comics.org/issue/{}/",
    },
    "comicsdb.publisher": {
        "cv_id": "https://comicvine.gamespot.com/publisher/4010-{}/",
        "gcd_id": "https://www.comics.org/publisher/{}/",
    },
    "comicsdb.series": {
        "cv_id": "https://comicvine.gamespot.com/volume/4050-{}/",
        "gcd_id": "https://www.comics.org/series/{}/",
    },
    "comicsdb.team": {
        "cv_id": "https://comicvine.gamespot.com/team/4060-{}/",
        "gcd_id": "https://www.comics.org/group/{}/",
    },
    # Comic Vine has no universe pages.
    "comicsdb.universe": {
        "gcd_id": "https://www.comics.org/universe/{}/",
    },
}


def external_url(model, field_name, value):
    """The URL of the page external id ``value`` of ``model``'s ``field_name`` names, or
    "" if the field isn't an external id or ``value`` isn't one.
    """
    template = EXTERNAL_URLS.get(model._meta.label_lower, {}).get(field_name)
    if template is None:
        return ""
    try:
        external_id = int(str(value).strip())
    except TypeError, ValueError:
        return ""
    return template.format(external_id) if external_id > 0 else ""
