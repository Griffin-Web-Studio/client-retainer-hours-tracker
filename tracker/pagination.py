"""URL-query-param pagination shared by every list view.

State lives entirely in the URL (`?page=2&per_page=50`), so pages are
bookmarkable, shareable and work with the back button - no session or
cookie involved. A page can hold several independent paginated lists (e.g.
the retainer detail page's entries, billings and reports): give each its own
`prefix` and its params become `entries_page` / `entries_per_page`, so
paging one list never disturbs another.

Parsing is forgiving by design: a junk or out-of-range value falls back to a
sensible one instead of erroring, since these come straight from the URL.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable
from urllib.parse import urlencode

from django.core.paginator import Page, Paginator
from django.http import HttpRequest, QueryDict

# Presets offered as one-click page sizes.
PAGE_SIZES: tuple[int, ...] = (5, 10, 25, 50, 100)
DEFAULT_PAGE_SIZE = 25
# Custom sizes (any integer, e.g. 4 or 125) are accepted up to this cap, so a
# hand-edited URL can't ask for an unbounded page.
MAX_PAGE_SIZE = 500


def param_names(prefix: str = "") -> tuple[str, str]:
    """Names of a list's page-number and page-size query params.

    Args:
        prefix (str, optional): Distinguishes several lists on one page.

    Returns:
        tuple[str, str]: `("page", "per_page")`, or with a prefix e.g.
            `("entries_page", "entries_per_page")`.
    """

    if not prefix:
        return "page", "per_page"

    return f"{prefix}_page", f"{prefix}_per_page"


def parse_page_size(raw: str | None, default: int = DEFAULT_PAGE_SIZE) -> int:
    """Turns a raw `per_page` query value into a usable page size.

    Args:
        raw (str | None): The query string value, if any.
        default (int, optional): Size to use when `raw` is missing or
            invalid.

    Returns:
        int: `default` for a missing, non-numeric or < 1 value; otherwise
            the value, capped at `MAX_PAGE_SIZE`.
    """

    try:
        size = int(raw)
    except TypeError, ValueError:
        return default

    if size < 1:
        return default

    return min(size, MAX_PAGE_SIZE)


@dataclass
class PageData:
    """One paginated list: the current slice plus what the pager UI needs.

    Iterating (or `len()`) gives the current page's items, so it can stand
    in for the list in templates. Pass it to `{% pagination %}` to render the
    controls.

    Attributes:
        page (Page): Django page object for the current page.
        per_page (int): Resolved page size.
        page_param (str): Query param holding the page number.
        size_param (str): Query param holding the page size.
        anchor (str): Optional `#fragment` so paging keeps the viewport on
            this list (useful when a page has several).
    """

    page: Page
    per_page: int
    page_param: str
    size_param: str
    anchor: str = ""

    @property
    def items(self) -> list:
        """The current page's items."""

        return list(self.page.object_list)

    @property
    def total(self) -> int:
        """Total items across every page."""

        return self.page.paginator.count

    @property
    def number(self) -> int:
        """Current (1-based) page number."""

        return self.page.number

    @property
    def num_pages(self) -> int:
        """Total number of pages."""

        return self.page.paginator.num_pages

    @property
    def start_index(self) -> int:
        """1-based index of the first item on this page (0 if empty)."""

        return self.page.start_index()

    @property
    def end_index(self) -> int:
        """1-based index of the last item on this page (0 if empty)."""

        return self.page.end_index()

    @property
    def is_custom_size(self) -> bool:
        """True when the size isn't one of the presets."""

        return self.per_page not in PAGE_SIZES

    @property
    def show_controls(self) -> bool:
        """Whether the pager is worth showing.

        Hidden for lists that fit comfortably on one page, but always shown
        when there's more than one page (so a small custom size can still
        be navigated and changed).
        """

        return self.num_pages > 1 or self.total > min(PAGE_SIZES)

    def __iter__(self):
        return iter(self.page.object_list)

    def __len__(self) -> int:
        return len(self.page.object_list)


def paginate(
    request: HttpRequest,
    object_list: Iterable[Any],
    prefix: str = "",
    default_size: int = DEFAULT_PAGE_SIZE,
    anchor: str = "",
) -> PageData:
    """Slices a list or queryset according to the request's query params.

    The input should have a deterministic order (include a unique tiebreaker
    such as `pk`), otherwise rows can repeat or vanish across pages.

    Args:
        request (HttpRequest): Request whose `GET` holds the params.
        object_list (Iterable): Queryset or list to paginate.
        prefix (str, optional): Param prefix for pages with several lists.
        default_size (int, optional): Page size when none is given.
        anchor (str, optional): `#fragment` appended to pager links.

    Returns:
        PageData: The requested page. An invalid page number becomes page
            1, and one past the end becomes the last page.
    """

    page_param, size_param = param_names(prefix)
    per_page = parse_page_size(request.GET.get(size_param), default_size)
    paginator = Paginator(object_list, per_page)
    # `Paginator.get_page` sends 0 / negative numbers to the *last* page;
    # anything below 1 should mean the first. (Too-high still clamps to the
    # last page, and non-numeric to the first, both via `get_page`.)
    raw_page = request.GET.get(page_param)

    try:
        if int(raw_page) < 1:
            raw_page = 1
    except TypeError, ValueError:
        pass

    page = paginator.get_page(raw_page)

    return PageData(
        page=page,
        per_page=per_page,
        page_param=page_param,
        size_param=size_param,
        anchor=anchor,
    )


def build_url(
    request: HttpRequest,
    updates: dict[str, Any],
    drop: Iterable[str] = (),
    anchor: str = "",
) -> str:
    """Builds a link to the current page with some query params changed.

    Every other param is preserved, which is what keeps independent lists
    (and any future filters) from resetting each other.

    Args:
        request (HttpRequest): The current request.
        updates (dict): Params to set.
        drop (Iterable[str], optional): Params to remove.
        anchor (str, optional): `#fragment` to append.

    Returns:
        str: A URL path with the merged query string.
    """

    params: QueryDict = request.GET.copy()

    for key in drop:
        params.pop(key, None)

    for key, value in updates.items():
        params[key] = str(value)

    query = urlencode([(k, v) for k, values in params.lists() for v in values])
    url = request.path + (f"?{query}" if query else "")

    return f"{url}#{anchor}" if anchor else url
