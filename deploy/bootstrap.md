# Bootstrapping a server

A one-time checklist for a Debian/Ubuntu host: run it once, in order, as root (or with `sudo`).
After it, every release is `just deploy <host>` from the laptop, and nobody edits the server's
config again. It is a checklist and not a script because each step has distro-specific failure
modes that a person should see.

What you end up with:

```
/etc/cocco/cocco.toml          root:cocco 0640   settings, written once
/etc/cocco/secrets.env         root:cocco 0640   COCCO_SECRET_KEY, OAuth pairs
/opt/cocco/                    root 0755
/opt/cocco/python/             uv-managed CPython 3.13 (created on first deploy)
/opt/cocco/releases/<sha>/     one per deploy (created by cocco-activate)
/opt/cocco/current             symlink to the active release
/var/lib/cocco/                $HOME of `cocco`, owned by cocco; nix's cache lands in ~/.cache/nix
/var/lib/cocco/gcroots/        [judge] gcroots
<[storage] root>               owned by cocco
```

## 1. User and directories

```sh
useradd --system --home-dir /var/lib/cocco --create-home --shell /usr/sbin/nologin cocco
install -d -o root -g cocco -m 0750 /etc/cocco
install -d -o root -g root -m 0755 /opt/cocco
install -d -o cocco -g cocco -m 0750 /var/lib/cocco/gcroots
chown cocco:cocco /var/lib/cocco
```

`cocco-activate` creates `/opt/cocco/releases` (0750 root:cocco) itself, and the storage root
too if it is missing. An existing storage root must belong to `cocco`: `chown -R cocco:cocco
<root>`.

## 2. Nix

The judge builds language runtimes with `nix build` and passes no `--extra-experimental-features`.

- The multi-user daemon is running: `systemctl status nix-daemon`.
- `/etc/nix/nix.conf` has `experimental-features = nix-command flakes`.
- `cocco` is allowed to use the daemon: if `allowed-users` is set, it must include `cocco` (or
  `*`).

Test it as the service user (the repo is public, so no token is needed):

```sh
sudo -u cocco -H /nix/var/nix/profiles/default/bin/nix build github:Cecca/cocco#python3 --no-link
```

(The full path because sudo's `secure_path` leaves nix's profile out; `cocco-activate` calls it
the same way, and the judge unit sets its own `PATH`.)

## 3. isolate

isolate is built and installed **outside Nix** because it must be setuid root (`DESIGN.md`). Build
v2.x from <https://github.com/ioi/isolate> and install it:

```sh
apt install build-essential libcap-dev libsystemd-dev pkg-config asciidoc-base
git clone https://github.com/ioi/isolate && cd isolate
make && make install          # /usr/local/bin/isolate, setuid root; config in /usr/local/etc/isolate
```

- On cgroup v2 the judge needs `isolate.service` (`isolate-cg-keeper`) running, and the judge
  unit `Requires=` it. Without it every run fails with a cgroup error that looks like a judge
  bug: `systemctl enable --now isolate.service`.
- Check the host: `isolate-check-environment --execute`.
- Check that `cocco` can make and remove a box:
  `sudo -u cocco isolate --cg --init --box-id=0 && sudo -u cocco isolate --cleanup --box-id=0`.
- Read isolate's config (`/usr/local/etc/isolate`): it must **not** bind `/etc` into boxes. The
  judge's compile environment is empty by design, but a box that sees `/etc` lets a
  `#include "/etc/passwd"` read the host. The default config does not.

## 4. uv

