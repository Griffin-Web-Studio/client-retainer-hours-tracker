"""Randomised fill: lots of plausible clients in a *mix* of states.

Complements `ScenarioSeeder` (guaranteed states, small) with volume. The
same code serves the normal `--full` fill and the huge `--stupid-dangerus`
one - only the numbers differ. Everything is built through `SeedKit`, so
terms, renewals, carryovers, purchases, billings and work orders are all
internally consistent rather than just random rows.
"""

from __future__ import annotations

import random
import time

from django.db import transaction
from faker import Faker

from database.factories.client_factory import ClientFactory
from database.seeders.kit import DEVELOPMENT, SUPPORT, SeedKit
from tracker.models import ClientTerm, HoursPurchase, WorkOrderItem

_faker = Faker()

RETAINER_NAMES = [
    "Support Retainer",
    "Design Retainer",
    "Development Retainer",
    "Hosting & Maintenance",
    "SEO Retainer",
    "Training Retainer",
]
H = 60


class RandomSeeder:
    """Creates `num_clients` clients with randomised retainers, term
    histories, usage, purchases, billings, reports and work orders."""

    def __init__(self, kit: SeedKit, stdout=None, heavy: bool = False) -> None:
        """Args:
        kit (SeedKit): Shared builder (its employee pool supplies
            every author).
        stdout: Optional output wrapper.
        heavy (bool, optional): Bigger per-retainer histories and
            more work orders (used by `--stupid-dangerus`).
        """

        self.kit = kit
        self.stdout = stdout
        self.heavy = heavy
        self.counts = dict(
            clients=0, retainers=0, terms=0, work_orders=0, items=0
        )

    def run(
        self, num_clients: int, num_entries: int, batch_size: int = 100
    ) -> dict:
        """Builds the dataset in committed batches.

        Each batch is its own transaction, so progress is visible, memory
        stays flat, and an interrupted run keeps everything committed so
        far.

        Args:
            num_clients (int): Clients to create.
            num_entries (int): Time entries to distribute across all of
                them (approximate - every term gets at least one).
            batch_size (int, optional): Clients per transaction.

        Returns:
            dict: Counts of what was created.
        """

        per_client = max(1, num_entries // max(1, num_clients))
        batch_size = max(1, batch_size)
        started = time.monotonic()
        done = 0

        while done < num_clients:
            size = min(batch_size, num_clients - done)

            with transaction.atomic():
                for _ in range(size):
                    self._client(per_client)
                    self.kit.flush()

            done += size

            if self.stdout:
                self.stdout.write(
                    f"  … {done}/{num_clients} clients committed "
                    f"({self.counts['retainers']} retainers, "
                    f"{self.counts['terms']} terms, "
                    f"{time.monotonic() - started:.0f}s)"
                )
                self.stdout.flush()

        return self.counts

    # ── Private ───────────────────────────────────────────────────────────────

    def _client(self, entry_budget: int) -> None:
        kit = self.kit
        client = ClientFactory(
            is_active=random.random() > 0.08,
            notes=random.choice([_faker.sentence(), _faker.paragraph(), ""]),
            with_address=random.random() < 0.6,
        )
        self.counts["clients"] += 1
        n_retainers = random.choice(
            [1, 1, 2, 2, 3] + ([4, 5, 6] if self.heavy else [])
        )
        names = random.sample(RETAINER_NAMES, n_retainers)
        plans = []

        for name in names:
            # ~3% of retainers have no term yet.
            n_terms = (
                0
                if random.random() < 0.03
                else random.choice(
                    [1, 1, 1, 2, 2, 3] + ([4, 5] if self.heavy else [])
                )
            )
            plans.append((name, n_terms))

        total_terms = max(1, sum(n for _, n in plans))
        per_term = max(1, entry_budget // total_terms)

        for name, n_terms in plans:
            retainer = kit.new_retainer(
                client, name, is_active=random.random() > 0.07
            )
            self.counts["retainers"] += 1
            term = self._term_chain(retainer, n_terms, per_term)
            self._work_orders(retainer)

            if term is not None and random.random() < 0.15:
                kit.flush()
                kit.report(term, random.choice(kit.employees))

    def _term_chain(self, retainer, n_terms: int, per_term: int):
        """Builds `n_terms` consecutive terms ending active (~80%) or
        expired (~20%, awaiting renewal). Returns the latest term."""

        if n_terms == 0:
            return None

        kit = self.kit
        final_expired = random.random() < 0.2
        final_ago = (
            random.randint(13, 20) if final_expired else random.randint(0, 11)
        )
        monthly = random.choice(
            [30, 60, 5 * H, 8 * H, 10 * H, 15 * H, 20 * H, 40 * H]
        )
        term = kit.make_term(
            retainer, 1, kit.term_start(final_ago + 12 * (n_terms - 1)), monthly
        )
        self.counts["terms"] += 1

        for n in range(1, n_terms + 1):
            is_last = n == n_terms
            self._fill_term(term, per_term, last=is_last, expired=final_expired)

            if is_last:
                break

            carry = random.choice(
                [ClientTerm.CARRY_CONVERT_DEV, ClientTerm.CARRY_MIGRATE]
            )
            resolution = random.choice(
                [HoursPurchase.REFUNDED, HoursPurchase.CARRIED_FORWARD]
            )
            monthly = random.choice(
                [monthly, monthly, monthly + 2 * H, max(30, monthly - H)]
            )
            term = kit.renew(
                term, carry, monthly, purchase_resolution=resolution
            )
            self.counts["terms"] += 1

        return term

    def _fill_term(self, term, count: int, last: bool, expired: bool) -> None:
        """Logs usage, purchases and billings for a term in a random state."""

        kit = self.kit

        if random.random() < 0.25:
            kit.purchase(
                term,
                random.choice([60, 2 * H, 5 * H, 10 * H]),
                days_ago=random.randint(0, 200),
            )

        buffer_total = sum(
            h.hours * 60 + h.minutes for h in term.hours_purchases.all()
        )
        base = kit.base_allocation(term)

        if last and not expired:
            roll = random.random()
            pct = (
                random.uniform(0.0, 0.7)
                if roll < 0.55
                else (
                    random.uniform(0.76, 1.0)
                    if roll < 0.8
                    else random.uniform(1.0, 1.4)
                )
            )
        else:
            pct = random.uniform(0.2, 1.3)

        dev_available = (
            term.dev_hours_from_conversion * 60
            + term.dev_minutes_from_conversion
        )
        support = int(pct * (base + buffer_total))
        dev = (
            int(dev_available * random.uniform(0.0, 1.3))
            if dev_available
            else (random.choice([0, 0, 0, 90, 4 * H]))
        )
        dev_count = max(1, count // 4)
        kit.log(term, support, SUPPORT, count=max(1, count - dev_count))

        if dev:
            kit.log(term, dev, DEVELOPMENT, count=dev_count)

        if random.random() < 0.5:
            summary = kit.summary(term)

            if summary.support_overage:
                kit.bill(
                    term,
                    SUPPORT,
                    int(
                        summary.support_overage * random.choice([0.4, 1.0, 1.0])
                    ),
                    days_ago=random.randint(0, 60),
                )

            if summary.dev_overage:
                kit.bill(
                    term,
                    DEVELOPMENT,
                    int(summary.dev_overage * random.choice([0.5, 1.0])),
                    days_ago=random.randint(0, 60),
                )

    def _work_orders(self, retainer) -> None:
        """Creates work orders with a random spread of item states. Never
        creates RUNNING items: only one timer may run per employee."""

        kit = self.kit
        cap = kit.cfg.max_support_minutes_per_task
        upper = 6 if self.heavy else 3

        for _ in range(random.choice([0, 0, 1, 1, 2, upper])):
            wo = kit.make_work_order(
                retainer,
                _faker.sentence(nb_words=random.randint(2, 7))[:-1],
                random.choice(kit.employees),
                description=random.choice(["", _faker.paragraph()]),
                days_ago=random.randint(0, 120),
            )
            self.counts["work_orders"] += 1

            for order in range(random.choice([0, 1, 3, 5, 8, 12])):
                state = random.choices(
                    [
                        WorkOrderItem.STATUS_NOT_STARTED,
                        WorkOrderItem.STATUS_COMPLETED,
                        WorkOrderItem.STATUS_PAUSED,
                    ],
                    weights=[40, 35, 25],
                )[0]
                kind = random.choice(
                    [
                        WorkOrderItem.TYPE_SUPPORT,
                        WorkOrderItem.TYPE_SUPPORT,
                        WorkOrderItem.TYPE_DEVELOPMENT,
                        WorkOrderItem.TYPE_SUPPORT_DEV_OVERAGE,
                    ]
                )
                length = random.randint(
                    5, cap * 2 if kind != WorkOrderItem.TYPE_SUPPORT else cap
                )
                kit.make_item(
                    wo,
                    _faker.sentence(nb_words=random.randint(3, 9)),
                    status=state,
                    billing_type=kind,
                    owner=random.choice(kit.employees),
                    segment_minutes=[length],
                    order=order,
                    completed_days_ago=random.randint(0, 30),
                )
                self.counts["items"] += 1
