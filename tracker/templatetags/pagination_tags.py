"""Template tag rendering the pager for a `tracker.pagination.PageData`."""

from django import template

from tracker.pagination import PAGE_SIZES, MAX_PAGE_SIZE, PageData, build_url

register = template.Library()


@register.inclusion_tag("_pagination.html", takes_context=True)
def pagination(context, pg: PageData, card: bool = False) -> dict:
    """Renders page links, a page-size picker and a custom-size field.

    All links are plain GET links/forms that carry every other query param
    along, so several pagers can live on one page independently.

    Args:
        context: Template context (needs `request`).
        pg (PageData): The paginated list to render controls for.
        card (bool, optional): Wrap the pager in its own bordered card, for
            lists that aren't already inside one (e.g. card grids).

    Returns:
        dict: Context for `_pagination.html`.
    """

    request = context["request"]

    def page_url(number: int) -> str:
        # Page 1 is the default, so keep its URL clean.
        if number == 1:
            return build_url(
                request, {}, drop=[pg.page_param], anchor=pg.anchor
            )

        return build_url(request, {pg.page_param: number}, anchor=pg.anchor)

    pages = [
        {
            "number": n,
            "url": page_url(n) if n != "…" else "",
            "gap": n == "…",
            "current": n == pg.number,
        }
        for n in pg.page.paginator.get_elided_page_range(
            pg.number, on_each_side=2, on_ends=1
        )
    ]
    sizes = [
        {
            "size": size,
            "active": size == pg.per_page,
            "url": build_url(
                request,
                {pg.size_param: size},
                drop=[pg.page_param],
                anchor=pg.anchor,
            ),
        }
        for size in PAGE_SIZES
    ]
    # The custom-size form is a plain GET form, so every other param has to
    # ride along as a hidden input (minus this list's own page/size).
    hidden = [
        (key, value)
        for key, values in request.GET.lists()
        if key not in (pg.page_param, pg.size_param)
        for value in values
    ]

    return {
        "pg": pg,
        "card": card,
        "pages": pages,
        "sizes": sizes,
        "hidden": hidden,
        "action": request.path + (f"#{pg.anchor}" if pg.anchor else ""),
        "prev_url": page_url(pg.number - 1) if pg.page.has_previous() else "",
        "next_url": page_url(pg.number + 1) if pg.page.has_next() else "",
        "max_size": MAX_PAGE_SIZE,
    }
