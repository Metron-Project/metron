# If no root URL is found, we raise this...


class NoRootURL(Exception):  # noqa: N818 (used throughout the wiki and its plugins)
    pass


# If there is more than one...


class MultipleRootURLs(Exception):  # noqa: N818 (used throughout the wiki and its plugins)
    pass