Install the standalone binary to `/usr/local/bin/uv` (<https://docs.astral.sh/uv/>), e.g.

```sh
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
```

Debian 12 and Ubuntu 24.04 don't package Python 3.13. `cocco-activate` sets
`UV_PYTHON_INSTALL_DIR=/opt/cocco/python`, so uv fetches it there on the first deploy and
nothing needs pre-fetching. To check that the host can download it first:

```sh
UV_PYTHON_INSTALL_DIR=/opt/cocco/python uv python install 3.13
```

## 5. PostgreSQL

Install **17 from the PGDG apt repository** (<https://www.postgresql.org/download/linux/>):
Debian/Ubuntu ship 15/16, and a dump from the old `postgres:17` container is not guaranteed to
restore into an older server. Then:

```sh
sudo -u postgres createuser cocco
sudo -u postgres createdb -O cocco cocco
```

Peer auth on the unix socket is the default `pg_hba.conf`, so there is nothing to edit and no
database password: the `cocco` system user connects as the `cocco` role.

## 6. Config and secrets

`/etc/cocco/cocco.toml`: start from `cocco.example.toml` and set what differs (carry the rest over
from the clone's current `cocco.toml`):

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

`[storage] root` **must be set before the first deploy**: `cocco-activate` reads it to write the
web unit's `ReadWritePaths` drop-in (`cocco-web.service.d/10-storage.conf`), and the web unit's
sandbox allows writes nowhere else. `{rev}` is replaced by the commit the wheel was built from,
so this file never changes between releases.

`/etc/cocco/secrets.env` is an `EnvironmentFile=`: `KEY=value` lines, no `export`, no quotes
needed. Only the web unit reads it.

```sh
COCCO_SECRET_KEY=<output of: python3 -c 'import secrets; print(secrets.token_urlsafe(48))'>
COCCO_GOOGLE_CLIENT_ID=...
COCCO_GOOGLE_CLIENT_SECRET=...
COCCO_GITHUB_CLIENT_ID=...
COCCO_GITHUB_CLIENT_SECRET=...
```

`COCCO_SECRET_KEY` is required: with two web workers an unset key means each worker signs
sessions with its own, and `cocco-activate` refuses to start without the line. Reuse the current
one if sessions should survive the move. The OAuth pairs are optional per provider, but both
halves of a pair are needed (half a pair is ignored with a warning). Copy them from the clone's
`.env`.

```sh
chown root:cocco /etc/cocco/cocco.toml /etc/cocco/secrets.env
chmod 0640 /etc/cocco/cocco.toml /etc/cocco/secrets.env
```

## 7. journald retention

The logs hold client addresses and email addresses (personal data); `cocco.example.toml` `[log]`
sets the period at six months, and cocco cannot enforce it. journald does, for the whole
journal of the host:

```sh
install -d /etc/systemd/journald.conf.d
printf '[Journal]\nMaxRetentionSec=6month\n' > /etc/systemd/journald.conf.d/cocco.conf
systemctl restart systemd-journald
```

nginx's access log carries the same addresses: give it the same retention (logrotate `daily`,
`rotate 183`, `maxage 183`).

## 8. nginx

nginx already terminates TLS. Compare the existing site with `deploy/nginx-cocco.conf` and take
what is missing:

- `proxy_pass http://127.0.0.1:8000` and the three `proxy_set_header` lines (`Host`,
  `X-Forwarded-For $proxy_add_x_forwarded_for`, `X-Forwarded-Proto`), which `[site]
  proxy_headers = true` believes;
- `client_max_body_size` above the largest upload (300m covers a `cocco push`);
- a rate limit on `POST /auth/password` if password login is on.

Then `nginx -t && systemctl reload nginx`.

## Then deploy

- **A brand-new server**: you are done. From the laptop, with the commit pushed and the tree
  clean, run `just deploy <host>`. It installs the release, builds the runtimes, migrates and
  starts `cocco.target`.
- **Moving an existing clone + docker setup**: do not deploy yet. Follow `deploy/cutover.md`
  (database dump and restore, storage ownership, the maintenance window).

## Verify

```sh
systemctl status cocco.target
systemctl is-enabled cocco.target             # enabled: it comes back after a reboot
journalctl -u cocco-judge -n 50 --no-pager    # the resolved github:Cecca/cocco/<sha> and the prewarm
curl -fsS http://127.0.0.1:8000/login >/dev/null && echo web ok
cocco-admin cocco-migrate current
```

Then submit one solution in **each language** through the browser: each should go `queued` →
`running` → scored. A failure on one language only usually means its runtime (nix) or isolate
(cgroups, box permissions), and the judge's journal says which.
