# Edit photos in PhotoC

Pix can open a photo in [PhotoC](https://github.com/egrissino/photoc) running on the server and show it in the browser, either inside Pix or in its own tab. Edits come back into Pix as new photos; the original is never changed.

## How it works

The optional `photoc` service is built from the PhotoC image (`docker/photoc.Dockerfile`) and adds a small session manager (`server/photoc_bridge.py`). For each editing session it starts its own Xvnc screen, openbox and `photoc <photo>`. The container has **no network at all** (`network_mode: none`): Xvnc listens on a Unix socket in the `photoc-run` volume, and the Pix server relays the browser's WebSocket to it after checking the login and that the session belongs to the user. Pix also serves the noVNC viewer straight from the PhotoC image, so it always matches the image's version.

- **Edit in PhotoC** (✎ in the photo viewer, owner only) copies the original into a session folder in the `photoc-sessions` volume and opens the editor at `/edit/<session>`.
- **Open in new tab** moves the editor into its own tab; **Show here** brings it back.
- **Done – import edits** closes PhotoC and adds every new JPEG, PNG, TIFF or WebP in the session folder to Pix as a new photo dated like the original. PSD files and the unchanged copy of the original are skipped. Closing PhotoC itself does the same.
- **Discard** closes PhotoC and throws the session folder away.
- A session nobody has viewed for 30 minutes is closed and its edits imported. At most two sessions run at once (`PHOTOC_MAX_SESSIONS` in the image).

All sessions share one container, so PhotoC's file dialog can see other users' open session folders. That's fine for a household; it isn't isolation between strangers.

## Setup

The service is in the `photoc` compose profile and is off by default. In `.env`:

```sh
COMPOSE_PROFILES=photoc
```

The image is always built from `ghcr.io/egrissino/photoc:latest`; local or development builds of PhotoC are not used. The server must be able to pull it (`docker login ghcr.io` while the package is private). Build with `--pull` so Docker fetches the newest `latest` instead of reusing a copy it already has:

```sh
docker-compose build --pull photoc
docker-compose up -d --build
```

The ✎ button appears once the `photoc` container has started.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| No ✎ button | `docker-compose ps photoc`; the button needs the container running. Reload the page. |
| "PhotoC is already open 2 times" | Finish or discard another session. |
| Black screen | Run `ghcr.io/egrissino/photoc:latest` on its own (`docker compose up` in the photoc repo, then `localhost:6080`) to see whether PhotoC draws there. |
