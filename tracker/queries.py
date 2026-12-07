"""Cross-view query helpers shared by dashboard and retainer list views."""

from __future__ import annotations

from typing import Iterable

from django.db.models import Case, Count, F, IntegerField, OuterRef, Q
from django.db.models import Subquery, Sum, Value, When

from tracker.hours import (
    HoursConfig,
    TermSummary,
    calculate_term_hours_from_totals,
    get_hours_config,
)
from tracker.models import (
    ClientTerm,
    HoursPurchase,
    Retainer,
    TimeEntry,
    WorkOrder,
    WorkOrderItem,
)


def urgent_retainers(
    retainers: Iterable[Retainer] | None = None,
    config: HoursConfig | None = None,
) -> list[tuple[Retainer, ClientTerm, TermSummary]]:
    """Ranks retainers by how urgently they need attention.

    Expired retainers awaiting renewal sort first (longest-overdue
    first), then active retainers by remaining support minutes ascending
    (deepest overage first) - i.e. "least hours left first".

    Args:
        retainers (Iterable[Retainer] | None, optional): Retainers to
            rank. Defaults to None, in which case every active retainer
            belonging to an active client is used.
        config (HoursConfig | None, optional): Hours config. Defaults to
            None, in which case `get_hours_config()` is used.

    Returns:
        list[tuple[Retainer, ClientTerm, TermSummary]]: `(retainer,
            term, summary)` triples, ranked most urgent first. Retainers
            with no term at all are excluded.
    """

    if retainers is None:
        retainers = Retainer.objects.filter(
            is_active=True, client__is_active=True
        ).select_related("client")

    if config is None:
        config = get_hours_config()

    # Ranking needs every retainer's hours summary, so it has to be cheap
    # per retainer. Done retainer-by-retainer it cost ~3 queries each (current
    # term, its entries, its purchases) - thousands of queries for a busy
    # business - so instead everything is fetched in bulk: the current term
    # of each retainer in one query, and usage/purchase totals as one grouped
    # `SUM` per term, never loading the entries themselves.
    retainers = list(retainers)
    terms = _current_terms(retainers)
    usage = _usage_by_term({t.pk for t in terms.values()})
    purchases = _purchases_by_term({t.pk for t in terms.values()})
    ranked = []

    for retainer in retainers:
        term = terms.get(retainer.pk)

        if not term:
            continue

        used = usage.get(term.pk, {})
        summary = calculate_term_hours_from_totals(
            term,
            used.get(TimeEntry.TYPE_SUPPORT, 0),
            used.get(TimeEntry.TYPE_DEVELOPMENT, 0),
            purchases.get(term.pk, 0),
            config,
        )
        is_expired = summary.status == "expired"

        if is_expired:
            sort_key = (0, term.end_date.toordinal())
        else:
            sort_key = (1, summary.remaining_support)

        ranked.append((sort_key, retainer, term, summary))

    ranked.sort(key=lambda row: row[0])

    return [(retainer, term, summary) for _, retainer, term, summary in ranked]


def _current_terms(retainers: list[Retainer]) -> dict[int, ClientTerm]:
    """Fetches each retainer's latest term in a single query.

    Args:
        retainers (list[Retainer]): Retainers to look up.

    Returns:
        dict[int, ClientTerm]: Retainer pk -> its highest-numbered term.
            Retainers with no term are absent.
    """

    latest = Subquery(
        ClientTerm.objects.filter(retainer=OuterRef("retainer"))
        .order_by("-term_number")
        .values("term_number")[:1]
    )
    terms = ClientTerm.objects.filter(
        retainer__in=[r.pk for r in retainers], term_number=latest
    )

    return {t.retainer_id: t for t in terms}


