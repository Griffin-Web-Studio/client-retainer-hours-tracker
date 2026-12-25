# Contributing to RetainerTracker

This guide is for anyone working on the codebase itself. For product
features, configuration, and how to run the app, see
[README.md](README.md) first.

## Development environment

### Devcontainer (recommended)

Open the repo in the provided devcontainer - it installs `uv`, syncs Python
dependencies (including dev extras), installs `pnpm` packages, installs the
pre-commit hooks, and generates `.env` / `settings.ini` automatically via
`.devcontainer/post_create.sh`.

### Manual setup

```bash
pipx install uv
uv sync --all-extras          # installs the [dev] optional-dependencies group too
source .venv/bin/activate

corepack enable
pnpm install

./scripts/setup_settings.sh   # settings.ini, .env, pre-commit hooks, migrate
```

Then set `SECRET_KEY` in `.env` (see README) and run `pnpm build` at least
once before starting the server.

### Testing the Docker build locally

`docker-compose.yml` pulls the published image (see
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)) - it doesn't build from source.
To build and run your local checkout in Docker instead (e.g. to test a
`Dockerfile` change before pushing), use `docker-compose.local.yml`, an
identical copy except `image:` is swapped back for `build: .`:

```bash
docker compose -f docker-compose.local.yml build
docker compose -f docker-compose.local.yml up -d
```

## Project structure

```
core/               Django project config: settings, urls, wsgi/asgi,
                     app_settings.py (settings.ini/.env loader), auth backends
tracker/             The one Django app. Models, views (one class per file
                     under tracker/views/), forms, business logic
                     (hours.py), OIDC backend, templates, template tags
database/
  factories/          factory_boy factories, used by seeders and (eventually) tests
  seeders/            CoreSeeder (required data) / DevSeeder (fake demo data: scenario matrix + random fill),
                     orchestrated by Seeder
static/
  src/                Tailwind v4 source (global.css) - not served directly
  build/              compiled output (`pnpm build`) - gitignored
```

`tracker/views/__init__.py` re-exports every view class so
`tracker/urls.py` can do `views.SomeView.as_view()` without per-view import
lines.

## Coding conventions

