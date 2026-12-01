---
status: done
---

# A deployment procedure: wheels, releases and systemd units

## The problem

Production today is a git clone on the server, two terminals running `just web` and `just judge`,
and a `cocco.toml` inside the clone that gets edited after each pull. That means:

- **nothing survives a reboot or a crash**: nobody restarts the processes, and a closed terminal
  stops the site;
- **config lives in the checkout**, so every pull touches it and the deployment's settings sit
  next to code that is being replaced;
- the server needs **uv, node and a dev toolchain** to build a release, and the release it runs is
  whatever happened to be on disk when the pull ran, not a known artifact;
- **no rollback** beyond `git checkout` followed by rebuilding by hand;
- the database is the **development `compose.yaml` container**, with `trust` auth.

What we want: `just deploy <host>` on the laptop builds an artifact, ships it, migrates and
restarts, and nobody touches the server's config again. The two processes run as systemd units
under their own user. Logs go to journald.

## Decisions (from the interview)

- **Server**: Debian/Ubuntu with multi-user Nix. isolate is built and installed outside Nix
  (setuid, as `DESIGN.md` says). nginx already terminates TLS.
- **Artifact**: a **wheel** built on the laptop (`just build`, CSS included), installed into a
  venv on the server. The server has no checkout, no node and no `npm`.
- **Locked deps**: the wheel goes in with `--no-deps`, and its dependencies come from
  `uv export --frozen --no-dev` (with hashes). The server then runs exactly what `uv.lock` says,
  not whatever PyPI resolves on the day.
- **Deploy trigger**: a `just deploy <host>` recipe on the laptop, using rsync and ssh. The user
  already has **passwordless sudo**, so no sudoers rule is needed: the uploaded activation script
  runs under `sudo`.
- **Judge flake**: `github:Cecca/cocco/{rev}`, written once in the server's config. The repo is
  public, so nix needs no token. `just build` bakes the commit sha into the wheel, and the judge
  substitutes it for `{rev}`. The runtimes are then always built from the same commit as the code
  that runs, and the config file never changes between releases.
- **Releases**: kept side by side under `/opt/cocco/releases/<sha>/`. The units run
  `/opt/cocco/current/venv/bin/…`, and `current` is a symlink. Activating or rolling back flips
  the link. The last 5 releases are kept.
- **Migrations**: a **step of the deploy**, run by the activation script before the restart. No
  `ExecStartPre`, no migration unit. Both services already refuse to start on a stale schema, so a
  missed migration shows up as a unit that fails loudly.
- **User**: one system user, **`cocco`**, home `/var/lib/cocco`. It owns storage and gcroots and
  connects to Postgres by **peer auth** over the unix socket, so there is no database password.
- **Postgres**: moves from the docker container to **Debian's PostgreSQL**, with a one-time
  `pg_dump` / `pg_restore`.
- **Web bind**: `127.0.0.1:8000`, which is what `cocco-web` already does and what
  `trusted_proxies` defaults to. No code change.
- **Storage**: already outside the clone. Only its ownership changes (`chown -R cocco:cocco`).

## Target layout on the server

```
/etc/cocco/cocco.toml          root:cocco 0640   settings, written once (from cocco.example.toml)
/etc/cocco/secrets.env         root:cocco 0640   COCCO_SECRET_KEY, OAuth pairs (EnvironmentFile=)
/opt/cocco/python/             uv-managed CPython 3.13 (UV_PYTHON_INSTALL_DIR), root-owned
/opt/cocco/releases/<sha>/     one per deploy: venv/, the wheel, requirements.txt, deploy/
/opt/cocco/current -> releases/<sha>
/var/lib/cocco/                $HOME of `cocco`; nix's fetcher cache lands in ~/.cache/nix
/var/lib/cocco/gcroots/        [judge] gcroots
<existing storage root>        [storage] root, chowned to cocco
/etc/systemd/system/cocco-web.service, cocco-judge.service, cocco.target
/usr/local/bin/cocco-admin     run any cocco-* command as `cocco` with the right environment
```

The production `cocco.toml`, in the parts that differ from the example:

```toml
[database]
url = "postgresql+psycopg://cocco@/cocco?host=/var/run/postgresql"

[storage]
root = "/srv/cocco/storage"            # wherever it already is

[judge]
flake = "github:Cecca/cocco/{rev}"
gcroots = "/var/lib/cocco/gcroots"
concurrency = 4                        # shares the host with the web app; size to the CPU

[site]
proxy_headers = true

[log]
format = "json"
```