def _usage_by_term(term_ids: set[int]) -> dict[int, dict[str, int]]:
    """Sums logged minutes per term and entry type, in the database.

    Args:
        term_ids (set[int]): Terms to total.

    Returns:
        dict[int, dict[str, int]]: Term pk -> `{type: total_minutes}`.
    """

    rows = (
        TimeEntry.objects.filter(term_id__in=term_ids)
        .values("term_id", "type")
        .annotate(minutes=Sum(F("hours") * 60 + F("minutes")))
        .order_by()
    )
    usage: dict[int, dict[str, int]] = {}

    for row in rows:
        usage.setdefault(row["term_id"], {})[row["type"]] = row["minutes"]

    return usage


def _purchases_by_term(term_ids: set[int]) -> dict[int, int]:
    """Sums purchased buffer minutes per term, in the database.

    Args:
        term_ids (set[int]): Terms to total.

    Returns:
        dict[int, int]: Term pk -> total purchased minutes.
    """

    rows = (
        HoursPurchase.objects.filter(term_id__in=term_ids)
        .values("term_id")
        .annotate(minutes=Sum(F("hours") * 60 + F("minutes")))
        .order_by()
    )

    return {row["term_id"]: row["minutes"] for row in rows}


_WORK_ORDER_STATUS_RANK = {
    WorkOrder.STATUS_IN_PROGRESS: 0,
    WorkOrder.STATUS_OPEN: 1,
    WorkOrder.STATUS_COMPLETED: 2,
}


def ranked_work_orders(
    work_orders: Iterable[WorkOrder] | None = None,
):
    """Ranks work orders for the company-wide list page.

    In Progress sorts first (most actionable), then Open, then
    Completed last - most-recently-updated first within each group.

    A work order's status is derived from its items (see
    `WorkOrder.status`), so for the default "every work order" case the
    rank is computed in the database from item counts and returned as an
    ordered queryset: paginating it is then a `LIMIT`, instead of loading
    every work order and item just to sort them.

    Args:
        work_orders (Iterable[WorkOrder] | None, optional): Work orders
            to rank. Defaults to None, in which case every work order
            across every client is used (as a queryset).

    Returns:
        QuerySet[WorkOrder] | list[WorkOrder]: Ranked most-actionable
            first. A queryset for the default case, a list when
            `work_orders` was supplied.
    """

    if work_orders is not None:
        ranked = sorted(work_orders, key=lambda wo: wo.updated_at, reverse=True)
        ranked.sort(key=lambda wo: _WORK_ORDER_STATUS_RANK.get(wo.status, 3))

        return ranked

    done = WorkOrderItem.STATUS_COMPLETED
    idle = WorkOrderItem.STATUS_NOT_STARTED
    rank = _WORK_ORDER_STATUS_RANK

    # Mirrors `WorkOrder.status` exactly: no items or none started -> OPEN,
    # all completed -> COMPLETED, anything else -> IN_PROGRESS.
    return (
        WorkOrder.objects.select_related("retainer", "retainer__client")
        .prefetch_related("items")
        .annotate(
            _total=Count("items"),
            _done=Count("items", filter=Q(items__status=done)),
            _idle=Count("items", filter=Q(items__status=idle)),
        )
        .annotate(
            _rank=Case(
                When(_total=0, then=Value(rank[WorkOrder.STATUS_OPEN])),
                When(
                    _done=F("_total"),
                    then=Value(rank[WorkOrder.STATUS_COMPLETED]),
                ),
                When(
                    _idle=F("_total"), then=Value(rank[WorkOrder.STATUS_OPEN])
                ),
                default=Value(rank[WorkOrder.STATUS_IN_PROGRESS]),
                output_field=IntegerField(),
            )
        )
        .order_by("_rank", "-updated_at", "-pk")
    )


def work_order_item_progress(work_order: WorkOrder) -> tuple[int, int]:
    """Counts a work order's completed vs. total checklist items.

    Args:
        work_order (WorkOrder): Work order to count items for - `items`
            should already be prefetched to avoid an extra query.

    Returns:
        tuple[int, int]: `(completed_count, total_count)`.
    """

    items = list(work_order.items.all())
    completed = sum(
        1 for i in items if i.status == WorkOrderItem.STATUS_COMPLETED
    )

    return completed, len(items)
