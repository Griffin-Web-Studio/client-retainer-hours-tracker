import argparse
import random
import sys

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser
from faker import Faker

from database.seeders.scenario_seeder import SCENARIOS, TERM_CASES
from database.seeders.seeder import Seeder

# Defaults for the normal `--full` fill vs. `--stupid-dangerus`. An explicit
# --employees/--clients/--entries always wins over either.
NORMAL = dict(employees=3, clients=5, entries=20)
STUPID = dict(employees=40, clients=2000, entries=400_000)


def format_reference(parser: argparse.ArgumentParser, indent: str = "") -> str:
    """Renders a parser's full help, recursing into any sub-commands.

    Used for the "what can I do?" output printed by a bare `manage.py seed`,
    so a sub-command added to the parser later is documented automatically.

    Args:
        parser (argparse.ArgumentParser): Parser to document.
        indent (str, optional): Prefix for nested sub-command help.

    Returns:
        str: The help text, sub-commands included.
    """

    text = parser.format_help()
    out = [indent + line if line else line for line in text.splitlines()]

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                out.append("")
                out.append(f"{indent}── sub-command: {name} ──")
                out.append(format_reference(sub, indent + "  "))

    return "\n".join(out)


def scenario_catalogue() -> str:
    """Lists every scenario in the matrix, grouped."""

    rows: dict[str, list[tuple[str, str]]] = {}

    for info in SCENARIOS:
        rows.setdefault(info.group, []).append((info.title, info.description))

    for group, title, desc, _kwargs in TERM_CASES:
        rows.setdefault(group, []).append((title, desc))

    lines = [
        f"Scenario matrix ({sum(map(len, rows.values()))} scenarios,"
        " each a client named '[UI] <title>'):"
    ]

    for group, items in rows.items():
        lines.append(f"\n  {group}")

        for title, desc in items:
            lines.append(f"    - {title}")

            if desc:
                lines.append(f"        {desc}")

    return "\n".join(lines)