## Steps

### 1. `{rev}` in `[judge] flake`, and build info in the wheel

The one code change.

- `just build` writes **`cocco/_build_info.py`** before `uv build`: `REVISION = "<full sha>"`,
  plus `DIRTY = True/False` from `git status --porcelain`. The file is gitignored and listed under
  `[tool.hatch.build.targets.*] artifacts`, beside `styles.css`, for the same reason: hatchling
  respects `.gitignore`.
- `cocco/config.py` gets `resolve_flake_ref(flake: str) -> str`:
  - no `{rev}` in the string: returned unchanged, so `"."` and absolute paths behave exactly as
    they do now and dev is untouched;
  - `{rev}` present, and `_build_info` either missing (an editable `uv sync` install) or `DIRTY`:
    raise `ConfigError`. The message says the flake names `{rev}`, that only a wheel built by
    `just build` from a clean tree knows its revision, and to use `flake = "."` in a checkout;
  - otherwise substitute it with `str.replace("{rev}", REVISION)`, not `str.format`, so no other
    brace in a flake ref is ever interpreted.
- It is called in `judge.main()` where `FLAKE_REF = config.judge.flake` is assigned today, so it
  is **only the judge** that refuses. The web app never reads `flake`, and a web process must not
  fail to start over a judge setting. Log the resolved ref in the existing startup line.
- Tests (`cocco/test_config.py`): no placeholder passes through unchanged; a placeholder with build
  info is substituted; a placeholder without build info, or with a dirty build, is a
  `ConfigError`. Patch the module attribute the function looks up, following the repo's
  usual seam rule.
- `cocco.example.toml` `[judge] flake`: document `{rev}` as the recommended form for a wheel
  install, replacing the current "absolute path to a checkout" suggestion as the lead example.
- `.claude/rules/packaging-and-config.md`: one paragraph on `_build_info.py` and `{rev}`.

### 2. `just build` produces a deployable set

- After `uv build`, also write **`dist/requirements.txt`** with
  `uv export --frozen --no-dev --no-emit-project --format requirements-txt` (hashes included).
- The order is now `build-css` → write `_build_info.py` → `uv build` → export. Clear `dist/` first
  so the deploy recipe finds exactly one wheel.
- `just build` itself does **not** refuse a dirty tree (local builds are fine). The `DIRTY` flag
  is what keeps a dirty build from ever resolving `{rev}`, and step 4 refuses dirty trees before
  shipping.

### 3. `deploy/` in the repository

Everything the server needs ships with the release, so a unit-file change deploys like any other
change and is versioned with the code it starts.

```
deploy/
  cocco-web.service
  cocco-judge.service
  cocco.target
  cocco-activate          # run as root on the server by `just deploy`
  cocco-admin             # installed to /usr/local/bin
  bootstrap.md            # the one-time server setup (step 5), as a checklist
  nginx-cocco.conf        # reference snippet, not installed automatically
```

**`cocco.target`** groups the two units, so `systemctl restart cocco.target` restarts both:

```ini
[Unit]
Description=cocco judge (web + judge)
Wants=cocco-web.service cocco-judge.service

[Install]
WantedBy=multi-user.target
```

**`cocco-web.service`** (draft):

```ini
[Unit]
Description=cocco web app
After=network-online.target postgresql.service
Wants=network-online.target
Requires=postgresql.service
PartOf=cocco.target

[Service]
Type=simple
User=cocco
Group=cocco
WorkingDirectory=/var/lib/cocco
Environment=COCCO_CONFIG=/etc/cocco/cocco.toml
EnvironmentFile=/etc/cocco/secrets.env
ExecStart=/opt/cocco/current/venv/bin/cocco-web --host 127.0.0.1 --port 8000 --workers 2
Restart=on-failure
RestartSec=5

# Hardening: the web app only writes to storage.
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
ReadWritePaths=/srv/cocco/storage
ProtectKernelTunables=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes

[Install]
WantedBy=cocco.target
```

`--workers 2` needs `COCCO_SECRET_KEY` set; with it unset, each worker generates its own key and
they disagree about sessions. `cocco-activate` refuses to start the units when `secrets.env` has
no `COCCO_SECRET_KEY` line. `ReadWritePaths` names the storage root, and uploads also go through
temp files, so check where `Storage.save_stream` stages them; `PrivateTmp` covers `/tmp`.

