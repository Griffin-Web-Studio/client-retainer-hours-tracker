import re
from datetime import date, timedelta

from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from tracker.models import (
    Client,
    ClientTerm,
    Employee,
    OverageBilling,
    Retainer,
    TimeEntry,
    WorkOrder,
)
from tracker.pagination import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    build_url,
    paginate,
    param_names,
    parse_page_size,
)


class ParsePageSizeTests(TestCase):
    def test_missing_or_junk_falls_back_to_default(self):
        for raw in (None, "", "abc", "1.5", "-3", "0", "  "):
            with self.subTest(raw=raw):
                self.assertEqual(parse_page_size(raw), DEFAULT_PAGE_SIZE)

    def test_custom_default(self):
        self.assertEqual(parse_page_size(None, default=7), 7)

    def test_presets_and_custom_sizes_are_honoured(self):
        for raw, expected in (("5", 5), ("100", 100), ("4", 4), ("125", 125)):
            with self.subTest(raw=raw):
                self.assertEqual(parse_page_size(raw), expected)

    def test_capped_at_max(self):
        self.assertEqual(parse_page_size("999999"), MAX_PAGE_SIZE)


class ParamNamesTests(TestCase):
    def test_unprefixed(self):
        self.assertEqual(param_names(), ("page", "per_page"))

    def test_prefixed(self):
        self.assertEqual(
            param_names("entries"), ("entries_page", "entries_per_page")
        )


class PaginateTests(TestCase):
    def setUp(self):
        self.rf = RequestFactory()
        self.items = list(range(1, 101))

    def get(self, query=""):
        return self.rf.get("/x/" + (f"?{query}" if query else ""))

    def test_defaults(self):
        pg = paginate(self.get(), self.items)
        self.assertEqual(pg.per_page, DEFAULT_PAGE_SIZE)
        self.assertEqual(pg.items, self.items[:25])
        self.assertEqual((pg.number, pg.num_pages, pg.total), (1, 4, 100))
        self.assertEqual((pg.start_index, pg.end_index), (1, 25))

    def test_custom_size_4_and_125(self):
        pg = paginate(self.get("per_page=4&page=3"), self.items)
        self.assertEqual(pg.items, [9, 10, 11, 12])
        self.assertTrue(pg.is_custom_size)
        pg = paginate(self.get("per_page=125"), self.items)
        self.assertEqual(len(pg), 100)
        self.assertEqual(pg.num_pages, 1)

    def test_bad_page_numbers_are_clamped(self):
        self.assertEqual(paginate(self.get("page=abc"), self.items).number, 1)
        self.assertEqual(paginate(self.get("page=0"), self.items).number, 1)
        self.assertEqual(paginate(self.get("page=-2"), self.items).number, 1)
        self.assertEqual(paginate(self.get("page=999"), self.items).number, 4)

    def test_prefixes_are_independent(self):
        req = self.get("a_page=2&a_per_page=10&b_per_page=5")
        a = paginate(req, self.items, "a")
        b = paginate(req, self.items, "b")
        self.assertEqual(a.items[0], 11)
        self.assertEqual((b.number, b.per_page), (1, 5))

    def test_empty_list(self):
        pg = paginate(self.get(), [])
        self.assertEqual((pg.total, pg.items, pg.start_index), (0, [], 0))
        self.assertFalse(pg.show_controls)

    def test_controls_hidden_only_when_everything_fits(self):
        self.assertFalse(paginate(self.get(), [1, 2, 3, 4, 5]).show_controls)
        self.assertTrue(paginate(self.get(), list(range(6))).show_controls)
        # A tiny custom size makes extra pages: must stay navigable.
        self.assertTrue(
            paginate(self.get("per_page=2"), [1, 2, 3, 4, 5]).show_controls
        )


