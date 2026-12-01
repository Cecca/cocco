---
paths:
  - "deploy/**"
  - "Justfile"
---

# Deployment (`deploy/`, `just deploy`)

**A release is a wheel, not a checkout.** `just build` clears `dist/` and writes the wheel, `requirements.txt` (`uv export --frozen --no-dev`, hashed) and `REVISION` (the full sha). `just deploy <host>` refuses a dirty tree or a commit no remote branch contains, then rsyncs `dist/` to `/tmp/cocco-release-<sha>/` with `deploy/` as a **subdirectory** of it, and runs `deploy/cocco-activate` there under `sudo` (the directory is removed on success). The server has no checkout, node or npm.

**Layout on the server.** `/opt/cocco/releases/<sha>/` (venv, wheel, `REVISION`, its own `deploy/`), `/opt/cocco/current` and `/opt/cocco/previous` symlinks (flipped atomically with `mv -T`), config in `/etc/cocco/cocco.toml` and secrets in `/etc/cocco/secrets.env`, the system user `cocco` with home `/var/lib/cocco`. A release is usable only once it has a **`.complete` marker**, written last: an interrupted install is redone, and rollback refuses a release without one. The newest 5 are kept, never `current` or `previous`. `cocco-admin <cmd>` runs any `cocco-*` command as `cocco` against that config.

**`cocco-activate`** installs the release, pre-builds the judge's runtimes for it while the old judge still runs, installs units, stops, **migrates**, flips `current`, starts `cocco.target`, health-checks `/login` and the judge. `--install-only` stops after the units are installed (nothing stopped, migrated or started; used for the first deploy, `just deploy <host> --install-only`). `--rollback [sha]` flips to `previous` or the named release.

**Migrations belong to activation, with the new release's code and before the link moves. No `ExecStartPre`, no migration unit.** Both services already refuse a stale schema, so a missed migration is a unit that fails loudly. A failed migration restarts the old release.

**Rollback across a migration is a manual decision.** There is no automatic rollback: the database has already moved, and an old release refuses a newer schema. `--rollback` compares `cocco-migrate current` with the target's `heads` and, if they differ, refuses and prints `cocco-admin cocco-migrate downgrade <rev>` to run by hand first. Whether a downgrade is safe depends on the migration.

**`{rev}` and `_build_info`.** `[judge] flake = "github:Cecca/cocco/{rev}"` is substituted by the judge (only the judge; the web app never reads it) from `cocco/_build_info.py`, which `just build` writes (gitignored, shipped in the wheel). A wheel built from a dirty tree, or an editable install, refuses `{rev}`. Hence the deploy checks: nix fetches the sha from GitHub, so an unpushed commit would fail at the judge's startup.

**The web unit's `ReadWritePaths` is not in the unit file.** `cocco-activate` reads `[storage] root` with the release's own code and writes `cocco-web.service.d/10-storage.conf` (creating the root if missing, since `ProtectSystem=strict` refuses a unit whose path doesn't exist). Don't hardcode a path in `cocco-web.service`. Uploads' temp files go to `/tmp`, private to the unit.

**The judge unit is deliberately not hardened.** isolate is setuid root: `NoNewPrivileges` makes every `isolate --init` fail, and the unit can't add to the sandbox without breaking it. The comment in the file is there so nobody "hardens" it. It also has no `EnvironmentFile`: the judge has no use for the secrets. Its `PATH` is explicit because it runs bare `isolate` and `nix`.

**`KillMode=mixed` is what makes the SIGTERM requeue work.** SIGTERM goes to the judge alone, which cancels and requeues its in-flight runs; with the default `control-group`, isolate is killed at the same moment and the run is recorded as a crash. `TimeoutStopSec=60` bounds it.

**sudo's `secure_path` leaves nix's profile out**, so anything run through `sudo` (`cocco-activate`, the bootstrap check) calls `/nix/var/nix/profiles/default/bin/nix` by full path. The judge unit sets `PATH` itself.
