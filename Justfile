set shell := ["bash", "-euo", "pipefail", "-c"]

set dotenv-load

log_dir := ".logs"

# Which configuration file both processes read: the database, the storage root
# and the development shortcuts all come out of it, so this one variable is
# what makes the web app and the judge agree. `cocco.dev.toml` is in git and
# bypasses authentication, so `just web` needs no Google credentials.
#
# To run against your own settings - the real sign-in flow, another database -
# write a `cocco.toml`, which is gitignored, and start with
#   COCCO_CONFIG=cocco.toml just web
export COCCO_CONFIG := env_var_or_default("COCCO_CONFIG", "cocco.dev.toml")

# Start the development database
start-dev-db:
    docker compose up -d

# Stop the development database
stop-dev-db:
    docker compose down

# Start the web worker
web:
    uv run cocco-web

# Start the judge worker
judge:
    uv run cocco-judge

# Bring the database up to the schema this checkout expects
migrate:
    uv run cocco-migrate upgrade head

# Write a new revision by diffing cocco/model.py against the dev database
#
# Two recipes rather than one `migrate *args`, because just's own parsing makes
# leading `--` flags awkward to pass through. Anything else - `current`,
# `history`, `downgrade` - is `uv run cocco-migrate ...` directly, which works
# because COCCO_CONFIG is exported at the top of this file.
migration message:
    uv run cocco-migrate revision --autogenerate -m "{{message}}"

# Build the stylesheet from assets/styles.css into the package
build-css:
    npm run build:css

# Build the deployable set into dist/: the wheel, the sdist, requirements.txt and REVISION
#
# `dist/` is cleared first so exactly one wheel is left in it. `requirements.txt`
# is the locked, hashed, non-dev dependency set (without cocco itself), exported
# from uv.lock so a server can `pip install --require-hashes -r` it, then the wheel.
# A dirty tree is not refused; the wheel records it in `DIRTY`.
#
# The stylesheet first, and not as a convenience: `cocco/static/styles.css` is
# gitignored, so it exists only once tailwind has written it, and a wheel built
# without it is one that installs and serves an unstyled site.
#
# `cocco/_build_info.py` is written between the two: the commit the wheel was
# built from, and whether the tree had uncommitted changes. `[judge] flake`'s
# `{rev}` reads it. It is gitignored, so writing it does not make the tree dirty.
build: build-css
    rm -rf dist
    printf 'REVISION = "%s"\nDIRTY = %s\n' "$(git rev-parse HEAD)" "$(test -n "$(git status --porcelain)" && echo True || echo False)" > cocco/_build_info.py
    uv build
    git rev-parse HEAD > dist/REVISION
    uv export --frozen --no-dev --no-emit-project --format requirements-txt -o dist/requirements.txt

# Refuses a dirty tree and a commit no remote branch contains: the judge builds
# its language runtimes from `github:.../cocco/<sha>` (`{rev}`), so a sha the
# server cannot fetch would fail `nix build` at the judge's startup. Catching it
# here takes a second. The first deploy of a host is `just deploy <host> --install-only`.
#
# `dist/` (wheel, requirements.txt, REVISION) lands at the top of the upload
# directory and `deploy/` beside it as a subdirectory, which is the layout
# `cocco-activate` expects. The upload directory is removed once activation
# succeeds; after a failure it stays on the host for debugging. `-t` streams the
# activation output and the health check live.
#
# Build, ship and activate a release on <host> (an ssh alias)
deploy host *flags:
    #!/usr/bin/env bash
    set -euo pipefail
    test -z "$(git status --porcelain)" || { echo "commit first: the judge builds runtimes from the pushed commit"; exit 1; }
    git fetch --quiet origin
    test -n "$(git branch -r --contains HEAD)" || { echo "push first: nix fetches github:Cecca/cocco/<sha>"; exit 1; }
    just build
    sha=$(git rev-parse HEAD)
    dir=/tmp/cocco-release-$sha
    rsync -a --delete dist/ deploy {{host}}:$dir/
    ssh -t {{host}} sudo bash $dir/deploy/cocco-activate {{flags}} $dir
    ssh {{host}} rm -rf $dir

# Code only: it does not touch the database, and `cocco-activate` refuses unless
# the database is at the target's head (see `.claude/rules/deployment.md`).
#
# Flip <host> back to the previous release, or to the release <sha>, and restart
rollback host sha="":
    ssh -t {{host}} sudo /opt/cocco/current/deploy/cocco-activate --rollback {{sha}}