class BuildUrlTests(TestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def test_preserves_other_params_and_sets_new(self):
        req = self.rf.get("/p/?entries_page=2&billings_page=3&q=a+b")
        url = build_url(req, {"entries_page": 5})
        self.assertTrue(url.startswith("/p/?"))
        self.assertIn("entries_page=5", url)
        self.assertIn("billings_page=3", url)
        self.assertIn("q=a+b", url)

    def test_drop_and_anchor(self):
        req = self.rf.get("/p/?page=4&per_page=10")
        url = build_url(req, {"per_page": 50}, drop=["page"], anchor="t")
        self.assertEqual(url, "/p/?per_page=50#t")

    def test_no_params_gives_bare_path(self):
        self.assertEqual(build_url(self.rf.get("/p/"), {}), "/p/")


# Views render the base template, which needs a built staticfiles manifest;
# tests run with DEBUG off and no collectstatic, so use plain storage.
@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }
)
class ViewTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = Employee.objects.create_user(
            "tester@example.com", "Tester", "pw"
        )

    def setUp(self):
        self.client.force_login(self.user)
        # Satisfies the OIDC session-refresh middleware when it's enabled.
        session = self.client.session
        session["oidc_id_token_expiration"] = 9_999_999_999
        session.save()

    def rows(self, response, marker):
        return len(re.findall(marker, response.content.decode()))