- **Formatting**: [Black](https://black.readthedocs.io/), enforced by
  pre-commit. Line length 80 (see `[tool.black]` in `pyproject.toml`).
  Migrations are excluded from formatting.
- **Docstrings**: every class, function, and method gets a Google-style
  docstring - a one-line summary, then `Args:`/`Returns:` (or `Attributes:`
  for dataclasses/plain data containers), with real type-annotated
  descriptions. No exceptions for "obvious" one-liners or private helpers.
- **Python version**: this project targets Python 3.14+. Notably, Black will
  reformat parenthesized multi-exception `except` clauses into PEP 758's
  bare form - `except (TypeError, ValueError):` becomes
  `except TypeError, ValueError:`. This is _not_ the old Python 2
  `except Type, var:` binding syntax; it's real, intentional tuple-of-types
  matching on this toolchain. Don't "fix" it back to parentheses.
- **Imports**: the devcontainer ships the isort VS Code extension for
  stdlib/third-party/local grouping, but it's editor-assisted only - there's
  no isort pre-commit hook or CI check, so import order isn't gated.

## Database changes

```bash
python manage.py makemigrations tracker
python manage.py migrate
```

Review generated migrations before committing - squash or rename them if
the auto-generated name doesn't clearly describe the change.

Seeders live in `database/seeders/`. `CoreSeeder` must stay idempotent and
safe to run in any environment (it's what `manage.py seed` runs by default).
`DevSeeder` is fake-data-only and must keep its `DEBUG=False` guard.

When you add a model, field or UI state, add it to the scenario matrix in
`database/seeders/scenario_seeder.py` (a `@scenario(...)` method, or a row in
`TERM_CASES` for a single-term state) so every state stays testable. Build data
through `SeedKit` (`database/seeders/kit.py`) - term health and work order status
are derived, so it creates data in consistent states the way the real views do.

## Frontend / CSS

Tailwind v4 source lives in `static/src/global.css`; compiled output goes to
`static/build/css/final.css` (gitignored, regenerated via `pnpm build`).
Brand colors and custom utilities (blob animation, dynamic-class safelist
for template-filter-generated classes) are defined there under `@theme` /
`@layer utilities`.

```bash
pnpm dev      # watch mode while developing templates
pnpm build    # one-off build, also required before collectstatic in prod
```

There's no JS bundler wired up yet (`ts:build`/`ts:watch` in `package.json`
are placeholders) - this is a server-rendered app with no client-side
framework.

## Testing

The working way to run tests today is Django's built-in runner:

```bash
python manage.py test
python manage.py test tracker.tests_some_module   # a single module
```

`pytest-django` and `pytest-cov` are listed as dev dependencies for future
use, but there's no `pytest.ini` / `DJANGO_SETTINGS_MODULE` wiring yet, so
`pytest` won't discover Django tests out of the box until that's set up -
stick to `manage.py test` in the meantime.

`tracker/tests.py` is currently a stub. When adding tests, prefer the
`factory_boy` factories in `database/factories/` over constructing model
instances by hand - they already encode sensible defaults (e.g.
`ClientTermFactory` defaults to an active term starting ~6 months ago).

## Pre-commit hooks

Installed automatically by `scripts/setup_settings.sh` (or manually via
`pre-commit install && pre-commit install --hook-type commit-msg`). They run:

- `check-yaml`, `end-of-file-fixer`, `trailing-whitespace`
- `black`
- `commitlint` - enforces the commit message convention below

## Commit messages

Commits must follow
[Conventional Commits](https://www.conventionalcommits.org/), enforced by
the `commitlint` pre-commit hook:

```
<type>(<scope>): <short summary>
```

`type` is one of `feat`, `fix`, `refactor`, `chore`, `docs`, `test`, `style`,
`perf`, `ci`, `build`. `scope` is typically a file or feature area. Examples
from this repo's history:

```
feat(tracker/hours): add retainer hours calculation engine
fix(tracker/templates): associate form labels with their controls
refactor(urls): add login required to dashboard
```

Prefer small, focused commits - one logical change per commit - over large
mixed-concern ones. It makes review and `git bisect` far easier.

## Submitting changes

This project is hosted on GitLab (`gitlab.griffin-studio.dev`). Push a
branch and open a merge request; `.gitlab-ci.yml` runs `test` and a
validate-only Docker `build` (Docker-in-Docker, never pushed) on every MR and push to
`main`. Nothing gets published from a regular push - see "Releasing" below
for that.

## Releasing (maintainers)

Versioning is handled by [Commitizen](https://commitizen-tools.github.io/commitizen/)
(`[tool.commitizen]` in `pyproject.toml`), driven entirely by the
Conventional Commits history since the last tag - nobody manually decides
the next version number.

```bash
cz bump --dry-run   # preview: computed version + generated changelog entry
cz bump             # bumps pyproject.toml's version, updates CHANGELOG.md,
                     # commits, and tags (tag_format = "v$version")
git push && git push --tags
```

While the version is a pre-release (`0.1.0-alpha.N`), add `--prerelease alpha`
(`cz bump --prerelease alpha`): a bare `cz bump` graduates it to a stable
`0.1.0`. The CI job below does this for you.

### Releasing from GitLab (no local checkout)

Open the pipeline of the newest commit on `main` and press play on
**`version:release`** (stage `version`; it waits for `test` to pass). It runs
`scripts/ci-release.sh`: the same as `cz bump` plus a push. It commits
`bump: version X -> Y` (the version, `CHANGELOG.md` and `uv.lock` together),
tags it, and pushes both to `main` in one atomic push. The tag then runs
`test` -> `publish` -> `release`, exactly as a locally pushed tag does.

Click the job's **name** (not the play icon) to get the Inputs form (GitLab
18.10+), then set the release type. For an alpha release, set
`release_prerelease` = `alpha`. Each input maps to a variable the script reads;
the same variables, set through "Run with variables" or the API, override the
inputs and are the only way to give an exact version:

- `release_as` / `RELEASE_AS` = `patch`, `minor`, `major` or an exact version such as `0.2.0`
  or `0.2.0-alpha.1` (default: from the commits since the last tag). Note that
  while on `0.1.0-alpha.N`, `minor` still gives `alpha.N+1`: that pre-release
  already is the pending minor.
- `release_prerelease` / `RELEASE_PRERELEASE` = `alpha`, `beta`, `rc` or `none` (default: stay on the
  current channel, so `0.1.0-alpha.16` becomes `0.1.0-alpha.17`). `none`
  graduates a pre-release to stable (`0.1.0`), so use it deliberately.
- `dry_run` / `DRY_RUN` = `true` to see the next version and changelog, with nothing changed
  or pushed.

The job refuses to run if `main` has moved since the pipeline started (use the
newest pipeline), if the last commit is already a release, or if nothing has
changed since the last tag. It doesn't appear on release commits.

Only people who can push to `main` can run the job.

#### Setting up `RELEASE_PUSH_TOKEN` (once, and again when it expires)

The job pushes with a **project access token**. It is not a deploy token (those
cannot push code) and not a deploy key (that is an SSH key; the job pushes over
HTTPS).

1. **Settings > Access tokens > Add new token**. Name it `release-bot`, set an
   expiry date (GitLab requires one, so note it somewhere and renew the token
   before then), role **Maintainer**, scope **`write_repository`** only.
2. Copy the token straight away: GitLab shows it once.
3. **Settings > CI/CD > Variables > Add variable**: key `RELEASE_PUSH_TOKEN`,
   the token as the value, **Masked** and **Protected**. Protected variables
   are only passed to protected branches and tags, so `main` and the `v*` tags
   must be protected.
4. **Settings > Repository**: under Protected branches, the token's bot user
   must be allowed to push to `main`; under Protected tags, to create `v*`. A
   Maintainer bot is covered when those rules say "Maintainers".

If the job fails with a 401/403 on the push, the token has expired or lacks one
of those permissions. Never paste the token into chat or commit it.

Pushing the tag is what actually ships anything - `.gitlab-ci.yml`'s
`publish`/`release` stages only trigger on a `vX.Y.Z` tag: Docker-in-Docker builds and
pushes `:<tag>` + `:latest` to the Container Registry, then a GitLab Release
is created.

The bump level itself is Commitizen's built-in convention, not something
`pyproject.toml` configures: any `feat:` since the last tag → MINOR,
`fix:`/`perf:`/`refactor:` only → PATCH, a `BREAKING CHANGE:` footer (or
`!` after the type) → MAJOR. `docs:`/`chore:`/`style:`/`test:`/`ci:`/
`build:` commits don't trigger a bump on their own. `change_type_map` in
`pyproject.toml` is unrelated to bump level - it only relabels changelog
section headings (e.g. `fix` → "Bug Fixes").

On a repo with no tags yet at all, `cz bump` will interactively ask "Is
this the first tag created?" - answer yes, or pass `--yes` to skip the
prompt entirely (non-interactive, e.g. from a script).
