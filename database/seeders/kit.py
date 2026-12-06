"""Helpers for building seed data in *controlled, valid* states.

Term health, work order status, etc. are derived (see `tracker.hours` and
`WorkOrder.status`) rather than stored, so a seeder can't simply set a
field to reach a state - it has to log the right amount of time, create the
right purchases, and so on. `SeedKit` wraps that so both the scenario matrix
and the random/bulk fill build data the same way, mirroring what the real
views do (e.g. `NewTermView` for renewals, `CompleteWorkOrderItemView` for
finished checklist items).
"""

from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta
from typing import Callable

from django.utils import timezone
from faker import Faker

from tracker.hours import (
    _months_between,
    add_months,
    allocate_purchased_hours_usage,
    calculate_term_hours,
    compute_converted_dev_minutes,
    compute_migrated_support_minutes,
    get_hours_config,
    minutes_to_hm,
)
from tracker.models import (
    Client,
    ClientTerm,
    HoursPurchase,
    OverageBilling,
    OverageReport,
    Retainer,
    TimeEntry,
    TimerSegment,
    WorkOrder,
    WorkOrderItem,
)
from tracker.timers import support_dev_split

_faker = Faker()

SUPPORT = TimeEntry.TYPE_SUPPORT
DEVELOPMENT = TimeEntry.TYPE_DEVELOPMENT

# Minimal valid single-page PDF, used when the real PDF renderer (WeasyPrint
# + its system libraries) isn't available on the machine running the seeder.
_FALLBACK_PDF = (
    b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
    b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
    b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]>>endobj\n"
    b"trailer<</Root 1 0 R>>\n%%EOF\n"
)