**`cocco-judge.service`** (draft):

```ini
[Unit]
Description=cocco judge
After=network-online.target postgresql.service isolate.service nix-daemon.service
Wants=network-online.target
Requires=postgresql.service isolate.service
PartOf=cocco.target

[Service]
Type=simple
User=cocco
Group=cocco
WorkingDirectory=/var/lib/cocco
Environment=COCCO_CONFIG=/etc/cocco/cocco.toml
Environment=HOME=/var/lib/cocco
Environment=PATH=/usr/local/bin:/nix/var/nix/profiles/default/bin:/usr/bin:/bin
# The judge does not read the OAuth secrets. Leaving EnvironmentFile= out
# keeps them out of the judge's environment entirely.
ExecStart=/opt/cocco/current/venv/bin/cocco-judge
Restart=on-failure
RestartSec=5
# SIGTERM goes to the judge alone, so it can requeue in-flight runs
# (judge.py main / run_submission's cancellation path); whatever is
# left after TimeoutStopSec gets SIGKILL.
KillMode=mixed
TimeoutStopSec=60

[Install]
WantedBy=cocco.target
```

What the judge unit deliberately leaves out:
- **No `NoNewPrivileges`, `RestrictSUIDSGID` or `ProtectSystem=strict`.** isolate is setuid root,
  and `NoNewPrivileges` would make every `isolate --init` fail. The sandbox is isolate's job; the
  unit can't add much on top without breaking it. Comment this in the file, or someone will
  "harden" it later.
- **No `EnvironmentFile`.** `COMPILE_ENV` is empty by design, but the judge process has no use for
  the secrets, so it shouldn't hold them.
- `PATH` is set explicitly because the judge runs bare `isolate` and `nix`. The default systemd
  PATH has `/usr/local/bin` but not nix's profile.

**`cocco-activate <release-dir>`**, a bash script with `set -euo pipefail` that refuses unless
uid 0:

1. Read `<sha>` from the release's `_build_info` (or a `REVISION` file next to the wheel) and
   create `/opt/cocco/releases/<sha>/`. If it already exists, the deploy is a re-activation and
   the install step is skipped.
2. `uv venv --python 3.13 venv` (with `UV_PYTHON_INSTALL_DIR=/opt/cocco/python`), then
   `uv pip install --python venv/bin/python --require-hashes -r requirements.txt` and
   `uv pip install --python venv/bin/python --no-deps cocco-*.whl`. The release directory is
   root-owned and only readable by `cocco`.
3. **Pre-build the judge's runtimes for the new revision while the old judge still runs**:
   `sudo -u cocco -H nix build github:Cecca/cocco/<sha>#{python3,gcc,jdk} --no-link`. The new
   judge's prewarm then finds everything in the store, so the downtime does not include a JDK
   download. The runtime list should come from the new venv: a tiny
   `python -c 'from cocco.judge import load_languages; ...'` that prints the runtime names, so the
   script does not repeat `languages.toml`.
4. Install the unit files from the release's `deploy/` into `/etc/systemd/system/` and
   `cocco-admin` into `/usr/local/bin`. Run `systemctl daemon-reload` only if a unit changed
   (compare with `cmp`).
5. `systemctl stop cocco-judge cocco-web`. The judge requeues what it was running, and queued
   submissions wait in the table.
6. `sudo -u cocco env COCCO_CONFIG=/etc/cocco/cocco.toml releases/<sha>/venv/bin/cocco-migrate upgrade head`.
   It uses the **new** release's revisions, before the symlink moves. If it fails, the old
   release is restarted and the script exits non-zero. A partly applied migration is Alembic's
   problem (each revision is transactional on Postgres).
7. `ln -sfn releases/<sha> /opt/cocco/current.new && mv -T current.new current`, an atomic flip.
8. `systemctl start cocco.target`, then a **health check**: up to ~30 s for `curl -fsS
   http://127.0.0.1:8000/login`, and for `systemctl is-active cocco-judge`. On failure, print
   `journalctl -u cocco-web -u cocco-judge -n 50 --no-pager` and exit non-zero. **No automatic
   rollback**: the database has already migrated, and flipping the link back would start an old
   release that refuses the newer schema anyway. Rolling back is a decision for a person (see
   Rollback).
9. Prune releases beyond the newest 5, never `current` or the one just before it.

