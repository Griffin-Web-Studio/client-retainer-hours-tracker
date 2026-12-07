<picture>
  <source media="(prefers-color-scheme: dark)" srcset="static/images/dark-icon.svg">
  <source media="(prefers-color-scheme: light)" srcset="static/images/light-icon.svg">
  <img align="right" width="200" alt="RetainerTracker project icon" src="static/images/light-icon.svg">
</picture>

> [!NOTE]
> GitHub users - this project is maintained over [on GitLab](https://gitlab.com/griffin-web-studio/garage/client-retainer-hours-tracker).

# RetainerTracker

Internal tool for tracking client retainer hours, time entries, and overage
billing.

Clients are put on a support retainer with a monthly hour allocation. Employees
log time against the client's current term; the app tracks usage in real
time, flags clients running low or over their allocation, and handles term
renewal (converting unused hours to development time, or migrating them
forward) and overage billing.

Looking to work on the codebase itself rather than just run the app? See
[CONTRIBUTING.md](CONTRIBUTING.md).

## Stack

- **Django 6**: server-rendered templates, class-based views
- **SQLite**: single-file database, no server needed
- **mozilla-django-oidc**: OIDC + PKCE authentication (IdP)
- **Tailwind CSS v4** via `pnpm`: one package, no framework
- **Whitenoise**: static file serving in production
- **uv** - Python dependency management

## Quick start

### Using the devcontainer (recommended)

Opening this repo in the provided devcontainer (VS Code / any
`devcontainers`-compatible tool) runs the full bootstrap automatically:
installs `uv`, syncs Python dependencies, installs `pnpm` packages, installs
the pre-commit hooks, and generates `.env` / `settings.ini` from their
`.example` templates.

The devcontainer bootstrap already runs `manage.py migrate`, which - on
first run - also generates a random `SECRET_KEY` and writes it into `.env`
for you (see `core/utils/env.py`). Nothing to do there manually.

After the container finishes building:

```bash
# Build the CSS (one-time; use `pnpm dev` in a separate terminal while developing)
pnpm build

# Seed core data (an admin account)
python manage.py seed

# Run
python manage.py runserver
```

### Manual setup

```bash
# 1. Python environment
pipx install uv
uv sync --all-extras
source .venv/bin/activate

# 2. Secrets and business config (both gitignored except the .example files)
./scripts/setup_settings.sh
# Copies settings.example.ini -> settings.ini and .env.example -> .env,
# installs the pre-commit hooks, and runs migrations - which, on first run,
# also generates a random SECRET_KEY and writes it into .env for you.

# 3. CSS (requires Node + pnpm)
corepack enable          # ships with Node 16.9+
pnpm install
pnpm build                # compiles static/build/css/final.css

# During development, watch mode in a separate terminal:
pnpm dev

# 4. Seed core data (an admin account) - add --full for fake demo data
python manage.py seed

# 5. Run
python manage.py runserver
```

Default admin login (Django admin only): `admin@example.com` / `changeme123`

- see [Authentication](#authentication---idp-oidc--pkce) below for why
  this is admin-only.

## Configuration

### `.env` - secrets and environment (gitignored, never committed)

| Variable             | Required | Description                                                                                                        |
| -------------------- | :------: | ------------------------------------------------------------------------------------------------------------------ |
| `SECRET_KEY`         |   yes    | Django secret key - auto-generated into `.env` on first run if still set to the placeholder `your-secret-key-here` |
| `DEBUG`              |          | `True` in dev, `False` in prod (default: `False`)                                                                  |
| `ALLOWED_HOSTS`      |          | Comma-separated hostnames (default: `localhost,127.0.0.1`)                                                         |
| `STATIC_URL`         |          | Static file URL prefix (default: `static/`)                                                                        |
| `DEFAULT_FROM_EMAIL` |          | From-address for outgoing email (default: `local@localhost`)                                                       |

`DB_NAME` also ships in `.env.example` but isn't currently read anywhere -
the SQLite filename is fixed. Don't rely on it.

### `settings.ini` - business logic (committed, open-source friendly)

```ini
[branding]
APP_NAME = RetainerTracker        # shown in UI and browser title

[hours]
TERM_MONTHS = 12                  # contract term length
DEV_CONVERSION_RATIO = 2.0        # 1 dev hour costs this many support hours
MAX_MIGRATE_HOURS = 6             # max support hours migratable without conversion
LOW_HOURS_THRESHOLD = 75          # % used at which "low" warning appears

[auth]
OIDC_ALLOWED_DOMAINS =            # comma-separated; blank = any authenticated user
```

All `[hours]` values feed directly into `tracker/hours.py` via the
`HoursConfig` dataclass (resolved through `core.app_settings.AppConfig`) - no
other files need touching if you change these.

## Authentication - IdP OIDC + PKCE

1. In IdP, create a **Web** application:
   - Authentication method: **PKCE** (no client secret needed for a public
     client)
   - Allowed redirect URI: `https://yourdomain.com/oidc/callback/`
     (exact match required - scheme, host, port, and trailing slash all
     matter; this is the single most common setup mistake)

   "Sign out" in this app only ends the local Django session - it does not
   currently perform an RP-initiated logout at IdP, so a post-logout
   redirect URI isn't needed yet. (`mozilla-django-oidc` does expose its own
   `/oidc/logout/` view that would use one, but nothing in the app links to
   it today.)

2. Fill in the `OIDC_*` variables under `[auth]` in `settings.ini`:

   ```ini
   [auth]
   OIDC_ALLOWED_DOMAINS = yourcompany.io, contractor.com
   OIDC_CLIENT_ID = <from IdP>
   OIDC_CLIENT_SECRET =              ; leave blank for a PKCE-only public client
   OIDC_ISSUER = https://your-org.IdP.cloud
   OIDC_LABEL = IdP Name              ; shown on the "Sign in with ..." button
   ```

   OIDC is enabled automatically as soon as `OIDC_ISSUER` is non-blank - no
   separate feature flag.

3. Restart - the login page will show the "Sign in with `{OIDC_LABEL}`"
   button.

Users are auto-provisioned on first login if their email domain is listed in
`OIDC_ALLOWED_DOMAINS` (blank = any authenticated domain is accepted, not
recommended for production). The provisioned account has no Django password
and can only authenticate via OIDC.

**The very first employee ever created in the system** - counting however
it happened, not just OIDC - **is automatically promoted to admin**
(`role=ADMIN`, `is_staff`, `is_superuser`) the moment they log in via OIDC.
This means:

- If you go straight to OIDC without ever running `python manage.py seed`,
  the first person to sign in becomes an admin automatically - a fresh
  deployment never gets stuck with zero admins.
- If you already ran `seed` (which creates the `admin@example.com`
  account), that account is the first employee, so this auto-promotion
  won't re-trigger for the first OIDC login - you already have an admin.

### Granting admin access later

```bash
python manage.py elevate_admin                          # lists employees, prompts for a choice
python manage.py elevate_admin --email someone@yourcompany.io   # skip the prompt
```

Sets `role=ADMIN`, `is_staff=True`, and `is_superuser=True` on the chosen
employee - the same flags the first-user auto-promotion above sets. Useful
any time you need to promote someone who wasn't first through the door.

### Local fallback

Django admin (`/admin/`) uses standard username/password, but only
**superusers** can log in this way - see
`core/backends/SuperuserOnlyModelBackend.py`. Everyone else must use OIDC.
The seeded `admin@example.com` account is intended for initial setup only -
change its password immediately or restrict access to the admin URL at the
web server level.

## Business logic

### `tracker/hours.py` - pure calculation, no Django dependency

`HoursConfig` is a plain dataclass. You can exercise the hours logic without
a Django process, given an explicit config:

```python
from tracker.hours import HoursConfig, calculate_term_hours

cfg = HoursConfig(term_months=12, dev_conversion_ratio=2.0)
summary = calculate_term_hours(term, entries, config=cfg)
```

### Active term

- Client accrues `monthly_hours` support hours per calendar month (current
  partial month included).
- Migrated support hours from a previous term are an opening balance on top.
- Development hours (from a previous term's conversion) are a separate pool.

### Term renewal - two options

| Option              | What happens                                                   |
| ------------------- | -------------------------------------------------------------- |
| **Convert to dev**  | remaining support ÷ `dev_conversion_ratio` = development hours |
| **Migrate support** | up to `max_migrate_hours` carry forward; excess is forfeited   |

### Overage billing

Overages are computed in real time on the client detail page. Use the
"Record Billing" form to mark hours as invoiced. Unbilled = computed overage

- total billed.

## Pagination

Every list is paginated, with state kept in the URL query string (so pages are
bookmarkable and survive reloads and the back button):

| Param | Meaning |
| --- | --- |
| `page` | Page number (junk or `< 1` means 1; past the end means the last page) |
| `per_page` | Page size: presets 5, 10, 25, 50, 100, or any custom value 1-500 (e.g. `4`, `125`) |

Pages with several lists give each its own prefix so they page independently:
`entries_page` / `entries_per_page` (also `historical_`, `billings_`,
`purchases_`, `reports_` on a retainer, `retainers_` on a client, `clients_` on
the dashboard). Example: `/clients/3/retainers/7/?entries_per_page=100&billings_page=2`.

The work order checklist is intentionally not paginated (it holds live timers).
For a new list: `paginate(request, queryset_or_list, prefix)` in the view
(order it deterministically, with `pk` as a tiebreaker) and `{% pagination pg %}`
in the template - see `tracker/pagination.py`.

## Seeding data

```bash
python manage.py seed                      # core data only - creates the admin account,
                                           # then prints every option and scenario
python manage.py seed --full               # + dev dataset (see below)
python manage.py seed --full --seed 42     # same, reproducible
python manage.py seed --full --employees 5 --clients 10 --entries 50
python manage.py seed --stupid-dangerus    # huge dataset to stress a busy business
python manage.py seed --list-scenarios     # catalogue of the UI-state matrix
```

`--full` builds two layers:

1. **Scenario matrix** - one clearly named client (`[UI] ...`) per state a
   page can be in, so you can eyeball every layout branch: term health
   (new / healthy / low edge cases / exactly 100% / overage unbilled, partly
   billed, fully billed, credit), dev allowance and dev overage, migrated and
   converted carryover, purchased buffers (untouched, drawn, exhausted,
   historical), expired terms awaiting renewal (with and without unresolved
   purchases), multi-term histories, entries predating the first term,
   inactive clients/retainers, empty states, extreme text (long names, markup,
   unicode), reports, and work orders in every status with timers running,
   paused, at the support cap and at the daily dev cap. Run
   `--list-scenarios` for the full list. Re-running skips it if the `[UI]`
   clients already exist.
2. **Random fill** (`--employees/--clients/--entries`) - plausible clients in
   a realistic mix of states.

`--stupid-dangerus` is `--full` at volume (40 employees, 2,000 clients,
400,000 entries plus terms, work orders, items, timer segments, purchases and
billings). It asks for confirmation (or pass `--yes`), takes a while, and grows
the database by a lot. Explicit `--clients/--entries/--employees` override its
defaults. The random fill commits in batches (`--batch-size`, default 100
clients) so you see progress and an interrupted run keeps what's done.

Seeded logins all use the password `password`: the generated admin and
employees, plus `ui.olivia@`, `ui.dana@` (already at today's dev-hours cap),
`ui.tom@` and `ui.ivan@` (deactivated), all at `@example.com`. The matrix
leaves a running timer on the core admin account (it blocks starting another
until stopped) - stop it from the "Timer: running, yours" work order.

Both `--full` and `--stupid-dangerus` refuse to run when `DEBUG=False` - dev/demo only.

## Production

Runs with gunicorn behind nginx via Docker Compose - see
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) for the full guide (build/run,
config, TLS, database backups).

Without Docker, the same idea applies manually: `pnpm build` +
`python manage.py collectstatic`, run `gunicorn core.wsgi:application`
behind a reverse proxy, and set `DEBUG=False` / a real `ALLOWED_HOSTS` /
`SECRET_KEY` in `.env`.