def split_minutes(total: int, count: int, min_chunk: int) -> list[int]:
    """Splits `total` minutes into up to `count` random chunks.

    Args:
        total (int): Minutes to distribute.
        count (int): Desired number of chunks (reduced if `total` is too
            small to give every chunk `min_chunk`).
        min_chunk (int): Smallest allowed chunk (the app's minimum log
            entry length).

    Returns:
        list[int]: Chunks summing to `total` (or to `min_chunk` if
            `0 < total < min_chunk`). Empty if `total <= 0`.
    """

    if total <= 0:
        return []

    if total < min_chunk:
        return [min_chunk]

    count = max(1, min(count, total // min_chunk))
    chunks = [min_chunk] * count
    spare = total - min_chunk * count
    weights = [random.random() for _ in range(count)]
    weight_sum = sum(weights)
    shares = [int(spare * w / weight_sum) for w in weights]
    shares[-1] += spare - sum(shares)

    return [c + s for c, s in zip(chunks, shares)]


# ─────────────────────────────────────────────────────────────────| SeedKit |──
class SeedKit:
    """Builds terms, time entries, purchases, billings, reports and work
    orders in specific states. Time entries are buffered and written with
    one `bulk_create` per `flush()`.

    Attributes:
        employees (list[Employee]): Pool entry authors are drawn from.
        today (date): "Today" for date maths.
    """

    def __init__(self, employees: list) -> None:
        self.employees = employees
        self.today = date.today()
        self.cfg = get_hours_config()
        self._entries: list[TimeEntry] = []

    # ── Dates ─────────────────────────────────────────────────────────────────

    def term_start(self, months_ago: int) -> date:
        """First day of the month `months_ago` months back."""

        return add_months(self.today.replace(day=1), -months_ago)

    def term_end(self, start: date) -> date:
        """Last day of a term starting on `start`."""

        return add_months(start, self.cfg.term_months) - timedelta(days=1)

    # ── Terms ─────────────────────────────────────────────────────────────────

    def make_term(
        self,
        retainer: Retainer,
        number: int,
        start: date,
        monthly_minutes: int,
        carry: str = ClientTerm.CARRY_NONE,
        dev_minutes: int = 0,
        migrated_minutes: int = 0,
    ) -> ClientTerm:
        """Creates a term. All amounts are total minutes."""

        mh, mm = minutes_to_hm(monthly_minutes)
        dh, dm = minutes_to_hm(dev_minutes)
        sh, sm = minutes_to_hm(migrated_minutes)

        return ClientTerm.objects.create(
            retainer=retainer,
            term_number=number,
            start_date=start,
            end_date=self.term_end(start),
            monthly_hours=mh,
            monthly_minutes=mm,
            carry_over_type=carry,
            dev_hours_from_conversion=dh,
            dev_minutes_from_conversion=dm,
            migrated_support_hours=sh,
            migrated_support_minutes=sm,
        )

    def renew(
        self,
        prev: ClientTerm,
        carry: str,
        monthly_minutes: int | None = None,
        purchase_resolution: str = HoursPurchase.REFUNDED,
    ) -> ClientTerm:
        """Renews an expired term exactly like `NewTermView` does.

        Args:
            prev (ClientTerm): The expired term (its entries must be
                flushed already).
            carry (str): `ClientTerm.CARRY_*` choice for the new term.
            monthly_minutes (int | None, optional): New monthly
                allocation. Defaults to the previous term's.
            purchase_resolution (str, optional): What to do with each
                unresolved purchase leftover - `REFUNDED` or
                `CARRIED_FORWARD`.

        Returns:
            ClientTerm: The new term.
        """

        self.flush()
        entries = list(prev.time_entries.all())
        purchases = list(prev.hours_purchases.all())
        summary = calculate_term_hours(prev, entries, purchases, self.cfg)
        remaining = summary.remaining_support_for_carryover
        dev = migrated = 0

        if carry == ClientTerm.CARRY_CONVERT_DEV:
            dev = compute_converted_dev_minutes(remaining, self.cfg)
        elif carry == ClientTerm.CARRY_MIGRATE:
            migrated = compute_migrated_support_minutes(remaining, self.cfg)

        if monthly_minutes is None:
            monthly_minutes = prev.monthly_hours * 60 + prev.monthly_minutes

        new = self.make_term(
            prev.retainer,
            prev.term_number + 1,
            prev.end_date + timedelta(days=1),
            monthly_minutes,
            carry=carry,
            dev_minutes=dev,
            migrated_minutes=migrated,
        )

        for purchase, left in allocate_purchased_hours_usage(
            purchases, summary.purchased_support_used
        ):
            if left <= 0:
                continue

            purchase.resolution = purchase_resolution
            purchase.save(update_fields=["resolution"])

            if purchase_resolution == HoursPurchase.CARRIED_FORWARD:
                h, m = minutes_to_hm(left)
                HoursPurchase.objects.create(
                    term=new,
                    hours=h,
                    minutes=m,
                    invoice_ref=purchase.invoice_ref,
                    notes=f"Carried forward from term {prev.term_number}",
                )

        return new

    def summary(self, term: ClientTerm):
        """Computes a term's current hours summary from the database."""

        self.flush()

        return calculate_term_hours(
            term,
            list(term.time_entries.all()),
            list(term.hours_purchases.all()),
            self.cfg,
        )

    def base_allocation(self, term: ClientTerm) -> int:
        """Ordinary support minutes allocated so far (monthly allocation +
        migrated carryover, *excluding* purchases)."""

        if self.today <= term.end_date:
            months = min(
                _months_between(term.start_date, self.today) + 1,
                self.cfg.term_months,
            )
        else:
            months = self.cfg.term_months

        return (
            months * (term.monthly_hours * 60 + term.monthly_minutes)
            + term.migrated_support_hours * 60
            + term.migrated_support_minutes
        )

    # ── Time entries ──────────────────────────────────────────────────────────

    def log(
        self,
        term: ClientTerm,
        minutes: int,
        entry_type: str = SUPPORT,
        count: int | None = None,
        employees: list | None = None,
        on: date | None = None,
        description: Callable[[], str] | str | None = None,
    ) -> None:
        """Buffers `minutes` of time entries against a term, split across
        random dates inside it (never in the future).

        Args:
            term (ClientTerm): Term the entries belong to.
            minutes (int): Total minutes to log.
            entry_type (str, optional): SUPPORT or DEVELOPMENT.
            count (int | None, optional): Number of entries. Defaults to
                roughly one per 3 hours, at least 1.
            employees (list | None, optional): Authors to draw from.
                Defaults to the kit's pool.
            on (date | None, optional): Pin every entry to this date.
            description (Callable | str | None, optional): Fixed
                description or a factory of them.
        """

        minutes = int(minutes)
        count = count or max(1, math.ceil(minutes / 180))
        authors = employees or self.employees
        lo = term.start_date
        hi = min(term.end_date, self.today)

        if on is None and lo > hi:
            return

        for chunk in split_minutes(
            minutes, count, self.cfg.min_log_entry_minutes
        ):
            if on is not None:
                when = on
            else:
                when = lo + timedelta(days=random.randint(0, (hi - lo).days))

            if callable(description):
                text = description()
            else:
                text = description or _faker.sentence()

            hours, mins = divmod(chunk, 60)
            self._entries.append(
                TimeEntry(
                    client=term.retainer.client,
                    retainer=term.retainer,
                    term=term,
                    employee=random.choice(authors),
                    date=when,
                    hours=hours,
                    minutes=mins,
                    description=text,
                    type=entry_type,
                )
            )

    def flush(self) -> int:
        """Writes buffered time entries. Returns how many were written."""

        written = len(self._entries)

        if written:
            TimeEntry.objects.bulk_create(self._entries, batch_size=2000)
            self._entries = []

        return written

    # ── Purchases / billing / reports ─────────────────────────────────────────

    def purchase(
        self,
        term: ClientTerm,
        minutes: int,
        resolution: str = "",
        historical: bool = False,
        notes: str = "",
        days_ago: int = 0,
    ) -> HoursPurchase:
        """Creates a prepaid-buffer purchase of `minutes` for a term."""

        h, m = minutes_to_hm(minutes)
        purchase = HoursPurchase.objects.create(
            term=term,
            hours=h,
            minutes=m,
            invoice_ref=f"INV-{random.randint(1000, 9999)}",
            notes=notes,
            resolution=resolution,
            from_historical_billing=historical,
        )

        if days_ago:
            HoursPurchase.objects.filter(pk=purchase.pk).update(
                purchased_at=timezone.now() - timedelta(days=days_ago)
            )

        return purchase

    def bill(
        self,
        term: ClientTerm,
        entry_type: str,
        minutes: int,
        notes: str = "",
        days_ago: int = 0,
    ) -> OverageBilling | None:
        """Records `minutes` of overage as invoiced (skipped if < 1)."""

        if minutes < 1:
            return None

        h, m = minutes_to_hm(minutes)
        billing = OverageBilling.objects.create(
            client=term.retainer.client,
            term=term,
            type=entry_type,
            hours_charged=h,
            minutes_charged=m,
            invoice_ref=f"INV-{random.randint(1000, 9999)}",
            notes=notes,
        )

        if days_ago:
            OverageBilling.objects.filter(pk=billing.pk).update(
                billed_at=timezone.now() - timedelta(days=days_ago)
            )

        return billing

    def report(
        self,
        term: ClientTerm,
        generated_by=None,
        days_ago: int = 0,
        pdf: bytes | None = None,
    ) -> OverageReport | None:
        """Persists an OverageReport for a term, rendering a real PDF when
        the renderer is available and a minimal placeholder otherwise.

        Args:
            term (ClientTerm): Term the report is for.
            generated_by (Employee | None, optional): Author; None is a
                valid state (author since deleted).
            days_ago (int, optional): Back-date `generated_at`.
            pdf (bytes | None, optional): Reuse already-rendered bytes
                instead of rendering again (rendering is slow).

        Returns:
            OverageReport | None: None when no default report template
                exists (nothing to attach the report to).
        """

        from tracker.models import ReportTemplate

        template = ReportTemplate.objects.filter(is_default=True).first()

        if template is None:
            return None

        if pdf is None:
            try:
                from tracker.pdf import get_pdf_renderer
                from tracker.reports import (
                    build_term_report_context,
                    render_report_template,
                )

                html = render_report_template(
                    template, build_term_report_context(term)
                )
                pdf = get_pdf_renderer().render(html)
            except Exception:
                pdf = _FALLBACK_PDF

        report = OverageReport.objects.create(
            term=term, template=template, pdf=pdf, generated_by=generated_by
        )

        if days_ago:
            OverageReport.objects.filter(pk=report.pk).update(
                generated_at=timezone.now() - timedelta(days=days_ago)
            )

        return report

    # ── Work orders ───────────────────────────────────────────────────────────

    def make_work_order(
        self,
        retainer: Retainer,
        title: str,
        created_by,
        description: str = "",
        days_ago: int = 0,
    ) -> WorkOrder:
        """Creates an (itemless) work order, optionally back-dated."""

        wo = WorkOrder.objects.create(
            retainer=retainer,
            title=title,
            description=description,
            created_by=created_by,
        )

        if days_ago:
            stamp = timezone.now() - timedelta(days=days_ago)
            WorkOrder.objects.filter(pk=wo.pk).update(
                created_at=stamp, updated_at=stamp
            )

        return wo

    def make_item(
        self,
        wo: WorkOrder,
        description: str,
        status: str = WorkOrderItem.STATUS_NOT_STARTED,
        billing_type: str = "",
        owner=None,
        segment_minutes: list[int] | None = None,
        running_for: int | None = None,
        order: int = 0,
        completed_days_ago: int = 0,
    ) -> WorkOrderItem:
        """Creates a checklist item in a *consistent* state: the owner,
        billing type and timer segments always agree with `status`, the
        same way the timer views would leave them.

        Args:
            wo (WorkOrder): Parent work order.
            description (str): Item text.
            status (str, optional): `WorkOrderItem.STATUS_*`.
            billing_type (str, optional): Required for any non-
                NOT_STARTED status.
            owner (Employee | None, optional): Required for any non-
                NOT_STARTED status.
            segment_minutes (list[int] | None, optional): Closed
                segments' lengths, oldest first.
            running_for (int | None, optional): Minutes the open segment
                has been running (RUNNING status only).
            order (int, optional): Checklist position.
            completed_days_ago (int, optional): For COMPLETED items, how
                long ago the work happened (dates the TimeEntry rows).

        Returns:
            WorkOrderItem: The created item. COMPLETED items also get
                their `TimeEntry` row(s), like `CompleteWorkOrderItemView`.
        """

        started = status != WorkOrderItem.STATUS_NOT_STARTED
        item = WorkOrderItem.objects.create(
            work_order=wo,
            description=description,
            order=order,
            billing_type=billing_type if started else "",
            status=status,
            owner=owner if started else None,
        )

        if not started:
            return item

        now = timezone.now()
        segments = list(segment_minutes or [])
        cursor = now - timedelta(
            days=completed_days_ago,
            minutes=sum(segments) + 5 * len(segments) + (running_for or 0),
        )
        rows = []

        for length in segments:
            rows.append(
                TimerSegment(
                    item=item,
                    employee=owner,
                    started_at=cursor,
                    ended_at=cursor + timedelta(minutes=length),
                )
            )
            cursor += timedelta(minutes=length + 5)

        if status == WorkOrderItem.STATUS_RUNNING:
            rows.append(
                TimerSegment(
                    item=item,
                    employee=owner,
                    started_at=now - timedelta(minutes=running_for or 1),
                    ended_at=None,
                )
            )

        TimerSegment.objects.bulk_create(rows)

        if status == WorkOrderItem.STATUS_COMPLETED:
            self._finalise_item(
                item, sum(segments), now - timedelta(days=completed_days_ago)
            )

        return item

    def _finalise_item(
        self, item: WorkOrderItem, elapsed: int, finished_at: datetime
    ) -> None:
        """Creates the TimeEntry row(s) a completed item would have."""

        retainer = item.work_order.retainer
        when = timezone.localtime(finished_at).date()
        term = retainer.term_for_date(when)
        cap = self.cfg.max_support_minutes_per_task

        if item.billing_type == WorkOrderItem.TYPE_DEVELOPMENT:
            parts = [(DEVELOPMENT, elapsed)]
        elif item.billing_type == WorkOrderItem.TYPE_SUPPORT_DEV_OVERAGE:
            support, dev = support_dev_split(elapsed, cap)
            parts = [(SUPPORT, support), (DEVELOPMENT, dev)]
        else:
            parts = [(SUPPORT, elapsed)]

        for entry_type, minutes in parts:
            if minutes < 1:
                continue

            hours, mins = divmod(
                max(minutes, self.cfg.min_log_entry_minutes), 60
            )
            TimeEntry.objects.create(
                client=retainer.client,
                retainer=retainer,
                term=term,
                employee=item.owner,
                date=when,
                hours=hours,
                minutes=mins,
                description=item.description,
                type=entry_type,
                timer_item=item,
            )

    # ── Entity shortcuts ──────────────────────────────────────────────────────

    @staticmethod
    def new_client(name: str, **fields) -> Client:
        return Client.objects.create(name=name, **fields)

    @staticmethod
    def new_retainer(client: Client, name: str, **fields) -> Retainer:
        return Retainer.objects.create(client=client, name=name, **fields)
