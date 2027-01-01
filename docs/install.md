# Installing AlphaBridge on a server

AlphaBridge ships as two container images on GHCR, for `linux/amd64` and `linux/arm64`:

| Image | What it does |
|---|---|
| `ghcr.io/andyg-0/alphabridge-backend` | API, planning engines, scheduler, database migrations |
| `ghcr.io/andyg-0/alphabridge-frontend` | nginx serving the web UI and proxying `/api` to the backend |

Run them with Podman (recommended) or Docker, using compose or systemd Quadlet units. The installer script handles either.

## Requirements
- Linux on x86-64 or arm64. macOS and Windows work through Podman Desktop or Docker Desktop.
- One of:
  - Podman 4.8 or newer with `podman compose`, a compose provider such as `podman-compose`.
  - Podman 5.0 or newer for Quadlet units with health-gated startup.
  - Docker 24 or newer with the compose v2 plugin.
- About 2 GB of disk for the images, plus your data. 1 GB of RAM is enough for one household.
- Outbound HTTPS to the market-data providers (Yahoo, FRED), SEC EDGAR, and any LLM provider you configure.

## Release channels

| Channel | Image tags | Who it is for |
|---|---|---|
| **stable** (default) | `stable`, `latest`, `vX.Y.Z` | Everyone. An edge build promoted to a tagged release with release notes, not rebuilt. |
| **edge** | `edge`, `sha-<12 hex of the commit>` | Testing what is next. Built from every commit on `main` that passes CI. |

