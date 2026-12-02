# iCloud Photos → Pix via a MacBook

The MacBook keeps a full-resolution copy of an iCloud Photos library, exports it to a plain folder every hour, and pushes that folder to the server with rsync over SSH. Pix imports the folder as an **external library**. The Pix server never connects to Apple or to the Mac; the Mac only pushes files in.

```
iCloud ──(Apple's Photos app)──► MacBook ──osxphotos export──► ~/PixExport
                                              └──rsync over SSH──► server:/srv/pix/external/<name>
                                                                      └─(read-only)─► Pix library scan
```

The steps below set up one person, called `alex`. For each additional iCloud account, see **3a** (one macOS user, server folder and Pix library per Apple ID).

> **Status:** the server-side steps match how Pix works today. The macOS steps were written from tool documentation and have **not** been run on a Mac yet. Run them one at a time, do the manual first run in 2.5 before scheduling anything, and check the output of each step.

---

## 0. Before you start

- **Disk space.** The MacBook holds the whole library twice: once in Photos (with Download Originals) and once in the export folder. Check sizes in iCloud settings and with `df -h` on the Mac. If the internal disk is too small, put the export folder on an external drive and change `EXPORT_DIR` in 2.6.
- **Broken screen.** You need a display once, to sign in and approve permission prompts. Connect an external monitor (most MacBook Pros drive one with the lid open). After step 2.1 you can manage the Mac over SSH and Screen Sharing.
- **Advanced Data Protection.** If it's on for the Apple ID, this setup still works: the Mac is a trusted device and Photos syncs normally.

---

## 1. Server (Linux, running Pix with docker-compose)

### 1.1 Folder for imported libraries

```sh
sudo mkdir -p /srv/pix/external
```

In the Pix folder, point `.env` at it and restart:

```sh
if grep -q '^EXTERNAL_LIBRARY_PATH=' .env; then
  sed -i 's#^EXTERNAL_LIBRARY_PATH=.*#EXTERNAL_LIBRARY_PATH=/srv/pix/external#' .env
else
  echo 'EXTERNAL_LIBRARY_PATH=/srv/pix/external' >> .env
fi
docker-compose up -d
```

The containers see this folder read-only as `/external`.

### 1.2 Per-person target folder and a sync-only account

```sh
NAME=alex
sudo adduser --disabled-password --gecos "" pixsync 2>/dev/null || true
sudo mkdir -p /srv/pix/external/$NAME
sudo chown pixsync:pixsync /srv/pix/external/$NAME
sudo chmod 755 /srv/pix/external/$NAME
sudo -u pixsync mkdir -p /home/pixsync/.ssh
sudo -u pixsync chmod 700 /home/pixsync/.ssh
command -v rrsync || ls /usr/bin/rrsync
```

The last command should print a path. If it doesn't, install rsync (`sudo apt install rsync`): `rrsync` ships with it on Ubuntu.

### 1.3 Authorize the MacBook's key (after step 2.3)

Paste the public key printed on the Mac in step 2.3 into this command. `rrsync` limits that key to rsync into this one folder, and `restrict` turns off shells, port forwarding and so on.

```sh
NAME=alex
KEY='ssh-ed25519 AAAA... pix-sync-alex'
echo "command=\"/usr/bin/rrsync /srv/pix/external/$NAME\",restrict $KEY" \
  | sudo -u pixsync tee -a /home/pixsync/.ssh/authorized_keys >/dev/null
sudo chmod 600 /home/pixsync/.ssh/authorized_keys
```

Each key line can reach only one folder, so every person gets their own key.

---

## 2. MacBook

### 2.1 Power, remote access, auto-login

In Terminal:

```sh
sudo pmset -a sleep 0 disksleep 0 displaysleep 1 powernap 0
sudo pmset -a autorestart 1
sudo systemsetup -setremotelogin on
sudo launchctl enable system/com.apple.screensharing
sudo launchctl kickstart -k system/com.apple.screensharing
```

In System Settings:

- **Users & Groups → Automatically log in as:** this user. Photos only syncs while the user is logged in. Auto-login isn't available while FileVault is on; either turn FileVault off on this machine or log in over Screen Sharing after every reboot.
- **General → Software Update:** turn off automatic restarts if you want predictable uptime.

### 2.2 Photos: sync full-resolution originals

1. Sign in to the Apple ID: System Settings → [your name].
2. Open **Photos → Settings → iCloud**, turn on **iCloud Photos**, and select **Download Originals to this Mac**.
3. Leave Photos open until the progress at the bottom of the Library view says it's up to date. A large library can take a day or more.

### 2.3 Tools and SSH key

