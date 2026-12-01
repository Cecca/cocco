# Cutover from the clone to systemd

A one-time maintenance window for moving production from a git clone (`just web` and `just
judge` in terminals, Postgres in the `compose.yaml` container) to the systemd deployment. Do it
once, after [`bootstrap.md`](bootstrap.md) is complete. Nothing in the old setup is modified
except the storage ownership (step 5), so going back is cheap (see the last section).

Names used below, from `compose.yaml`: service `db`, image `postgres:17`, user `postgres`,
database `cocco-dev` unless the clone's `cocco.toml` (or `PGDATABASE`) names another one. Use
whatever the clone actually runs against.

## Before the window

1. **Bootstrap is done**, alongside the running clone. Nothing conflicts until port 8000 and
   the database, so the clone keeps serving meanwhile. `/etc/cocco/secrets.env` holds the
   **existing** `COCCO_SECRET_KEY` (not a new one), so sessions survive the move.
2. **Install the units without starting them**, from the laptop (clean tree, commit pushed):

   ```
   just deploy <host> --install-only
   ```

   This builds the release, installs the units and `/usr/local/bin/cocco-admin`, and sets
   `current` only if none exists. It starts nothing, migrates nothing.

## The window

3. **Stop the two terminal processes** (`just web`, `just judge`). Leave the container running.
4. **Dump and restore** on the server, from the clone's directory (where `compose.yaml` is). `-T` matters: without it a TTY is allocated and corrupts
   the binary output.

   ```
   docker compose exec -T db pg_dump -U postgres -Fc cocco-dev > cocco.dump
   sudo -u cocco pg_restore --no-owner --role=cocco -d cocco cocco.dump
   ```

   Run `pg_restore` from a directory `cocco` can read, or pipe the file in. Then check that
   both sides are at the same revision:

   ```
   docker compose exec -T db psql -U postgres -d cocco-dev -c 'select version_num from alembic_version'
   cocco-admin cocco-migrate current
   ```

   They must match. Also look at the `pg_restore` output for errors about extensions or
   owners. Then bring the restored database up to the installed release: `--install-only`
   migrated nothing, and the clone may be behind the commit you deployed (both services refuse
   to start on a stale schema). It is a no-op when already at head:

   ```
   cocco-admin cocco-migrate upgrade head
   ```
5. **Hand storage to `cocco`**: `sudo chown -R cocco:cocco <storage root>` (`[storage] root`
   in `/etc/cocco/cocco.toml`). Note the old owner first (`stat -c %U:%G <storage root>`), you
   need it for rollback.
6. **Start and check**:

   ```
   sudo systemctl enable --now cocco.target
   curl -fsS http://127.0.0.1:8000/login
   systemctl is-active cocco-judge
   journalctl -u cocco-judge -n 50 --no-pager
   ```

   The journal should show the resolved `github:Cecca/cocco/<sha>` flake and the runtime
   prewarm. Then, through the browser, make **one real submission per language** and watch it
   go `queued`, `running`, scored.

From here the next ordinary `just deploy <host>` does everything itself: it installs, migrates,
restarts and health-checks.

## Later

7. After it has run cleanly for a while, and **once a backup of the new database exists**:
   `docker compose down` (without `-v`, so the volume stays until you are sure), then delete
   the clone. `cocco.dump` holds every user's data: delete it too.

## If it goes wrong

Stop `cocco.target` (`sudo systemctl disable --now cocco.target`), give storage back with
`sudo chown -R <old user>:<old group> <storage root>`, make sure the container is up
(`docker compose up -d`), and restart `just web` and `just judge` in the clone. The container
was never written to, so the old setup is exactly as you left it. Writes made through the new
deployment after the restore are not in the old database.
