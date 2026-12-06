"""Deterministic "every state" scenario matrix for UI testing.

Each scenario creates one clearly-named client (prefixed `[UI]`) whose data
is built to land in one specific, named state, so every layout branch in the
templates can be eyeballed. Unlike the random fill, the *states* here are
guaranteed (amounts are computed relative to the term's allocation); only
incidental details (dates, descriptions, authors) are random.

Add a scenario by decorating a method with `@scenario(group, title, desc)`
(or a row in `TERM_CASES` for the common "one term in state X" shape). It
shows up automatically in `manage.py seed --list-scenarios`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from faker import Faker

from database.factories.client_factory import ClientFactory
from database.seeders.kit import DEVELOPMENT, SUPPORT, SeedKit
from tracker.hours import add_months
from tracker.models import (
    Client,
    ClientTerm,
    CompanyProfile,
    HoursPurchase,
    Retainer,
    TimeEntry,
    WorkOrderItem,
)

_faker = Faker()

PREFIX = "[UI] "
NONE, CONVERT, MIGRATE = (
    ClientTerm.CARRY_NONE,
    ClientTerm.CARRY_CONVERT_DEV,
    ClientTerm.CARRY_MIGRATE,
)
H = 60  # minutes per hour


@dataclass
class ScenarioInfo:
    """A registered scenario: what it shows and how to build it."""

    group: str
    title: str
    description: str
    build: Callable


SCENARIOS: list[ScenarioInfo] = []


def scenario(group: str, title: str, description: str = ""):
    """Registers a `ScenarioSeeder` method as a scenario."""

    def decorator(fn):
        SCENARIOS.append(ScenarioInfo(group, title, description, fn))
        return fn

    return decorator


# Rows for the common "a single term in state X" shape. Keys map onto
# `ScenarioSeeder.term_case` arguments. `support`/`dev` are callables
# `(base_allocation, purchased) -> minutes` / `(dev_available) -> minutes`;
# bills are `(type, fn(computed_overage) -> minutes)`.
TERM_CASES: list[tuple[str, str, str, dict]] = [
    # ── Active terms ──
    (
        "Active term",
        "Brand new term, zero entries",
        "Month 1, nothing logged: 0% used, empty entries table.",
        dict(months_ago=0),
    ),
    (
        "Active term",
        "Healthy 40%",
        "Plain healthy state.",
        dict(support=lambda b, p: b * 0.40),
    ),
    (
        "Active term",
        "Healthy 74% (just under low threshold)",
        "Edge: highest usage that is still 'healthy'.",
        dict(support=lambda b, p: b * 0.74),
    ),
    (
        "Active term",
        "Low 76% (just over threshold)",
        "Edge: lowest usage that flips to 'low'.",
        dict(support=lambda b, p: b * 0.76),
    ),
    (
        "Active term",
        "Low 92%",
        "Deep in the 'low' warning band.",
        dict(support=lambda b, p: b * 0.92),
    ),
    (
        "Active term",
        "Exactly 100% used",
        "Zero remaining but no overage.",
        dict(support=lambda b, p: b),
    ),
    (
        "Active term",
        "Support overage, unbilled",
        "Overage badge + Record Billing form pre-filled.",
        dict(support=lambda b, p: b + p + 135),
    ),
    (
        "Active term",
        "Support overage, partly billed",
        "Some overage invoiced, some still owed.",
        dict(
            support=lambda b, p: b + p + 300, bills=[(SUPPORT, lambda o: 120)]
        ),
    ),
    (
        "Active term",
        "Support overage, fully billed",
        "Raw overage exists but nothing is owed: must NOT read as overage.",
        dict(support=lambda b, p: b + p + 240, bills=[(SUPPORT, lambda o: o)]),
    ),
    (
        "Active term",
        "Billed more than the overage (credit)",
        "Leftover billing credit folds into the 'buffer remaining' figure.",
        dict(
            support=lambda b, p: b + p + 60,
            bills=[(SUPPORT, lambda o: o + 120)],
        ),
    ),
    (
        "Active term",
        "Dev allowance (from conversion), partly used",
        "Term 2 that converted support to dev hours last term.",
        dict(
            carry=CONVERT,
            dev_avail=8 * H,
            support=lambda b, p: b * 0.5,
            dev=lambda d: 3 * H,
        ),
    ),
    (
        "Active term",
        "Dev allowance exactly used up",
        "Zero dev remaining.",
        dict(
            carry=CONVERT,
            dev_avail=6 * H,
            support=lambda b, p: b * 0.5,
            dev=lambda d: d,
        ),
    ),
    (
        "Active term",
        "Dev overage, no allowance, unbilled",
        "Dev time logged against a term with no dev hours at all.",
        dict(support=lambda b, p: b * 0.3, dev=lambda d: 150),
    ),
    (
        "Active term",
        "Dev overage, partly billed",
        "Dev allowance exceeded; part of the excess invoiced.",
        dict(
            carry=CONVERT,
            dev_avail=2 * H,
            support=lambda b, p: b * 0.3,
            dev=lambda d: 5 * H,
            bills=[(DEVELOPMENT, lambda o: 90)],
        ),
    ),
    (
        "Active term",
        "Support AND dev overage together",
        "Both unbilled; support overage also eats a purchased buffer.",
        dict(
            support=lambda b, p: b + p + 200,
            dev=lambda d: 4 * H,
            purchases=[dict(minutes=2 * H)],
        ),
    ),
    (
        "Active term",
        "Migrated support hours (carryover)",
        "Term 2 carrying up to the max migrate cap forward.",
        dict(carry=MIGRATE, migrated=6 * H, support=lambda b, p: b * 0.5),
    ),
    (
        "Active term",
        "Purchased buffer, untouched",
        "5h prepaid buffer sitting unused as a safety net.",
        dict(support=lambda b, p: b * 0.5, purchases=[dict(minutes=5 * H)]),
    ),
    (
        "Active term",
        "Purchased buffer, partly drawn",
        "Ordinary allocation exhausted, buffer being consumed.",
        dict(support=lambda b, p: b + 120, purchases=[dict(minutes=5 * H)]),
    ),
    (
        "Active term",
        "Buffer exhausted + overage beyond it",
        "Two purchases fully consumed, overage on top, partly billed.",
        dict(
            support=lambda b, p: b + p + 90,
            purchases=[
                dict(minutes=5 * H, days_ago=40),
                dict(minutes=2 * H, days_ago=10),
            ],
            bills=[(SUPPORT, lambda o: 30)],
        ),
    ),
    (
        "Active term",
        "Purchase from historical billing",
        "`from_historical_billing` purchase netted against an old billing.",
        dict(
            support=lambda b, p: b + 180,
            purchases=[dict(minutes=2 * H, historical=True)],
            bills=[(SUPPORT, lambda o: 180)],
        ),
    ),
    (
        "Active term",
        "Ends today (last day)",
        "Still active, but expires tomorrow. Usage low.",
        dict(start="ends_today", support=lambda b, p: b * 0.6),
    ),
    (
        "Active term",
        "Final month of the term",
        "months_elapsed == term length.",
        dict(months_ago=11, support=lambda b, p: b * 0.85),
    ),
    (
        "Active term",
        "Tiny allocation (30 min/month)",
        "Smallest allowed monthly allocation; minute-level formatting.",
        dict(months_ago=2, monthly=30, support=lambda b, p: b * 0.8),
    ),
    (
        "Active term",
        "Huge allocation (160h/month), 130% used",
        "Big numbers in every stat card.",
        dict(monthly=160 * H, support=lambda b, p: b * 1.3),
    ),
    (
        "Active term",
        "Six purchases (long purchase list)",
        "Layout of a long purchase history.",
        dict(
            support=lambda b, p: b * 0.6,
            purchases=[
                dict(minutes=(i + 1) * 30, days_ago=i * 20) for i in range(6)
            ],
        ),
    ),
    (
        "Active term",
        "Eight billings (long billing history)",
        "Layout of a long billing history.",
        dict(
            support=lambda b, p: b + p + 1200,
            bills=[
                (SUPPORT if i % 2 else DEVELOPMENT, lambda o: 45)
                for i in range(8)
            ],
            dev=lambda d: 600,
        ),
    ),
    # ── Expired terms (awaiting renewal) ──
    (
        "Expired term",
        "Needs renewal, lots unused (>6h)",
        "Convert shows a big number, migrate is capped at the max.",
        dict(months_ago=14, support=lambda b, p: b * 0.30),
    ),
    (
        "Expired term",
        "Needs renewal, small remainder (<6h)",
        "Migrate and convert both well under the cap.",
        dict(months_ago=14, support=lambda b, p: b - 150),
    ),
    (
        "Expired term",
        "Needs renewal, nothing unused",
        "Exactly used up: carryover choices are all zero.",
        dict(months_ago=14, support=lambda b, p: b),
    ),
    (
        "Expired term",
        "Expired with support + dev overage, unbilled",
        "Overage owed on a term that already ended.",
        dict(months_ago=13, support=lambda b, p: b + 400, dev=lambda d: 3 * H),
    ),
    (
        "Expired term",
        "Expired with overage fully billed",
        "Ended term whose overage has been invoiced.",
        dict(
            months_ago=13,
            support=lambda b, p: b + 400,
            bills=[(SUPPORT, lambda o: o)],
        ),
    ),
    (
        "Expired term",
        "Unresolved purchases (renewal choices)",
        "Renewal form shows a refund / carry-forward row per purchase.",
        dict(
            months_ago=15,
            support=lambda b, p: b + 400,
            purchases=[dict(minutes=10 * H), dict(minutes=5 * H)],
        ),
    ),
    (
        "Expired term",
        "Purchases fully consumed",
        "Buffer used up: no refund/carry rows on the renewal form.",
        dict(
            months_ago=15,
            support=lambda b, p: b + 250,
            purchases=[dict(minutes=200)],
        ),
    ),
    (
        "Expired term",
        "Expired long ago, no entries",
        "Ended 3+ years ago with nothing logged.",
        dict(months_ago=40),
    ),
    (
        "Expired term",
        "Expired yesterday",
        "Edge: the very first day a term counts as expired.",
        dict(start="ended_yesterday", support=lambda b, p: b * 0.7),
    ),
    (
        "Expired term",
        "Expired with unused dev allowance",
        "Dev hours from the previous conversion never touched.",
        dict(
            months_ago=14,
            carry=CONVERT,
            dev_avail=6 * H,
            support=lambda b, p: b * 0.5,
        ),
    ),
]


# ───────────────────────────────────────────────────────| ScenarioSeeder |──
class ScenarioSeeder:
    """Builds the full scenario matrix (idempotent: skips if present)."""

    def __init__(self, kit: SeedKit, staff: dict, stdout=None) -> None:
        """Args:
        kit (SeedKit): Shared builder.
        staff (dict): Named employees: `admin` (the core admin
            account), `other`, `dana`, `tom`, `inactive`.
        stdout: Optional output wrapper.
        """

        self.kit = kit
        self.staff = staff
        self.stdout = stdout
        self.created = 0

    def run(self) -> None:
        if Client.objects.filter(name__startswith=PREFIX).exists():
            self._log(
                f"  Scenario clients ('{PREFIX}…') already exist, skipping."
                " Delete them to regenerate."
            )
            return

        self._seed_company_profile()

        for info in SCENARIOS:
            info.build(self)

        for group, title, _desc, kwargs in TERM_CASES:
            self.term_case(title, **kwargs)

        self.kit.flush()
        self._log(
            f"  ✔️ Scenario matrix: {self.created} clients "
            f"({len(SCENARIOS) + len(TERM_CASES)} scenarios)"
        )

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _log(self, message: str) -> None:
        if self.stdout:
            self.stdout.write(message)

    def client(self, title: str, **fields) -> Client:
        self.created += 1
        fields.setdefault("with_address", True)

        return ClientFactory(name=f"{PREFIX}{title}", **fields)

    def retainer(self, client: Client, name="Support Retainer", **fields):
        return self.kit.new_retainer(client, name, **fields)

    def term_case(
        self,
        title: str,
        *,
        months_ago: int = 3,
        start=None,
        monthly: int = 10 * H,
        carry: str = NONE,
        dev_avail: int = 0,
        migrated: int = 0,
        support: Callable | None = None,
        dev: Callable | None = None,
        purchases: list[dict] | None = None,
        bills: list[tuple] | None = None,
        retainer_name: str = "Support Retainer",
        client_fields: dict | None = None,
    ):
        """Builds a client with one retainer in one specific term state.

        If `carry` isn't NONE the term is number 2, preceded by a token
        first term so the term-history UI has something to show.

        Returns:
            tuple[Client, Retainer, ClientTerm]: What was created.
        """

        kit = self.kit
        client = self.client(title, **(client_fields or {}))
        retainer = self.retainer(client, retainer_name)

        if start == "ends_today":
            start = add_months(kit.today, -kit.cfg.term_months) + timedelta(
                days=1
            )
        elif start == "ended_yesterday":
            start = add_months(kit.today, -kit.cfg.term_months)
        elif start is None:
            start = kit.term_start(months_ago)

        number = 1

        if carry != NONE:
            first = kit.make_term(
                retainer, 1, add_months(start, -kit.cfg.term_months), monthly
            )
            kit.log(first, int(kit.base_allocation(first) * 0.5))
            number = 2

        term = kit.make_term(
            retainer,
            number,
            start,
            monthly,
            carry=carry,
            dev_minutes=dev_avail,
            migrated_minutes=migrated,
        )
        buffer_total = 0

        for spec in purchases or []:
            buffer_total += spec["minutes"]
            kit.purchase(
                term,
                spec["minutes"],
                historical=spec.get("historical", False),
                days_ago=spec.get("days_ago", 0),
            )

        base = kit.base_allocation(term)

        if support:
            kit.log(term, int(support(base, buffer_total)), SUPPORT)

        if dev:
            kit.log(term, int(dev(dev_avail)), DEVELOPMENT)

        summary = kit.summary(term)
        overage = {
            SUPPORT: summary.support_overage,
            DEVELOPMENT: summary.dev_overage,
        }

        for i, (entry_type, amount) in enumerate(bills or []):
            kit.bill(
                term,
                entry_type,
                int(amount(overage[entry_type])),
                days_ago=(i + 1) * 3,
            )

        return client, retainer, term

    def _seed_company_profile(self) -> None:
        """Fills the singleton company profile, only if still blank (so a
        developer's own settings are never overwritten)."""

        profile = CompanyProfile.get_solo()

        if profile.name:
            return

        profile.name = "Seed Data Studio Ltd"
        profile.address_line1 = "1 Example Street"
        profile.postal_code = "LV-1010"
        profile.city = "Riga"
        profile.country = "Latvia"
        profile.email = "billing@example.com"
        profile.phone = "+371 2000 0000"
        profile.vat_number = "LV40000000000"
        profile.registration_number = "40000000000"
        profile.iban = "LV00BANK0000000000000"
        profile.bic = "BANKLV22"
        profile.save()

    # ── Client-level states ───────────────────────────────────────────────────

    @scenario(
        "Client",
        "Minimal client (name only, no retainers)",
        "No notes, no address, no retainers: every empty state.",
    )
    def _minimal_client(self):
        self.client("Minimal client", notes="", with_address=False)

    @scenario(
        "Client",
        "Inactive client with live overage",
        "Inactive badge; must be excluded from dashboard/urgent lists.",
    )
    def _inactive_client(self):
        self.term_case(
            "Inactive client",
            support=lambda b, p: b + 300,
            client_fields=dict(is_active=False),
        )

    @scenario(
        "Client",
        "Inactive + active retainer on one client",
        "Inactive retainers are excluded from urgent lists.",
    )
    def _inactive_retainer(self):
        client, _, _ = self.term_case(
            "Mixed active and inactive retainers",
            support=lambda b, p: b * 0.5,
        )
        dead = self.retainer(
            client, "Legacy Retainer (inactive)", is_active=False
        )
        term = self.kit.make_term(dead, 1, self.kit.term_start(5), 8 * H)
        self.kit.log(term, int(self.kit.base_allocation(term) * 0.9))

    @scenario(
        "Client",
        "Retainers with no term at all",
        "Retainer card 'no term' state, active and inactive.",
    )
    def _no_term(self):
        client = self.client("Retainers without terms")
        self.retainer(client, "Awaiting Setup")
        self.retainer(client, "Cancelled Before Start", is_active=False)

    @scenario(
        "Client",
        "Five retainers on one client",
        "Card grid with many retainers in different states.",
    )
    def _many_retainers(self):
        client = self.client("Five retainers")
        shapes = [
            ("Support", 0.3),
            ("Design", 0.8),
            ("Development", 1.4),
            ("Hosting", 0.0),
            ("Training", 1.0),
        ]

        for name, pct in shapes:
            term = self.kit.make_term(
                self.retainer(client, name),
                1,
                self.kit.term_start(3),
                10 * H,
            )
            self.kit.log(term, int(self.kit.base_allocation(term) * pct))

    @scenario(
        "Client",
        "Full billing address + very long notes",
        "Address block and multi-paragraph notes.",
    )
    def _long_notes(self):
        self.term_case(
            "Long notes and full address",
            support=lambda b, p: b * 0.5,
            client_fields=dict(
                notes="\n\n".join(
                    _faker.paragraph(nb_sentences=8) for _ in range(6)
                ),
                with_address=True,
            ),
        )

    @scenario(
        "Client",
        "Stress text: huge names, markup, emoji, RTL",
        "200-char client + retainer names, <script>, unicode.",
    )
    def _stress_text(self):
        long_name = "Extremely Long Client Name " * 7
        client = self.client(
            long_name[:190].strip(),
            notes=(
                "<script>alert('xss')</script> <b>bold?</b> & ampersand "
                "\"quotes\" 'single'\nمرحبا بالعالم · שלום עולם · 日本語 · 🚀🔥\n"
                + "wordwithoutanyspaces" * 40
            ),
            address_line1="Straße des 17. Juni 135 — Hinterhaus",
            city="München",
            country="Deutschland",
        )
        retainer = self.retainer(
            client, ("Retainer With A Very Long Name " * 7)[:190].strip()
        )
        term = self.kit.make_term(retainer, 1, self.kit.term_start(2), 10 * H)
        self.kit.log(
            term,
            int(self.kit.base_allocation(term) * 0.8),
            description=lambda: '<i>Fixed</i> the "thing" & 🚀 ' + "long " * 30,
        )
        self.term_case(
            "Zoë & Søn — 株式会社 <Test>", support=lambda b, p: b * 0.5
        )

    # ── Multi-term history ────────────────────────────────────────────────────

    @scenario(
        "Term history",
        "Three terms: convert -> migrate -> active",
        "Carryover chain, purchases refunded/carried forward, reports.",
    )
    def _history_active(self):
        kit = self.kit
        client = self.client("Three-term history, current active")
        retainer = self.retainer(client)
        t1 = kit.make_term(retainer, 1, kit.term_start(28), 10 * H)
        kit.log(t1, int(kit.base_allocation(t1) * 0.55))
        kit.purchase(t1, 2 * H, notes="Prepaid before a launch")
        kit.log(t1, 3 * H, DEVELOPMENT)
        t2 = kit.renew(t1, CONVERT, purchase_resolution=HoursPurchase.REFUNDED)
        kit.purchase(t2, 5 * H, notes="Buffer for the migration project")
        kit.log(t2, int(kit.base_allocation(t2) * 0.85) + 100)
        kit.log(t2, 4 * H, DEVELOPMENT)
        t3 = kit.renew(
            t2,
            MIGRATE,
            12 * H,
            purchase_resolution=HoursPurchase.CARRIED_FORWARD,
        )
        kit.log(t3, int(kit.base_allocation(t3) * 0.6))
        kit.flush()
        first = kit.report(t1, self.staff["admin"], days_ago=700)
        kit.report(
            t2, None, days_ago=330, pdf=bytes(first.pdf) if first else None
        )

    @scenario(
        "Term history",
        "Four terms, latest expired (needs renewal)",
        "Long term switcher + renewal prompt on a deep history.",
    )
    def _history_expired(self):
        kit = self.kit
        client = self.client("Four-term history, latest expired")
        retainer = self.retainer(client)
        term = kit.make_term(retainer, 1, kit.term_start(50), 8 * H)
        kit.log(term, int(kit.base_allocation(term) * 0.7))

        for carry in (CONVERT, MIGRATE, CONVERT):
            if carry == MIGRATE:
                kit.purchase(term, 3 * H)
            term = kit.renew(
                term, carry, purchase_resolution=HoursPurchase.CARRIED_FORWARD
            )
            kit.log(term, int(kit.base_allocation(term) * 0.6))

    @scenario(
        "Term history",
        "Historical entries from before the first term",
        "Entries with no term (shown in a separate historical list).",
    )
    def _historical(self):
        kit = self.kit
        client = self.client("Entries predating the first term")
        retainer = self.retainer(client)
        term = kit.make_term(retainer, 1, kit.term_start(3), 10 * H)
        kit.log(term, int(kit.base_allocation(term) * 0.4))
        kit.flush()

        for i in range(7):
            when = term.start_date - timedelta(days=20 + i * 9)
            TimeEntry.objects.create(
                client=client,
                retainer=retainer,
                term=None,
                employee=self.staff["admin"],
                date=when,
                hours=i % 3,
                minutes=(30 if i % 3 == 0 else (i * 5) % 60),
                description=f"Pre-contract work #{i + 1}",
                type=DEVELOPMENT if i % 4 == 0 else SUPPORT,
            )

    # ── Entries / reports ─────────────────────────────────────────────────────

    @scenario(
        "Time entries",
        "Entry zoo (odd durations, text, authors)",
        "5m, 59m, whole hours, 12h, 2000-char multiline, inactive author.",
    )
    def _entry_zoo(self):
        kit = self.kit
        client = self.client("Entry zoo")
        retainer = self.retainer(client)
        term = kit.make_term(retainer, 1, kit.term_start(2), 20 * H)
        staff = self.staff
        sample = [
            (0, 5, SUPPORT, "Minimum-length entry", staff["admin"]),
            (0, 59, SUPPORT, "59 minutes", staff["other"]),
            (1, 0, DEVELOPMENT, "Exactly one hour", staff["tom"]),
            (12, 0, DEVELOPMENT, "Twelve hour marathon", staff["dana"]),
            (
                0,
                30,
                SUPPORT,
                "Entry by a deactivated employee",
                staff["inactive"],
            ),
            (
                2,
                15,
                SUPPORT,
                "Line one\nLine two\n\nLine four <b>html</b> & 🚀",
                staff["admin"],
            ),
            (
                3,
                0,
                SUPPORT,
                "Long: " + _faker.paragraph(nb_sentences=60)[:2000],
                staff["other"],
            ),
            (1, 30, SUPPORT, "x" * 400, staff["admin"]),
        ]
        days = [
            term.start_date,
            kit.today,
            kit.today,
            kit.today - timedelta(days=1),
        ]

        for i, (h, m, kind, text, who) in enumerate(sample):
            TimeEntry.objects.create(
                client=client,
                retainer=retainer,
                term=term,
                employee=who,
                date=days[i % len(days)],
                hours=h,
                minutes=m,
                description=text,
                type=kind,
            )

    @scenario(
        "Time entries",
        "Busy term: 150 entries in one term",
        "Long scrolling entry list on a single term.",
    )
    def _busy_term(self):
        _, _, term = self.term_case(
            "Busy term (150 entries)",
            monthly=40 * H,
            support=lambda b, p: b * 0.1,
        )
        self.kit.log(term, 20 * H, DEVELOPMENT, count=20)
        self.kit.log(term, 150 * 30, SUPPORT, count=130)

    @scenario(
        "Reports",
        "Overage reports: none, one, many, deleted author",
        "Report history list including author=None.",
    )
    def _reports(self):
        kit = self.kit
        staff = self.staff
        _, retainer, term = self.term_case(
            "Report history",
            support=lambda b, p: b + 240,
            client_fields=dict(with_address=True),
        )
        first = kit.report(term, staff["admin"], days_ago=1)
        pdf = bytes(first.pdf) if first else None

        for i in range(6):
            kit.report(
                term,
                None if i % 3 == 0 else staff["other"],
                days_ago=3 + i * 11,
                pdf=pdf,
            )

        # And a client with no address, so the report's bill-to block is bare.
        self.term_case(
            "Report with no client address",
            support=lambda b, p: b + 90,
            client_fields=dict(with_address=False, notes=""),
        )

    # ── Work orders & timers ──────────────────────────────────────────────────

    @scenario(
        "Work orders",
        "Work order lab (every status and timer state)",
        "OPEN / IN_PROGRESS / COMPLETED, running, paused, cap-hit, "
        "daily-dev-cap, someone else's timers, 40-item checklist.",
    )
    def _work_orders(self):
        kit = self.kit
        s = self.staff
        cap = kit.cfg.max_support_minutes_per_task
        done = WorkOrderItem.STATUS_COMPLETED
        paused = WorkOrderItem.STATUS_PAUSED
        running = WorkOrderItem.STATUS_RUNNING
        t_sup = WorkOrderItem.TYPE_SUPPORT
        t_dev = WorkOrderItem.TYPE_DEVELOPMENT
        t_ovr = WorkOrderItem.TYPE_SUPPORT_DEV_OVERAGE

        client = self.client("Work order lab")
        active = self.retainer(client, "Active Support")
        term = kit.make_term(active, 1, kit.term_start(4), 20 * H)
        kit.log(term, int(kit.base_allocation(term) * 0.4))
        expired = self.retainer(client, "Expired Retainer")
        kit.make_term(expired, 1, kit.term_start(16), 10 * H)
        inactive = self.retainer(client, "Inactive Retainer", is_active=False)
        kit.make_term(inactive, 1, kit.term_start(2), 10 * H)
        bare = self.retainer(client, "No-Term Retainer")
        wo = lambda r, t, **kw: kit.make_work_order(
            r, t, s["admin"], **kw
        )  # noqa: E731

        def items(order, rows):
            for i, row in enumerate(rows):
                kit.make_item(order, order=i, **row)

        wo(
            active,
            "Open: no checklist items yet",
            description="Empty OPEN state.",
            days_ago=1,
        )
        items(
            wo(active, "Open: nothing started", days_ago=2),
            [dict(description=f"Not started task {i + 1}") for i in range(4)],
        )
        items(
            wo(
                active,
                "In progress: every item status",
                days_ago=3,
                description="One of every item state and billing type.",
            ),
            [
                dict(
                    description="Completed (support)",
                    status=done,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[12, 8],
                    completed_days_ago=1,
                ),
                dict(
                    description="Completed (support + dev overage)",
                    status=done,
                    billing_type=t_ovr,
                    owner=s["other"],
                    segment_minutes=[cap, 25],
                    completed_days_ago=1,
                ),
                dict(
                    description="Completed (development)",
                    status=done,
                    billing_type=t_dev,
                    owner=s["tom"],
                    segment_minutes=[50, 40],
                    completed_days_ago=2,
                ),
                dict(
                    description="Paused (support, yours)",
                    status=paused,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[6, 4],
                ),
                dict(
                    description="Paused (development, someone else's)",
                    status=paused,
                    billing_type=t_dev,
                    owner=s["other"],
                    segment_minutes=[45],
                ),
                dict(
                    description="Paused (support + dev overage)",
                    status=paused,
                    billing_type=t_ovr,
                    owner=s["admin"],
                    segment_minutes=[cap, 25],
                ),
                dict(description="Not started"),
                dict(description="Not started (2)"),
            ],
        )
        items(
            wo(active, "Completed: everything done", days_ago=6),
            [
                dict(
                    description=f"Finished task {i + 1}",
                    status=done,
                    billing_type=(t_sup, t_dev, t_ovr)[i % 3],
                    owner=s["admin"],
                    segment_minutes=[
                        min(15 + i * 7, cap - 1) if i % 3 == 0 else 15 + i * 7
                    ],
                    completed_days_ago=i,
                )
                for i in range(5)
            ],
        )
        items(
            wo(active, "Half done (1 of 2)", days_ago=4),
            [
                dict(
                    description="Done",
                    status=done,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[10],
                    completed_days_ago=1,
                ),
                dict(description="Still to do"),
            ],
        )
        rows = []

        for i in range(40):
            if i < 15:
                rows.append(
                    dict(
                        description=f"Checklist step {i + 1}: {_faker.sentence(nb_words=5)}",
                        status=done,
                        billing_type=t_sup,
                        owner=s["admin"],
                        segment_minutes=[min(10 + i % 15, cap - 1)],
                        completed_days_ago=i % 7,
                    )
                )
            else:
                rows.append(
                    dict(
                        description=f"Checklist step {i + 1}: {_faker.sentence(nb_words=5)}"
                    )
                )

        items(wo(active, "Long checklist: 40 items", days_ago=8), rows)
        items(
            wo(
                active,
                ("Extremely long work order title " * 8)[:195].strip(),
                description="\n\n".join(
                    _faker.paragraph(nb_sentences=7) for _ in range(5)
                ),
                days_ago=9,
            ),
            [
                dict(
                    description=(
                        "A very long checklist item description " * 13
                    )[:495].strip()
                ),
                dict(
                    description='<b>Markup</b> & "quotes" 🚀 日本語',
                    status=paused,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[5],
                ),
            ],
        )

        # Timer states. NB: at most one RUNNING timer per employee, so each
        # running item has a different owner. The core admin's running timer
        # blocks that admin from starting another until it's stopped.
        items(
            wo(active, "Timer: running, yours (admin)", days_ago=0),
            [
                dict(
                    description="Running support timer",
                    status=running,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[3],
                    running_for=max(1, min(5, cap // 3)),
                ),
                dict(description="Queued after it"),
            ],
        )
        items(
            wo(active, "Timer: running, someone else's", days_ago=0),
            [
                dict(
                    description="Dev timer running (Olivia)",
                    status=running,
                    billing_type=t_dev,
                    owner=s["other"],
                    running_for=25,
                ),
                dict(
                    description="Overage timer running (Tom)",
                    status=running,
                    billing_type=t_ovr,
                    owner=s["tom"],
                    segment_minutes=[cap],
                    running_for=20,
                ),
            ],
        )
        items(
            wo(
                active,
                "Timer: paused AT the support cap",
                days_ago=1,
                description="Support item hit the cap: needs overage confirmation.",
            ),
            [
                dict(
                    description="Hit the cap (yours)",
                    status=paused,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[cap // 2, cap - cap // 2],
                ),
                dict(
                    description="Hit the cap (Olivia's)",
                    status=paused,
                    billing_type=t_sup,
                    owner=s["other"],
                    segment_minutes=[cap],
                ),
            ],
        )

        # Dana has already logged the daily dev maximum today.
        kit.log(
            term,
            round(kit.cfg.max_dev_hours_per_day * 60),
            DEVELOPMENT,
            count=3,
            employees=[s["dana"]],
            on=kit.today,
        )
        kit.flush()
        items(
            wo(
                active,
                "Timer: daily dev limit reached (log in as Dana)",
                days_ago=1,
                description="ui.dana@example.com / password has used today's dev cap.",
            ),
            [
                dict(
                    description="Dev item that must hard-stop",
                    status=paused,
                    billing_type=t_dev,
                    owner=s["dana"],
                    segment_minutes=[20],
                ),
                dict(description="Dev item not yet started"),
            ],
        )

        # Work orders on retainers in unusual states.
        items(
            wo(expired, "On an expired retainer", days_ago=5),
            [
                dict(
                    description="Finished before expiry",
                    status=done,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[20],
                    completed_days_ago=2,
                ),
                dict(description="Still open"),
            ],
        )
        items(
            wo(inactive, "On an inactive retainer", days_ago=7),
            [dict(description="Open task")],
        )
        items(
            wo(bare, "On a retainer with no term", days_ago=10),
            [
                dict(
                    description="Done with no term to bill against",
                    status=done,
                    billing_type=t_sup,
                    owner=s["admin"],
                    segment_minutes=[15],
                    completed_days_ago=1,
                ),
            ],
        )