```sh
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
eval "$(/opt/homebrew/bin/brew shellenv 2>/dev/null || /usr/local/bin/brew shellenv)"
brew install rsync pipx
pipx ensurepath
pipx install osxphotos
exec zsh -l

NAME=alex
ssh-keygen -t ed25519 -N "" -C "pix-sync-$NAME" -f ~/.ssh/pix_sync
cat ~/.ssh/pix_sync.pub
```

Copy the printed public key into step 1.3 on the server. Homebrew's `rsync` is used because recent macOS ships `openrsync`, which may not support every option used here.

### 2.4 Check the osxphotos options on this version

```sh
osxphotos version
osxphotos help export | grep -E -- '--update|--download-missing|--cleanup|--skip-original-if-edited|--directory'
```

All five options should appear. If one is missing, check `osxphotos help export` for its current name and adjust 2.5 and 2.6 to match.

### 2.5 First export and sync by hand

Run this in the Mac's Terminal (on the screen or over Screen Sharing, not plain SSH), because macOS asks for permission the first time:

```sh
SERVER=pix-server.lan
EXPORT_DIR="$HOME/PixExport"
mkdir -p "$EXPORT_DIR"

osxphotos export "$EXPORT_DIR" \
  --update \
  --download-missing \
  --cleanup \
  --skip-original-if-edited \
  --directory "{created.year}/{created.mm}"

/opt/homebrew/bin/rsync -a --delete --chmod=D755,F644 \
  -e "ssh -i $HOME/.ssh/pix_sync -o IdentitiesOnly=yes" \
  "$EXPORT_DIR"/ "pixsync@$SERVER:"
```

On Intel Macs, Homebrew's rsync is `/usr/local/bin/rsync`.

What the export options do:

- `--update`: only exports new or changed photos.
- `--download-missing`: fetches anything Photos hasn't downloaded yet.
- `--cleanup`: deletes exported files whose photo was deleted in iCloud, so Pix marks them offline.
- `--skip-original-if-edited`: exports the edited version of edited photos, instead of both original and edit.

Approve any prompts: **Photos access** and **Automation → Photos** for Terminal. On the server, the files should appear under `/srv/pix/external/alex/2024/06/…`.

### 2.6 Hourly sync with launchd

Write the sync script:

```sh
NAME=alex
SERVER=pix-server.lan
RSYNC=$(command -v /opt/homebrew/bin/rsync /usr/local/bin/rsync | head -1)
mkdir -p ~/bin ~/Library/Logs
cat > ~/bin/pix-sync.sh <<EOF
#!/bin/zsh
set -euo pipefail
EXPORT_DIR="\$HOME/PixExport"
mkdir -p "\$EXPORT_DIR"
echo "=== \$(date) export"
$(command -v osxphotos) export "\$EXPORT_DIR" --update --download-missing --cleanup \\
  --skip-original-if-edited --directory "{created.year}/{created.mm}"
echo "=== \$(date) rsync"
$RSYNC -a --delete --chmod=D755,F644 -e "ssh -i \$HOME/.ssh/pix_sync -o IdentitiesOnly=yes -o BatchMode=yes" \\
  "\$EXPORT_DIR"/ "pixsync@$SERVER:"
echo "=== \$(date) done"
EOF
chmod +x ~/bin/pix-sync.sh
```

Then register it to run at login and every hour:

```sh
cat > ~/Library/LaunchAgents/app.pix.sync.plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>app.pix.sync</string>
  <key>ProgramArguments</key><array><string>$HOME/bin/pix-sync.sh</string></array>
  <key>StartInterval</key><integer>3600</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$HOME/Library/Logs/pix-sync.log</string>
  <key>StandardErrorPath</key><string>$HOME/Library/Logs/pix-sync.log</string>
</dict>
</plist>
EOF
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/app.pix.sync.plist
launchctl kickstart -k gui/$(id -u)/app.pix.sync
tail -f ~/Library/Logs/pix-sync.log
```

The `<?xml …?>` and `<!DOCTYPE …>` lines are standard macOS property-list boilerplate. They aren't fetched from anywhere.

If the log shows `Operation not permitted` or a Photos-library access error, macOS hasn't granted the scheduled job the same access Terminal has. Open **System Settings → Privacy & Security → Full Disk Access** and add both:

- `/bin/zsh`
- the Python interpreter osxphotos runs on. Print its path with `head -1 "$(command -v osxphotos)" | cut -c3-`.

Then run `launchctl kickstart -k gui/$(id -u)/app.pix.sync` again.

To stop it: `launchctl bootout gui/$(id -u)/app.pix.sync`.

---

## 3. Pix

1. As an admin, open **Administration → Libraries → + New library**.
2. Fill in:
   - Name: `Alex – iCloud`
   - Owner: Alex's Pix user
   - Folders: `/external/alex`
3. **Create and scan.** The first scan hashes every file, so a large library takes a while. Progress shows on the Jobs tab.
4. Libraries rescan every night at 02:30 (Administration → Settings → External libraries). To pick up changes sooner, press **Scan**.

