from datetime import date, timedelta

from django.test import TestCase

from tracker.hours import (
    calculate_term_hours,
    calculate_term_hours_from_totals,
    hm_to_minutes,
)
from tracker.models import (
    Client,
    ClientTerm,
    Employee,
    HoursPurchase,
    Retainer,
    TimeEntry,
    WorkOrder,
    WorkOrderItem,
)
from tracker.queries import ranked_work_orders, urgent_retainers


def make_term(retainer, number, start, monthly_hours=10, **extra):
    return ClientTerm.objects.create(
        retainer=retainer,
        term_number=number,
        start_date=start,
        end_date=start + timedelta(days=364),
        monthly_hours=monthly_hours,
        monthly_minutes=0,
        **extra,
    )


class QueryTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = Employee.objects.create_user("q@example.com", "Q", "pw")

    def log(self, term, hours, minutes, kind="SUPPORT"):
        TimeEntry.objects.create(
            client=term.retainer.client,
            retainer=term.retainer,
            term=term,
            employee=self.user,
            date=term.start_date,
            hours=hours,
            minutes=minutes,
            description="x",
            type=kind,
        )


class SummaryFromTotalsTests(QueryTestCase):
    def test_matches_the_entry_based_calculation(self):
        c = Client.objects.create(name="A")
        r = Retainer.objects.create(client=c, name="R")
        term = make_term(
            r, 1, date.today().replace(day=1), dev_hours_from_conversion=2
        )
        self.log(term, 3, 30)
        self.log(term, 1, 15, "DEVELOPMENT")
        self.log(term, 0, 45, "DEVELOPMENT")
        HoursPurchase.objects.create(term=term, hours=2, minutes=30)
        entries = list(term.time_entries.all())
        purchases = list(term.hours_purchases.all())

        from_entries = calculate_term_hours(term, entries, purchases)
        from_totals = calculate_term_hours_from_totals(
            term,
            hm_to_minutes(3, 30),
            hm_to_minutes(2, 0),
            hm_to_minutes(2, 30),
        )

        self.assertEqual(from_entries, from_totals)


class UrgentRetainersTests(QueryTestCase):
    def build(self):
        today = date.today().replace(day=1)
        specs = [
            ("healthy", 0, 1, 0),
            ("low", 0, 10, 0),
            ("over", 0, 60, 0),
            ("expired-a", 14, 5, 0),
            ("expired-b", 20, 1, 0),
        ]
        for name, months_ago, hours, buf in specs:
            c = Client.objects.create(name=name)
            r = Retainer.objects.create(client=c, name="R")
            start = today
            for _ in range(months_ago):
                start = (start - timedelta(days=1)).replace(day=1)
            term = make_term(r, 1, start)
            self.log(term, hours, 0)
            self.log(term, 0, 30, "DEVELOPMENT")
        # A retainer with no term at all is simply left out.
        Retainer.objects.create(
            client=Client.objects.create(name="none"), name="R"
        )
        # Inactive retainers/clients are excluded.
        Retainer.objects.create(
            client=Client.objects.create(name="off", is_active=False), name="R"
        )

    def test_matches_per_retainer_calculation_and_ranking(self):
        self.build()
        rows = urgent_retainers()
        self.assertEqual(len(rows), 5)

        for retainer, term, summary in rows:
            expected = calculate_term_hours(
                term,
                list(term.time_entries.all()),
                list(term.hours_purchases.all()),
            )
            self.assertEqual(summary, expected, retainer.client.name)

        # Expired first (longest overdue first), then least hours left.
        names = [r.client.name for r, _, _ in rows]
        self.assertEqual(names[:2], ["expired-b", "expired-a"])
        remaining = [s.remaining_support for _, _, s in rows[2:]]
        self.assertEqual(remaining, sorted(remaining))

    def test_uses_the_latest_term_only(self):
        c = Client.objects.create(name="two")
        r = Retainer.objects.create(client=c, name="R")
        old = date.today().replace(day=1) - timedelta(days=800)
        make_term(r, 1, old)
        current = make_term(r, 2, date.today().replace(day=1))
        ((_, term, _),) = urgent_retainers()
        self.assertEqual(term.pk, current.pk)

    def test_query_count_does_not_grow_with_retainer_count(self):
        self.build()
        with self.assertNumQueries(4):
            urgent_retainers()

        for i in range(10):
            c = Client.objects.create(name=f"extra{i}")
            r = Retainer.objects.create(client=c, name="R")
            self.log(make_term(r, 1, date.today().replace(day=1)), 1, 0)

        with self.assertNumQueries(4):
            urgent_retainers()


class RankedWorkOrdersTests(QueryTestCase):
    def wo(self, title, statuses):
        c = Client.objects.get_or_create(name="C")[0]
        r = Retainer.objects.get_or_create(client=c, name="R")[0]
        wo = WorkOrder.objects.create(
            retainer=r, title=title, created_by=self.user
        )
        for i, status in enumerate(statuses):
            WorkOrderItem.objects.create(
                work_order=wo,
                description=f"i{i}",
                status=status,
                order=i,
                billing_type="" if status == "NOT_STARTED" else "SUPPORT",
                owner=None if status == "NOT_STARTED" else self.user,
            )
        return wo

    def test_database_ranking_mirrors_the_status_property(self):
        D, N, P, R = "COMPLETED", "NOT_STARTED", "PAUSED", "RUNNING"
        cases = {
            "empty": [],
            "all-idle": [N, N],
            "all-done": [D, D, D],
            "mixed-done-idle": [D, N],
            "paused": [P],
            "running+idle": [R, N],
            "idle+paused": [N, P],
        }
        for title, statuses in cases.items():
            self.wo(title, statuses)

        ranked = list(ranked_work_orders())
        self.assertEqual(len(ranked), len(cases))

        # Same grouping the `status` property gives, In Progress first.
        order = {"IN_PROGRESS": 0, "OPEN": 1, "COMPLETED": 2}
        self.assertEqual(
            [order[w.status] for w in ranked],
            sorted(order[w.status] for w in ranked),
        )
        by_title = {w.title: w.status for w in ranked}
        self.assertEqual(by_title["empty"], "OPEN")
        self.assertEqual(by_title["all-idle"], "OPEN")
        self.assertEqual(by_title["all-done"], "COMPLETED")
        self.assertEqual(by_title["mixed-done-idle"], "IN_PROGRESS")
        self.assertEqual(by_title["paused"], "IN_PROGRESS")

    def test_is_a_queryset_so_pagination_can_limit_in_the_database(self):
        self.wo("a", [])
        self.assertTrue(hasattr(ranked_work_orders(), "query"))
        # Sorting a supplied list still works (the original behaviour).
        a = self.wo("b", ["COMPLETED"])
        self.assertEqual(ranked_work_orders([a]), [a])