# ─────────────────────────────────────────────────────────────────| Command |──
class Command(BaseCommand):
    """Seeder Command

    Args:
        BaseCommand (BaseCommand): Base command
    """

    help = "Seed the database. Run with no arguments to see every option."

    def create_parser(self, prog_name, subcommand, **kwargs):
        # Keep the epilog's hand-formatted layout intact.
        kwargs.setdefault(
            "formatter_class", argparse.RawDescriptionHelpFormatter
        )

        return super().create_parser(prog_name, subcommand, **kwargs)

    def add_arguments(self, parser: CommandParser) -> None:
        """Arguments handler

        Args:
            parser (CommandParser): Command parser
        """

        parser.epilog = (
            "What gets created:\n"
            "  (no flags)          Core data only: the admin account\n"
            "                      (admin@example.com / changeme123). Safe anywhere.\n"
            "  --full              Core + dev data (DEBUG only): extra employees,\n"
            "                      the scenario matrix (one client per UI state of\n"
            "                      every model; see --list-scenarios) and a random\n"
            "                      fill in a realistic mix of states.\n"
            "  --stupid-dangerus   --full at silly volume (defaults: 40 employees,\n"
            "                      2000 clients, 400000 entries plus work orders,\n"
            "                      purchases, billings) to stress-test a busy business.\n"
            "\n"
            "Seeded logins (password 'password'): the generated admin and employees,\n"
            "plus ui.olivia@, ui.dana@ (hit today's dev cap), ui.tom@ and\n"
            "ui.ivan@ (deactivated), all @example.com.\n"
            "\n"
            "Examples:\n"
            "  python manage.py seed --full\n"
            "  python manage.py seed --full --seed 42      # reproducible data\n"
            "  python manage.py seed --full --clients 50 --entries 2000\n"
            "  python manage.py seed --stupid-dangerus --yes\n"
            "  python manage.py seed --list-scenarios"
        )
        parser.add_argument(
            "--full",
            action="store_true",
            help="Seed the full fake dataset (development only).",
        )
        parser.add_argument(
            "--employees",
            type=int,
            default=None,
            metavar="N",
            help=(
                "Random employees to create (default: "
                f"{NORMAL['employees']}; {STUPID['employees']} with "
                "--stupid-dangerus)."
            ),
        )
        parser.add_argument(
            "--clients",
            type=int,
            default=None,
            metavar="N",
            help=(
                "Random clients to create (default: "
                f"{NORMAL['clients']}; {STUPID['clients']} with "
                "--stupid-dangerus)."
            ),
        )
        parser.add_argument(
            "--entries",
            type=int,
            default=None,
            metavar="N",
            help=(
                "Total time entries to spread across the random clients "
                f"(default: {NORMAL['entries']}; {STUPID['entries']:,} with "
                "--stupid-dangerus)."
            ),
        )
        parser.add_argument(
            "--batch-size",
            type=int,
            default=100,
            metavar="N",
            help=(
                "Random clients per committed batch (default: 100). Smaller "
                "batches show progress sooner and keep more if interrupted."
            ),
        )
        parser.add_argument(
            "--no-scenarios",
            action="store_true",
            help=(
                "Skip the scenario matrix, leaving only the random fill "
                "(the matrix is otherwise part of --full)."
            ),
        )
        parser.add_argument(
            "--stupid-dangerus",
            "--stupid-dangerous",
            dest="stupid_dangerous",
            action="store_true",
            help=(
                "Generate a huge dataset to test a very busy business. "
                "Implies --full. Slow, and makes the database large."
            ),
        )
        parser.add_argument(
            "--yes",
            action="store_true",
            help="Don't ask for confirmation (for --stupid-dangerus).",
        )
        parser.add_argument(
            "--seed",
            type=int,
            default=None,
            metavar="N",
            help=(
                "Seed the random generator for reproducible data "
                "(dates/relative times still follow today)."
            ),
        )
        parser.add_argument(
            "--list-scenarios",
            action="store_true",
            help="Print every scenario in the matrix and exit.",
        )

    def handle(self, *args, **options) -> None:
        """Command run handler"""

        if options["list_scenarios"]:
            self.stdout.write(scenario_catalogue())
            return

        stupid = options["stupid_dangerous"]
        full = options["full"] or stupid
        sizes = STUPID if stupid else NORMAL
        employees, clients, entries = (
            options[key] if options[key] is not None else sizes[key]
            for key in ("employees", "clients", "entries")
        )

        if full:
            if not settings.DEBUG:
                raise CommandError(
                    "Refusing to seed dev data: DEBUG is False. "
                    "--full/--stupid-dangerus are for development only."
                )

            if clients < 1:
                raise CommandError("--clients must be at least 1.")

            if stupid:
                self._confirm_stupid(
                    employees, clients, entries, options["yes"]
                )

            if options["seed"] is not None:
                random.seed(options["seed"])
                Faker.seed(options["seed"])

        seeder = Seeder(stdout=self.stdout)
        seeder.run_core()

        if full:
            seeder.run_dev(
                num_employees=employees,
                num_clients=clients,
                num_entries=entries,
                scenarios=not options["no_scenarios"],
                heavy=stupid,
                batch_size=options["batch_size"],
            )
            self.stdout.write(self.style.SUCCESS("\nDone."))
            return

        # Core-only run (what plain `seed` always did) - then show the user
        # what else is available rather than leaving them to guess.
        self.stdout.write(self.style.SUCCESS("\nDone (core data only)."))
        self.stdout.write(
            "\nThere's more: pass --full for a dev/demo dataset covering every UI state.\n"
        )
        self.stdout.write(
            format_reference(self.create_parser("manage.py", "seed"))
        )
        self.stdout.write("")
        self.stdout.write(scenario_catalogue())

    def _confirm_stupid(self, employees, clients, entries, assume_yes) -> None:
        """Asks before a huge seed; refuses to guess when non-interactive."""

        self.stdout.write(
            self.style.WARNING(
                "\n--stupid-dangerus will create roughly:\n"
                f"  {employees:,} employees, {clients:,} clients,\n"
                f"  ~{entries:,} time entries (+ terms, work orders, "
                "checklist items, timer segments,\n"
                "  purchases, billings, reports).\n"
                "This can take minutes and grow the database by hundreds "
                "of MB, and it appends to whatever is already there.\n"
            )
        )

        if assume_yes:
            return

        if not sys.stdin.isatty():
            raise CommandError("Non-interactive: pass --yes to confirm.")

        if input("Type 'yes' to continue: ").strip().lower() != "yes":
            raise CommandError("Aborted.")