Optional: trigger a scan straight after each hourly sync. Create an API key for an admin user (Account → API keys). Find the library id from any machine that trusts the Pix certificate:

```sh
curl -s -H "x-api-key: <ADMIN_API_KEY>" https://pix.com/api/libraries
```

Then add this to the end of `~/bin/pix-sync.sh` on the Mac:

```sh
curl -fsS -X POST -H "x-api-key: <ADMIN_API_KEY>" "https://pix.com/api/libraries/<LIBRARY_ID>/scan"
```

This stores an admin credential on the Mac. Skip it if the nightly scan is soon enough.

---

## 3a. A second iCloud account (separate Pix library)

Each Apple ID needs its own **macOS user**: Photos only syncs the library of the Apple ID signed in to that macOS user. Each account gets its own export, server folder, SSH key and Pix library, so the libraries stay separate.

**Done once (skip for the second account):** section 1.1, the power, Remote Login and Screen Sharing commands in 2.1, and Homebrew in 2.3.

**Server**, for the second account (here `sam`): repeat 1.2 and 1.3 with `NAME=sam`. The key line restricts Sam's key to `/srv/pix/external/sam`, so neither account can write into the other's folder.

**MacBook:**

1. Create the user under **System Settings → Users & Groups → Add User**, a standard account is fine, then log in as that user once with a display or Screen Sharing.
2. Sign in to Sam's Apple ID and set up Photos as in 2.2 (**Download Originals**).
3. In Terminal as that user (Homebrew is already installed, so only the per-user parts):
   ```sh
   eval "$(/opt/homebrew/bin/brew shellenv 2>/dev/null || /usr/local/bin/brew shellenv)"
   pipx ensurepath
   pipx install osxphotos
   exec zsh -l
   NAME=sam
   ssh-keygen -t ed25519 -N "" -C "pix-sync-$NAME" -f ~/.ssh/pix_sync
   cat ~/.ssh/pix_sync.pub
   ```
4. Do 2.4–2.6 as that user, with `NAME=sam`. Everything goes into Sam's home folder (`~/PixExport`, `~/bin/pix-sync.sh`, `~/Library/LaunchAgents/…`), and the launch agent runs only for Sam.

**Pix:** create a Pix user for Sam, then a library with folder `/external/sam` and owner Sam.

**Keeping both accounts syncing.** A user's Photos sync and hourly job run only while that user is logged in, and macOS auto-logs in just one user (2.1). After every restart:

1. Connect with Screen Sharing and use fast user switching (the user name in the menu bar) to log in as the second user. Don't log the first user out.
2. Switch back to the first user. Both sessions keep running.

To check each account from SSH, run as that user:

```sh
tail -5 ~/Library/Logs/pix-sync.log
```

The newest `=== … done` line should be under an hour old. If the second account's log stops advancing while that user is logged in only in the background, Photos may not be syncing for background sessions on your macOS version. Keep that account logged in at the console as the auto-login user, or check Photos' sync status over Screen Sharing.

**Disk space:** both libraries are stored twice (Photos plus export). If space is tight, put each user's `EXPORT_DIR` on an external drive, in separate folders.

## 4. Behaviour to expect

- **Deleting in iCloud:** the photo leaves the export folder on the next run (`--cleanup`). The next scan marks it **offline**, and it appears in that user's Trash. If the file comes back, it's restored automatically.
- **Live Photos:** they arrive as a still plus a short `.mov`, and Pix pairs them automatically. The pair shares Apple's content identifier, or as a fallback the same file name in the same folder. The still shows a LIVE badge, and the motion plays from the viewer; the `.mov` doesn't appear as a separate item. If a pair shows up as two items (for example, an edited still whose metadata was stripped), check that both files sit in the same folder with the same base name.
- **Library photos are read-only in Pix.** They can be favorited, archived, added to albums and shared, but can't be deleted from Pix. Delete them in iCloud instead.
- **Duplicates:** a photo that's both uploaded through Pix and synced from iCloud appears twice. The upload duplicate check only covers uploads.

## 5. Troubleshooting

| Symptom | Check |
| --- | --- |
| Nothing new on the server | `tail -50 ~/Library/Logs/pix-sync.log` on the Mac |
| `Permission denied (publickey)` | The key line in `/home/pixsync/.ssh/authorized_keys`; the `600` permissions on that file and `700` on the folder |
| `rrsync: ... not allowed` | Don't add options like `--copy-links` or `-s`; rrsync rejects them |
| Files synced but not in Pix | The library folder must be `/external/<name>` (the container path, not `/srv/pix/...`); press **Scan** |
| Photos stuck "downloading" | Open Photos on the Mac over Screen Sharing and check its sync status; a full iCloud storage or a signed-out Apple ID stops sync |