Edge builds pass the full test suite, but they may carry database migrations that no stable release has shipped yet. Moving from edge back to stable can therefore need a restore (see [Rolling back](#rolling-back)). Pin `vX.Y.Z` if you want upgrades to happen only when you choose.

The running version, channel and commit are shown in **Settings → About this install** and at `GET /api/health`.

> Until the first stable release is published, install with `--channel edge`.

## Option 1: installer script

```sh
curl -fsSL https://github.com/AndyG-0/alphabridge/releases/latest/download/install.sh -o install.sh
less install.sh                      # read it first; it is short
sh install.sh                        # compose; or: sh install.sh --quadlet
```

The script does the following:
1. Picks Podman, or Docker if Podman is missing.
2. Downloads the release's `compose.yaml`, `env.example` and Quadlet units, and checks them against `SHA256SUMS`.
3. Creates `.env` with random `ACCESS_TOKEN` and `APP_SECRET` values (mode 600).
4. Starts the stack and waits for `/api/health` to answer.

It installs to `/opt/alphabridge` as root and to `~/alphabridge` otherwise.

Useful options:

| Option | Effect |
|---|---|
| `--channel edge` | Follow edge instead of stable. |
| `--version 0.3.1` | Pin a release, for example to roll back. |
| `--quadlet` | Run under systemd instead of compose (Podman only). |
| `--port 8088`, `--bind 127.0.0.1` | Where the UI is published. Use `127.0.0.1` behind a reverse proxy on the same host. |
| `--dir PATH` | Install directory. |
| `--yes` | Never prompt. Set `EDGAR_IDENTITY="Name email"` in the environment to fill it in. |
| `--no-pull` | Use images that are already on the host, for air-gapped installs. |
| `--uninstall [--purge]` | Remove AlphaBridge. `--purge` also deletes the data volume and `.env`. |

**Re-run the script to upgrade.** A re-run keeps your `.env`, channel, port and compose-or-Quadlet choice.

**Back up `.env` right after installing.** `APP_SECRET` encrypts the API keys you enter in Settings and the encrypted backups. Without it, neither can be read.

## Option 2: compose by hand

```sh
mkdir -p ~/alphabridge && cd ~/alphabridge
base=https://github.com/AndyG-0/alphabridge/releases/latest/download
curl -fsSLO $base/compose.yaml && curl -fsSL $base/env.example -o .env && chmod 600 .env
# Edit .env:
#   ACCESS_TOKEN and APP_SECRET: generate each with `openssl rand -base64 48`; the backend refuses placeholders
#   EDGAR_IDENTITY: "Your Name you@example.com"
#   ALPHABRIDGE_VERSION: optional; stable (default), edge, or vX.Y.Z
docker compose up -d --wait          # or: podman compose up -d
```

Open `http://<server>:8088`, then enter `ACCESS_TOKEN` in Settings.

Compose settings you can put in `.env`:

| Variable | Default | Meaning |
|---|---|---|
| `ALPHABRIDGE_VERSION` | `stable` | Image tag. |
| `FRONTEND_PORT`, `ALPHABRIDGE_BIND` | `8088`, `0.0.0.0` | Where the UI is published. |
| `ALPHABRIDGE_IMAGE_PREFIX` | `ghcr.io/andyg-0/alphabridge` | Use a mirror or your own builds. |

The data lives in the named volume `alphabridge_alphabridge-data`, mounted at `/data`, and is owned by uid 10001. To use a host directory instead, replace the volume line with:
- Docker: `./data:/data`, after running `sudo chown -R 10001:10001 data`.
- Podman: `./data:/data:U,Z`.

### Optional profiles
- **Postgres:**
  - Add `POSTGRES_PASSWORD=...` and `DATABASE_URL=postgresql+psycopg://alphabridge:<same password>@postgres/alphabridge` to `.env`.
  - Start with `docker compose --profile postgres up -d`. The backend restarts until Postgres is ready.
  - Back up with `docker compose exec postgres pg_dump -U alphabridge alphabridge > alphabridge.sql`.
- **MCP server:** `docker compose --profile mcp up -d` serves the read-only MCP tools at `http://127.0.0.1:5002/mcp` (header `Authorization: Bearer <ACCESS_TOKEN>`). It is bound to localhost; reach it from elsewhere through SSH or your reverse proxy.

With Docker, you can set `COMPOSE_PROFILES=postgres,mcp` in `.env` instead of passing `--profile`.

## Option 3: Podman Quadlet (systemd) by hand

```sh
curl -fsSL https://github.com/AndyG-0/alphabridge/releases/latest/download/quadlet.tar.gz | tar -xz
mkdir -p ~/.config/containers/systemd             # rootful: /etc/containers/systemd
cp quadlet/* ~/.config/containers/systemd/
# In alphabridge-backend.container, set EnvironmentFile=/absolute/path/to/.env (create it as in option 2).
# Edit Image= in both .container files to change the channel.
systemctl --user daemon-reload
systemctl --user start alphabridge-frontend       # also starts the backend, network and volume
sudo loginctl enable-linger "$USER"               # rootless: keep running after you log out
systemctl --user enable --now podman-auto-update.timer   # optional: daily pull of the tag, rolls back if unhealthy
```

- Logs: `journalctl --user -u alphabridge-backend`.
- The units start at boot through `WantedBy=default.target`, so there is no `systemctl enable` step.
- The backend reports ready only once migrations have run and `/api/health` answers (`Notify=healthy`).

## Reverse proxy and TLS
Publish the UI on localhost (`--bind 127.0.0.1`, or `ALPHABRIDGE_BIND=127.0.0.1`) and let your proxy terminate TLS. A minimal Caddy config:

```
planner.example.com {
    reverse_proxy 127.0.0.1:8088
}
```

Raise your proxy's upload limit to 25 MB for statement uploads, and its read timeout to 180 s for long AI deep dives.

The bundled nginx records the address of whoever connected to it. Behind a proxy that address is the proxy itself, so the failed-login lockout (`AUTH_MAX_FAILURES` per `AUTH_WINDOW_SECONDS`) counts every client together.

Don't expose AlphaBridge to the internet without TLS. Prefer a VPN, such as Tailscale or WireGuard, over a public hostname.

## Backups
Two things matter: **`.env`** and the **data volume**.

- **Automatic before upgrades:** whenever a new image has migrations to apply, the backend first writes a SQLite copy to `/data/backups/pre-upgrade/` and keeps the newest 5.
- **On demand:**
  - compose: `docker compose exec backend python -m scripts.start backup` writes to `/data/backups/`.
  - Quadlet: `podman exec alphabridge-backend python -m scripts.start backup`.
- **Nightly encrypted export, off the box:** set `BACKUP_DEST` to `local`, `webdav` or `s3` in `.env` (see the README). For `local`, put `BACKUP_PATH` under `/data` (for example `/data/exports`) or mount another volume.
- **Whole volume:** `podman volume export alphabridge-data > alphabridge-data.tar`. Under compose the volume is `alphabridge_alphabridge-data`.

## Upgrading
- **Installer:** re-run it.
- **Compose:** `docker compose pull && docker compose up -d`.
- **Quadlet:** `podman auto-update`, or `systemctl --user restart alphabridge-backend alphabridge-frontend` after a `podman pull`.

On start, the backend checks its secrets, makes the pre-upgrade backup if migrations are due, migrates, and only then serves. Read the [release notes](https://github.com/AndyG-0/alphabridge/releases) first. A release with a "⚠ Breaking changes" section says what to change.

## Rolling back
Pin the previous version, with `sh install.sh --version X.Y.Z` or `ALPHABRIDGE_VERSION=vX.Y.Z` in `.env`, and start it.

If the newer version had migrated the database, the older image refuses to start. It reports that the database is newer than the image, so it won't half-run on a schema it doesn't understand. In that case, restore the pre-upgrade copy taken before the upgrade:

```sh
docker compose stop backend
docker compose run --rm backend backup                    # keep a copy of the current state too
docker compose run --rm --entrypoint ls backend /data/backups/pre-upgrade
docker compose run --rm backend restore /data/backups/pre-upgrade/<file>.db --force
docker compose up -d
```

Anything entered after the upgrade is lost with the restore. Export it first (Settings → Export) if it matters.

## Verifying images
Every published image carries an SBOM and SLSA provenance, stored with the image on GHCR:

```sh
docker buildx imagetools inspect ghcr.io/andyg-0/alphabridge-backend:stable --format '{{ json .Provenance }}'
docker buildx imagetools inspect ghcr.io/andyg-0/alphabridge-backend:stable --format '{{ json .SBOM }}'
```

Releases from before the switch to promoted edge builds (`v0.1.0`) also have a GitHub attestation
(`gh attestation verify oci://ghcr.io/andyg-0/alphabridge-backend:0.1.0 --owner AndyG-0`). That image tag has no `v`
prefix (`0.1.0`, not `v0.1.0`); `install.sh --version 0.1.0` handles this automatically.

## Moving from a source checkout
If you ran the root `docker-compose.yml` before the `/data` change, your database sits in `./data` and `.env` still says `DATABASE_URL=sqlite:////app/data/alphabridge.db`. Change it to `sqlite:////data/alphabridge.db`, or delete the line. The backend refuses the old path and tells you this.

To move onto the published images, either:
- keep the bind mount: in `deploy/compose.yaml`, use `./data:/data` and follow the ownership note above; or
- copy the database into the named volume while the stack is stopped.

## Uninstalling
- **Installer:** `sh install.sh --uninstall` keeps the data volume and `.env`. Add `--purge` to delete them.
- **By hand:**
  - compose: `docker compose down`, and add `-v` to delete the data.
  - Quadlet: remove the four unit files, then run `systemctl --user daemon-reload`.
