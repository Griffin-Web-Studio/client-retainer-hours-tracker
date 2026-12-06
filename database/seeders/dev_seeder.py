import random

from django.conf import settings
from django.core.management.base import OutputWrapper
from django.db import transaction

from database.factories.employee_factory import AdminFactory, EmployeeFactory
from database.seeders.kit import SeedKit
from database.seeders.random_seeder import RandomSeeder
from database.seeders.scenario_seeder import ScenarioSeeder
from tracker.models import Employee

# Fixed, well-known accounts the scenario matrix depends on (all use the
# password "password"). `inactive` is a deactivated employee.
SCENARIO_STAFF = {
    "other": ("Olivia Other", "ui.olivia@example.com", True),
    "dana": ("Dana DevCap", "ui.dana@example.com", True),
    "tom": ("Tom Third", "ui.tom@example.com", True),
    "inactive": ("Ivan Inactive", "ui.ivan@example.com", False),
}


# ───────────────────────────────────────────────────────────────| DevSeeder |──
class DevSeeder:
    """Seeds a rich fake dataset for development and demo purposes. Hard-errors
    if DEBUG is False - must never run in production. Non-destructive: appends
    to existing data.

    Two layers:
      1. The scenario matrix (`ScenarioSeeder`): small, deterministic, covers
         every UI-visible state of every model.
      2. The random fill (`RandomSeeder`): volume, in a realistic mix of states.
    """

    def run(
        self: DevSeeder,
        stdout: OutputWrapper = None,
        num_employees: int = 3,
        num_clients: int = 5,
        num_entries: int = 20,
        scenarios: bool = True,
        heavy: bool = False,
        batch_size: int = 100,
    ) -> None:
        """Runs the dev seed: employees + scenario matrix in one
        transaction, then the random fill in committed batches.

        Args:
            stdout (OutputWrapper, optional): Output wrapper.
            num_employees (int, optional): Random employees to create.
            num_clients (int, optional): Random clients to create.
            num_entries (int, optional): Time entries to spread over them.
            scenarios (bool, optional): Also build the scenario matrix.
            heavy (bool, optional): Heavy-volume mode.
            batch_size (int, optional): Random clients per committed
                transaction.
        """

        self._guard_production()

        with transaction.atomic():
            employees = self._seed_employees(stdout, num_employees)
            staff = self._seed_staff(stdout)
            pool = employees + [
                e for key, e in staff.items() if key != "inactive"
            ]
            kit = SeedKit(pool)

            if scenarios:
                ScenarioSeeder(kit, staff, stdout).run()

        counts = RandomSeeder(kit, stdout, heavy=heavy).run(
            num_clients, num_entries, batch_size
        )

        self._log(
            stdout,
            "  ✔️ Random fill: "
            + ", ".join(
                f"{v} {k.replace('_', ' ')}" for k, v in counts.items()
            ),
        )

    # ── Private ───────────────────────────────────────────────────────────────

    def _guard_production(self: DevSeeder) -> None:
        if not settings.DEBUG:
            raise RuntimeError(
                "DevSeeder refused to run: DEBUG is False.\n"
                "This seeder is for development only."
            )

    def _log(self: DevSeeder, stdout: OutputWrapper, message: str) -> None:
        if stdout:
            stdout.write(message)

    def _seed_employees(
        self: DevSeeder, stdout: OutputWrapper, count: int
    ) -> list:
        created = []

        # At least one extra admin in the dev dataset
        admin = AdminFactory(password="password")
        created.append(admin)
        self._log(stdout, f"  ✔️ Admin employee: {admin.email} / password")

        for _ in range(count):
            employee = EmployeeFactory(password="password")
            created.append(employee)
            self._log(stdout, f"  ✔️ Employee: {employee.email} / password")

        return created

    def _seed_staff(self: DevSeeder, stdout: OutputWrapper) -> dict:
        """Gets the core admin plus the fixed scenario accounts."""

        staff = {
            "admin": (
                Employee.objects.filter(email="admin@example.com").first()
                or Employee.objects.filter(is_superuser=True)
                .order_by("pk")
                .first()
            )
        }

        for key, (name, email, active) in SCENARIO_STAFF.items():
            staff[key] = EmployeeFactory(
                name=name, email=email, is_active=active, password="password"
            )

        self._log(
            stdout,
            "  ✔️ Scenario accounts (password 'password'): "
            + ", ".join(e for _, e, _ in SCENARIO_STAFF.values()),
        )

        return staff