**`cocco-admin`**: `exec sudo -u cocco env COCCO_CONFIG=/etc/cocco/cocco.toml
/opt/cocco/current/venv/bin/"$@"`, so `cocco-admin cocco-migrate current` and
`cocco-admin cocco-migrate compress-storage` run as the right user against the right config.
This removes the need to remember the env dance.

### 4. `just deploy <host>`

```just
# Build, ship and activate a release on <host> (ssh alias)
deploy host:
    test -z "$(git status --porcelain)" || { echo "commit first: the judge builds runtimes from the pushed commit"; exit 1; }
    git fetch --quiet origin
    test -n "$(git branch -r --contains HEAD)" || { echo "push first: nix fetches github:Cecca/cocco/<sha>"; exit 1; }
    just build
    sha=$(git rev-parse HEAD); \
    rsync -a --delete dist/ deploy/ {{host}}:/tmp/cocco-release-$sha/ && \
    ssh -t {{host}} sudo bash /tmp/cocco-release-$sha/cocco-activate /tmp/cocco-release-$sha
```

(rsync places `dist/*` and `deploy/*` side by side in one directory. Use two rsync calls if that
gets confusing.) Both checks exist because of `{rev}`: an unpushed commit makes the judge's
`nix build` fail at startup on the server. Catching it on the laptop takes a second. `-t`
streams the activation output and the health check live.

Plus `just rollback <host> [sha]`, which runs
`ssh host sudo /opt/cocco/current/deploy/cocco-activate --rollback [sha]`: it flips to the
previous (or named) release and restarts, after printing `cocco-migrate current` for both
releases and refusing if the target's head is behind the database's. The message gives the
`cocco-admin cocco-migrate downgrade <rev>` command to run first, deliberately by hand.

### 5. One-time server bootstrap (`deploy/bootstrap.md`)

A checklist, not a script. It runs once per server, and each step has distro-specific failure
modes that a person should see.

1. **User and directories**: `useradd --system --home-dir /var/lib/cocco --create-home --shell
   /usr/sbin/nologin cocco`; `install -d -o root -g cocco -m 0750 /etc/cocco`;
   `install -d /opt/cocco/releases`; `install -d -o cocco -g cocco /var/lib/cocco/gcroots`.
2. **Nix**: confirm the multi-user daemon is running, `experimental-features = nix-command flakes`
   in `/etc/nix/nix.conf` (the judge calls `nix build` with no `--extra-experimental-features`),
   and that `cocco` is not excluded by `allowed-users`. Test it:
   `sudo -u cocco -H nix build github:Cecca/cocco#python3 --no-link`.
3. **isolate**: build v2.x from source and `make install` (setuid `/usr/local/bin/isolate`). On
   cgroup v2, enable the `isolate.service` it ships (`isolate-cg-keeper`), which the judge unit
   `Requires=`. Run `isolate-check-environment --execute` and `sudo -u cocco isolate --cg --init
   --box-id=0 && sudo -u cocco isolate --cleanup --box-id=0`. Check that isolate's config does not
   bind `/etc` into boxes (see `judge.md`).
4. **uv**: install the standalone binary to `/usr/local/bin/uv`. Python 3.13 is fetched by uv into
   `/opt/cocco/python`, because Debian 12 and Ubuntu 24.04 don't package 3.13.
5. **PostgreSQL**: the container is `postgres:17`. Install **17 from the PGDG apt repository**,
   since Debian/Ubuntu ship 15/16 and a v17 dump is not guaranteed to restore into an older
   server. `createuser cocco && createdb -O cocco cocco`. Peer auth on the local socket is the
   Debian default `pg_hba.conf`, so there is nothing to edit.
