#!/bin/sh
# Cuts a release from the tip of the default branch, in CI: runs `cz bump` (the
# same as doing it locally), then pushes the release commit and the tag
# together. The tag push is what starts the publish pipeline.
#
# Run by the `version:release` job in .gitlab-ci.yml. Variables:
#   RELEASE_AS          patch | minor | major | an exact version such as 0.2.0 or
#                       0.2.0-alpha.1 (default: worked out from the commits
#                       since the last tag)
#   RELEASE_PRERELEASE  alpha | beta | rc | none. Default: stay on the channel
#                       the current version is on (0.1.0-alpha.16 -> alpha.17),
#                       or stable if it is on none. "none" graduates a
#                       pre-release to a stable version (-> 0.1.0). Ignored when
#                       RELEASE_AS is an exact version.
#   DRY_RUN             "true" shows the next version and changelog, pushes
#                       nothing
#   CI_DEFAULT_BRANCH   the branch to release from (default: main)
# The `origin` remote must already allow pushing (the job sets that up), and
# `cz` and `uv` must be installed (Commitizen's pre-bump hook runs `uv lock`).
set -eu

BRANCH=${CI_DEFAULT_BRANCH:-main}
RELEASE_AS=${RELEASE_AS:-}
RELEASE_PRERELEASE=${RELEASE_PRERELEASE:-}
DRY_RUN=${DRY_RUN:-false}

fail() {
  echo "Release stopped: $1" >&2
  exit 1
}

# What was typed into the job form goes into a command line, so only the known
# forms get through.
case "$RELEASE_AS" in
  "" | patch | minor | major) ;;
  *[!0-9a-z.-]*) fail "RELEASE_AS must be patch, minor, major or a version like 0.2.0" ;;
  [0-9]*.[0-9]*.[0-9]* | [0-9]*.[0-9]*.[0-9]*-alpha.[0-9]* | [0-9]*.[0-9]*.[0-9]*-beta.[0-9]* | [0-9]*.[0-9]*.[0-9]*-rc.[0-9]*) ;;
  *) fail "RELEASE_AS must be patch, minor, major or a version like 0.2.0 or 0.2.0-alpha.1" ;;
esac

case "$RELEASE_PRERELEASE" in
  "" | alpha | beta | rc | none) ;;
  *) fail "RELEASE_PRERELEASE must be alpha, beta, rc or none" ;;
esac

case "$DRY_RUN" in
  true | false) ;;
  *) fail "DRY_RUN must be true or false" ;;
esac

git config user.name "${RELEASE_GIT_NAME:-GitLab CI}"
git config user.email "${RELEASE_GIT_EMAIL:-gitlab-ci@${CI_SERVER_HOST:-localhost}}"

git fetch --quiet --tags origin "$BRANCH"

# Never release a stale checkout: the pipeline may be older than the branch.
if [ "$(git rev-parse HEAD)" != "$(git rev-parse "origin/$BRANCH")" ]; then
  fail "$BRANCH has moved since this pipeline started. Run the job from the newest pipeline on $BRANCH."
fi

if git log -1 --format=%s | grep -q '^bump:'; then
  fail "the latest commit is already a release commit."
fi

LAST_TAG=$(git describe --tags --abbrev=0 --match 'v[0-9]*' 2> /dev/null || true)
if [ -n "$LAST_TAG" ] && [ "$(git rev-list --count "$LAST_TAG..HEAD")" = "0" ]; then
  fail "nothing has changed since $LAST_TAG."
fi

CURRENT=$(cz version --project)
echo "Last release: ${LAST_TAG:-none} (project version $CURRENT)"

# Build the `cz bump` arguments. A bare `cz bump` on a pre-release version would
# graduate it to stable, so unless told otherwise stay on the current channel.
set -- --yes

if [ -n "$RELEASE_AS" ]; then
  case "$RELEASE_AS" in
    patch | minor | major)
      INCREMENT=$(printf '%s' "$RELEASE_AS" | tr '[:lower:]' '[:upper:]')
      set -- "$@" --increment "$INCREMENT"
      ;;
    *) set -- "$@" "$RELEASE_AS" ;;
  esac
fi

case "$RELEASE_AS" in
  patch | minor | major | "")
    CHANNEL=$RELEASE_PRERELEASE
    if [ -z "$CHANNEL" ]; then
      case "$CURRENT" in
        *-alpha.*) CHANNEL=alpha ;;
        *-beta.*) CHANNEL=beta ;;
        *-rc.*) CHANNEL=rc ;;
        *) CHANNEL=none ;;
      esac
    fi
    if [ "$CHANNEL" != "none" ]; then
      set -- "$@" --prerelease "$CHANNEL"
    fi
    echo "Pre-release channel: $CHANNEL"
    ;;
esac

if [ "$DRY_RUN" = "true" ]; then
  echo "=== DRY RUN: nothing will be committed, tagged or pushed. ==="
  echo "=== The lines below only describe what a real run would do. ==="
  cz bump --dry-run "$@"
  echo "=== DRY RUN finished: nothing was changed or pushed. ==="
  exit 0
fi

if ! cz bump "$@"; then
  fail "cz bump did not create a release (see above). If no commit since $LAST_TAG is a feat/fix, force one with RELEASE_AS."
fi

TAG=$(git describe --tags --abbrev=0 --exact-match HEAD) ||
  fail "the release did not create a tag."

echo "Created $TAG, pushing it with the release commit to $BRANCH."

# One atomic push: either the commit and the tag both land, or neither does.
git push --atomic origin "HEAD:refs/heads/$BRANCH" "refs/tags/$TAG"

echo "Released $TAG. The tag pipeline publishes the image."
