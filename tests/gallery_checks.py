"""Read the page ID from a bootstrap document."""
import re


def page_id(document):
    return re.search(r'"pageId":"(Z[0-9A-Za-z]{21})"', document).group(1)