class ClientListPaginationTests(ViewTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        Client.objects.bulk_create(
            Client(name=f"Client {i:03d}") for i in range(60)
        )

    def test_default_page(self):
        r = self.client.get(reverse("client-list"))
        self.assertEqual(self.rows(r, r"Client \d{3}"), 25)
        self.assertContains(r, "60 clients")
        self.assertContains(r, 'of <span class="text-slate-200">60</span>')
        self.assertContains(r, "Client 000")
        self.assertNotContains(r, "Client 025")

    def test_second_and_last_page(self):
        r = self.client.get(reverse("client-list"), {"page": 3})
        self.assertEqual(self.rows(r, r"Client \d{3}"), 10)
        self.assertContains(r, "Client 059")

    def test_page_beyond_end_shows_last_page(self):
        r = self.client.get(reverse("client-list"), {"page": 99})
        self.assertContains(r, "Client 059")

    def test_custom_page_size(self):
        r = self.client.get(reverse("client-list"), {"per_page": 4})
        self.assertEqual(self.rows(r, r"Client \d{3}"), 4)
        r = self.client.get(reverse("client-list"), {"per_page": 125})
        self.assertEqual(self.rows(r, r"Client \d{3}"), 60)

    def test_junk_size_uses_default(self):
        r = self.client.get(reverse("client-list"), {"per_page": "lots"})
        self.assertEqual(self.rows(r, r"Client \d{3}"), 25)

    def test_no_row_repeats_or_goes_missing_across_pages(self):
        seen = []
        for page in range(1, 7):
            r = self.client.get(
                reverse("client-list"), {"per_page": 10, "page": page}
            )
            seen += re.findall(r"Client \d{3}", r.content.decode())
        self.assertEqual(sorted(set(seen)), sorted(seen))
        self.assertEqual(len(seen), 60)

    def test_pager_links_keep_page_size(self):
        r = self.client.get(reverse("client-list"), {"per_page": 10})
        self.assertContains(r, 'href="/clients/?per_page=10&amp;page=2"')

    def test_size_links_reset_to_first_page(self):
        r = self.client.get(reverse("client-list"), {"per_page": 10, "page": 3})
        self.assertContains(r, 'href="/clients/?per_page=50"')

    def test_no_pager_for_a_short_list(self):
        Client.objects.filter(name__gte="Client 003").delete()
        r = self.client.get(reverse("client-list"))
        self.assertNotContains(r, 'aria-label="Pagination"')


class RetainerDetailPaginationTests(ViewTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.c = Client.objects.create(name="Acme")
        cls.r = Retainer.objects.create(client=cls.c, name="Support")
        start = date.today().replace(day=1)
        cls.term = ClientTerm.objects.create(
            retainer=cls.r,
            term_number=1,
            start_date=start,
            end_date=start + timedelta(days=364),
            monthly_hours=10,
            monthly_minutes=0,
        )
        TimeEntry.objects.bulk_create(
            TimeEntry(
                client=cls.c,
                retainer=cls.r,
                term=cls.term,
                employee=cls.user,
                date=start,
                hours=0,
                minutes=15,
                description=f"entry-{i:03d}",
            )
            for i in range(40)
        )
        for i in range(12):
            OverageBilling.objects.create(
                client=cls.c,
                term=cls.term,
                type="SUPPORT",
                hours_charged=0,
                minutes_charged=10,
                invoice_ref=f"BILLREF-{i:03d}",
            )
        cls.url = reverse("retainer-detail", args=[cls.c.pk, cls.r.pk])

    def test_entries_paged_without_affecting_the_hours_summary(self):
        r = self.client.get(self.url)
        self.assertEqual(self.rows(r, r"entry-\d{3}"), 25)
        # 40 x 15m = 10h used: the summary counts every entry, not the page.
        self.assertEqual(r.context["summary"].total_support_used, 600)

    def test_lists_page_independently(self):
        r = self.client.get(
            self.url,
            {"entries_page": 2, "entries_per_page": 10, "billings_page": 2},
        )
        self.assertEqual(self.rows(r, r"entry-\d{3}"), 10)
        # default billings size is 10, so page 2 holds the last 2 of 12
        self.assertEqual(self.rows(r, r"BILLREF-\d{3}"), 2)

    def test_pager_links_carry_other_lists_state_and_anchor(self):
        r = self.client.get(
            self.url, {"entries_per_page": 10, "billings_page": 2}
        )
        body = r.content.decode()
        self.assertRegex(
            body,
            r'href="[^"]*billings_page=2[^"]*entries_page=2[^"]*#entries"'
            r'|href="[^"]*entries_page=2[^"]*billings_page=2[^"]*#entries"',
        )

    def test_custom_size_form_keeps_other_params(self):
        r = self.client.get(self.url, {"billings_page": 2})
        self.assertContains(
            r, '<input type="hidden" name="billings_page" value="2">'
        )
        self.assertContains(r, 'name="entries_per_page"')


class WorkOrderListPaginationTests(ViewTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.c = Client.objects.create(name="Acme")
        cls.r = Retainer.objects.create(client=cls.c, name="Support")
        WorkOrder.objects.bulk_create(
            WorkOrder(retainer=cls.r, title=f"WO {i:03d}", created_by=cls.user)
            for i in range(30)
        )

    def test_per_retainer_list(self):
        url = reverse("work-order-list", args=[self.c.pk, self.r.pk])
        r = self.client.get(url, {"per_page": 10})
        self.assertEqual(self.rows(r, r"WO \d{3}"), 10)

    def test_company_wide_list(self):
        r = self.client.get(reverse("work-order-list-all"), {"per_page": 10})
        self.assertEqual(self.rows(r, r"WO \d{3}"), 10)
        self.assertContains(r, "30 work orders")
        r = self.client.get(
            reverse("work-order-list-all"), {"per_page": 10, "page": 3}
        )
        self.assertEqual(self.rows(r, r"WO \d{3}"), 10)


class DashboardAndClientDetailTests(ViewTestCase):
    def test_dashboard_client_grid_pages_with_its_own_params(self):
        Client.objects.bulk_create(
            Client(name=f"Client {i:03d}") for i in range(30)
        )
        r = self.client.get(reverse("dashboard"))
        self.assertEqual(self.rows(r, r"Client \d{3}\n"), 12)
        r = self.client.get(
            reverse("dashboard"), {"clients_page": 3, "clients_per_page": 12}
        )
        self.assertContains(r, "Client 029")

    def test_client_detail_retainer_cards_page(self):
        c = Client.objects.create(name="Big")
        Retainer.objects.bulk_create(
            Retainer(client=c, name=f"Ret {i:02d}") for i in range(25)
        )
        url = reverse("client-detail", args=[c.pk])
        r = self.client.get(url, {"retainers_per_page": 5})
        self.assertEqual(len(r.context["retainer_data"]), 5)
        r = self.client.get(url, {"retainers_per_page": 5, "retainers_page": 5})
        self.assertEqual(len(r.context["retainer_data"]), 5)