6. **Config and secrets**: `/etc/cocco/cocco.toml` from `cocco.example.toml` with the values above
   (copy over the settings from the clone's current `cocco.toml`). `/etc/cocco/secrets.env` with
   `COCCO_SECRET_KEY` (new, or the current one so sessions survive) and the OAuth pairs from the
   clone's `.env`. Both `root:cocco 0640`.
7. **journald retention**: `MaxRetentionSec=6month` in a `journald.conf.d` drop-in, as
   `cocco.example.toml` `[log]` already requires for GDPR, and the same retention for nginx's
   access log.
8. **nginx**: compare the existing site with `deploy/nginx-cocco.conf`: `proxy_pass
   http://127.0.0.1:8000`, the three `proxy_set_header` lines from `cocco.example.toml`
   `[site]`, a `client_max_body_size` that fits the largest test case upload, and a rate limit on
   `POST /auth/password` if password login is on.

### 6. Cutover from the current setup

One maintenance window, done once:

1. Bootstrap (step 5) alongside the running clone. Nothing conflicts until the port.
2. Run the first `just deploy` with the units installed but **not started**: an `--install-only`
   flag on `cocco-activate` that stops after step 4.
3. Stop the two terminal processes.
4. `docker compose exec db pg_dump -U postgres -Fc cocco > cocco.dump` (use whatever database the
   clone's `cocco.toml` names), then `sudo -u cocco pg_restore --no-owner --role=cocco -d cocco
   cocco.dump`. Compare `cocco-admin cocco-migrate current` with the old database's revision.
5. `chown -R cocco:cocco <storage root>`.
6. `systemctl enable --now cocco.target`, then the health check from step 3.8, then one real
   submission through the browser in each language.
7. Once it has run cleanly for a while: `docker compose down` (keep the volume until a backup of
   the new database exists), and delete the clone.

### 7. Documentation

- `README.md`: a short "Deploying" section pointing to `deploy/bootstrap.md` and `just deploy`.
- `.claude/rules/deployment.md` (paths `deploy/**`, `Justfile`): the release layout, why the judge
  unit is not hardened, `KillMode=mixed`, `{rev}`, that migrations belong to activation, and that
  rollback across a migration is a manual decision. Add it to the CLAUDE.md guide list.
- `CLAUDE.md` Commands: `just deploy <host>`, `just rollback <host>`, `cocco-admin …`.
- `cocco.example.toml`: replace the `systemctl restart cocco-web cocco-judge` comment in
  `[database]` with "`just deploy` does this", and point the `[judge]` comments at `{rev}`.
- `CHANGELOG.md` entry.

## Rollback

- **Code only** (no migration between the two releases): `just rollback <host>` flips the link
  and restarts, which takes seconds.
- **Across a migration**: `cocco-admin cocco-migrate downgrade <old head>` first, then
  `just rollback`. The script refuses otherwise and prints that command. Whether a downgrade is
  safe depends on the migration, which is why it stays manual.
- The judge's runtimes for the old release are still in the store if their gcroots were
  refreshed recently. If they've been collected, the old judge rebuilds them at prewarm, which is
  slow but correct.

## Verification

- `uv run pytest -m "not integration"` covers the `resolve_flake_ref` tests.
- `just build` on a clean tree: the wheel contains `cocco/_build_info.py` and
  `cocco/static/styles.css` (`unzip -l`), and `dist/requirements.txt` has hashes.
- Local dry run of the units: a throwaway Debian VM or `systemd-nspawn` container with Nix and
  isolate, running bootstrap followed by `just deploy`. Do this before the real server.
- On the server, after the cutover: `systemctl status cocco.target`; `journalctl -u cocco-judge`
  shows the resolved `github:Cecca/cocco/<sha>` and the prewarm; a submission goes `queued` →
  `running` → scored; `systemctl restart cocco-judge` mid-run requeues instead of stranding a
  `running` row; reboot the host and everything comes back by itself.
- A second deploy of a trivial commit: downtime is a few seconds (runtimes pre-built), and
  `/opt/cocco/releases` holds two entries.

## Risks and things to check on the server

- **isolate on cgroup v2** needs `isolate.service` running. Without it, every run fails with a
  cgroup error that looks like a judge bug.
- **`ProtectSystem=strict` on the web unit**: confirm every path the web app writes (storage,
  upload temp files) is in `ReadWritePaths`. A miss shows up as a 500 on upload, not at start.
- **nix as `cocco`**: the fetcher cache needs a writable `$HOME`, hence `HOME=/var/lib/cocco`.
  GitHub API rate limits on anonymous `github:` fetches only matter if deploys are very frequent.
- **The `postgres:17` dump** restoring into PGDG 17: check the extension list and owner mapping
  on the first restore.
- The **SIGTERM requeue** relies on `KillMode=mixed`. With the default `control-group`, isolate
  gets SIGTERM at the same moment as the judge, so the run ends as a crash before the judge can
  requeue it.

## Out of scope

- A NixOS module and packaging cocco itself in the flake (uv2nix).
- CI-driven deploys.
- Multiple judge hosts. The layout allows one: install only `cocco-judge.service` and point the
  database URL at the web host.
- Backups of the database and storage root. They're worth their own plan, and they need to exist
  before the docker volume is deleted.

## Implementation summary (2026-12-01)

Implemented in six commits, `86bcddd`..`d47f29d`. Nothing has run on a real server yet. The
local VM / `systemd-nspawn` dry run under Verification is still to do before the cutover.

| Step | Commit | What landed |
|---|---|---|
| 1 | `86bcddd` | `cocco/_build_info.py` (`REVISION`, `DIRTY`) written by `just build`, gitignored, in hatch `artifacts`; `config.resolve_flake_ref`, called only in `judge.main()` (a `ConfigError` exits 1); four tests in `test_config.py`; `cocco.example.toml` and `packaging-and-config.md` updated. |
| 2 | `e35eb0d` | `just build` clears `dist/`, then exports a hashed `dist/requirements.txt` after `uv build`. |
| 3 | `bcd42f7` | `deploy/`: the two units, `cocco.target`, `cocco-activate`, `cocco-admin`, `nginx-cocco.conf`; `just build` also writes `dist/REVISION`. |
| 4 | `16714b4` | `just deploy <host> [--install-only]` and `just rollback <host> [sha]`. |
| 5–6 | `28ecfcc` | `deploy/bootstrap.md` and `deploy/cutover.md` (the cutover got its own file, not a section of bootstrap). |
| 7 | `d47f29d` | `.claude/rules/deployment.md`, README "Deploying", CLAUDE.md commands and guide list, `cocco.example.toml` `[database]` comment, CHANGELOG. |

**Where the implementation differs from the plan above:**

- **The storage root is not hardcoded in `cocco-web.service`.** `cocco-activate` reads `[storage] root` with the
  release's own code and writes the drop-in `/etc/systemd/system/cocco-web.service.d/10-storage.conf`
  (`ReadWritePaths=`). It creates the root only if it is missing. `Storage.save_stream` stages no
  temp files: it gzips straight under the root. Starlette's spooled uploads go to `/tmp`, which `PrivateTmp` covers.
- **Upload layout.** `/tmp/cocco-release-<sha>/` holds `dist/*` (wheel, `requirements.txt`,
  `REVISION`) with `deploy/` as a subdirectory, from one rsync. `cocco-activate` reads the sha
  from `REVISION` and copies everything, `deploy/` included, into `releases/<sha>/`, so rollback runs
  the target-side `/opt/cocco/current/deploy/cocco-activate`.
- **Releases are built in place** with a `.complete` marker written last. An interrupted install is
  redone, and re-deploying an installed sha only touches it (mtime drives pruning).
- **`/opt/cocco/previous` symlink**, updated on every flip, is the default rollback target. Pruning
  keeps the newest 5, plus `current` and `previous`.
- **Runtime pre-build** reads `[judge] flake` from the config and substitutes `{rev}`, instead of
  hardcoding `github:Cecca/cocco/<sha>`. It skips when there is no `{rev}`, and takes the runtime
  names from `cocco.judge.load_languages()`. nix is called as `/nix/var/nix/profiles/default/bin/nix`
  because sudo's `secure_path` drops nix's profile (the bootstrap's nix check does the same).
- **Rollback check** compares the database's `cocco-migrate current` with the target's `heads` and
  refuses on any difference, assuming a single head as today. It prints
  `cocco-admin cocco-migrate downgrade <target head>`.
- **A plain deploy also runs `systemctl enable cocco.target`**, so a host deployed without the
  cutover still comes back after a reboot.
- **`--install-only`** skips the `COCCO_SECRET_KEY` check, and sets `current` only when none exists
  (so `cocco-admin` works during the cutover). The cutover therefore runs
  `cocco-admin cocco-migrate upgrade head` after the restore, because nothing else migrated.
- **The cutover dump** uses `docker compose exec -T db pg_dump -U postgres -Fc cocco-dev`
  (`compose.yaml`'s database is `cocco-dev`, not `cocco`), from the clone's directory.
- **nginx reference**: `client_max_body_size 300m` (a push is capped at 256 MB), and
  `limit_req` 5r/m with burst 5 on `location = /auth/password` only (not `/auth/password/register`).
- **Checked against the code:** `GET /login` is a 200 without a session (the health check URL). SIGTERM
  cancels `_serve`'s task, and `run_from_queue` (and the exercise jobs) requeue on
  `CancelledError`, so `KillMode=mixed` is what that path needs.

**Not verified here:** `shellcheck` was unavailable (`bash -n` and `systemd-analyze verify`
passed, apart from the expected missing paths). No real `just deploy`, rollback or cutover has been run.
