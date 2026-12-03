# Pix

A self-hosted photo and video library: a Python server plus a web UI written in plain HTML, CSS and JavaScript with no build step.

- **Server:** FastAPI + asyncpg + arq (Redis job queue). Images are processed with libvips, metadata is read with exiftool, and video is handled by ffmpeg. Smart search uses a CLIP model run with ONNX Runtime and stored in Postgres with pgvector.
- **Web UI:** static ES modules and CSS in `static/`, served by the same server. There is no Node, no npm and no bundler.
- **Single origin:** every page, script, style and image comes from the server itself. Every response carries `Content-Security-Policy: default-src 'self'`.
- **No outbound connections:** the server and worker refuse any network connection or DNS lookup except to their own Postgres and Redis (`server/egress.py`). The optional `phones` container, which copies photos from iPhones, may connect only to local-network and link-local addresses. The optional `icloud` container, which downloads iCloud Photos with icloudpd, is the only part that connects to the internet; it has no route to the database.

## Features

- Upload by button or drag-and-drop, with per-user duplicate detection (also checked in the browser before uploading, when the page is served over HTTPS or localhost)
- External libraries: import photos that already sit in a folder on the server (read-only), rescanned nightly. Missing files go offline into the trash and come back if the file reappears
- Storage template: optionally organize uploaded originals into date-based folders, e.g. `{{y}}/{{y}}-{{MM}}-{{dd}}/{{filename}}`
- EXIF metadata (date and timezone, camera, exposure, GPS), thumbnails and previews, and video transcoding to H.264 when the browser can't play the original
- Live Photos: the still and its motion clip are paired automatically (Apple content identifier, or same name and time); the clip plays from the viewer
- Timeline grouped by month and day with blurred placeholders while thumbnails load, a full-screen viewer, favorites, archive, and trash with automatic purge
- Albums shared with other users as editors or viewers
- Share links for an album or selected photos, with optional password, expiry, no-download and hidden-metadata settings, plus a QR code
- Search by file name and metadata, plus smart search by description ("dog on a beach")
- Admin: users and quotas, job status and reprocessing, settings, statistics
- Account: profile, password, API keys, signed-in devices
- iPhone backup without iCloud or an app: link the phone once over USB, then new photos are copied over Wi-Fi every hour ([docs/iphone-backup.md](docs/iphone-backup.md))
- Edit in PhotoC: open a photo in PhotoC on the server, shown in the browser through Pix; edits come back as new photos ([docs/photoc.md](docs/photoc.md))
- iCloud Photos download: copy a whole iCloud library once, and fill in photos that left a phone for iCloud before Pix copied them ([docs/icloud-download.md](docs/icloud-download.md))

## Run

Requirements: Docker, docker-compose, and a reverse proxy such as Nginx Proxy Manager running in Docker.

```sh
cp .env.example .env    # set PROXY_NETWORK to the proxy's Docker network (see `docker network ls`)
docker-compose up -d --build
```

The server container is named `pix-server` and joins the proxy's network without publishing any port on the host, so point the proxy host at `http://pix-server:80` with websocket support on. Open the site and create the admin account. Run `docker-compose up -d --build` again after updating the code.

Media is stored in the `media` volume and the database in the `pgdata` volume. Back up both.

### Configuration

Settings are read from the `.env` file next to `docker-compose.yml` (see `.env.example`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `PROXY_NETWORK` | none, required | Existing Docker network of the reverse proxy. `pix-server` joins it. |
| `DB_PASSWORD` | `pix` | Postgres password. The database is only reachable inside the compose network. |
| `EXTERNAL_LIBRARY_PATH` | `./external` | Host folder mounted read-only at `/external`. External libraries can only import from inside it. |

### Smart search model

Smart search needs the CLIP model in `models/`, which is mounted read-only into the containers. Everything else works without it. Fetching it is a one-time download of about 600 MB from Hugging Face, and the only step that contacts the internet; the running app never does. On an offline host, copy an existing `models/` folder instead.

```sh
python3 -m venv .venv
.venv/bin/pip install huggingface_hub
.venv/bin/python scripts/fetch_models.py
docker-compose restart server worker
```

For HTTPS on the LAN with a private certificate authority, see [docs/lan-https-setup.md](docs/lan-https-setup.md).

To back up an iPhone over USB and Wi-Fi without an app, see [docs/iphone-backup.md](docs/iphone-backup.md). To back up with the iPhone app instead, build it in [ios/](ios/README.md). To download iCloud Photos directly, see [docs/icloud-download.md](docs/icloud-download.md); to bring them in through a Mac instead, see [docs/icloud-sync-setup.md](docs/icloud-sync-setup.md).

## Layout

```
docker-compose.yml    server, worker, phone bridge, usbmuxd, iCloud bridge, PhotoC (optional), Postgres (pgvector) and Valkey
Dockerfile            image for the server and worker
docker/               PhotoC image with the session manager
requirements.txt      Python dependencies
server/               server package
  api/                  HTTP routes (auth, assets, timeline, albums, shared links, search, admin, ...)
  media/                exiftool metadata, libvips thumbnails, ffmpeg video
  ml/clip.py            CLIP image/text encoder (ONNX Runtime)
  migrations/           SQL migrations, applied in order at startup
  jobs.py, worker.py    background jobs (arq)
  egress.py             outbound-connection guard
  phone_bridge.py       iPhone USB/Wi-Fi access, run as the `phones` container
  phone_backup.py       phone backup jobs and gap detection
  icloud_bridge.py      iCloud sign-in and downloads (icloudpd), run as the `icloud` container
  icloud_sync.py        iCloud download jobs
  photoc_bridge.py      PhotoC session manager, run in the `photoc` container
  photoc_sessions.py    importing PhotoC edits
  storage_template.py   date-based folder layout for originals
  security.py           CSP and security headers
static/               web UI (index.html, css/, js/)
scripts/              smart-search model download, iPhone Wi-Fi test tool
docs/                 setup guides
ios/                  iPhone backup app (Swift, see ios/README.md)
models/               CLIP model files
```

## License

See `LICENSE`.
