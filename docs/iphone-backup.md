# Back up an iPhone over USB and Wi-Fi

Pix can copy an iPhone's camera roll straight from the phone, with no iCloud and no app on the phone. The first backup runs over USB. After that, Pix checks every hour (at 20 minutes past) and copies new photos and videos over Wi-Fi while the phone is on the same network and awake, which in practice means while it's charging or in use.

- Photos and videos arrive as normal uploads of the account that linked the phone: they count against its quota, follow the storage template, and are skipped if Pix already has the same file.
- Pix never changes or deletes anything on the phone, and deleting a photo on the phone never removes it from Pix. A photo deleted in Pix is not copied again.
- Pix copies what the phone keeps in its camera roll: originals as HEIC, JPEG and MOV, including Live Photo clips. Edits made in the Photos app are not included. Photos that only exist in iCloud ("Optimize iPhone Storage") are not on the phone and can't be copied this way.

## How it works

The `phones` container is the only part of Pix that talks to phones. It runs on the host's network so it can see phones on Wi-Fi, and uses the host's `usbmuxd` for USB. It may only connect to local-network and link-local addresses, and it listens only on a Unix socket in the `phone-bridge` volume, so it can't be reached from the network. The server and worker reach it through that socket and keep their usual no-outbound-connections guard.

Pairings live in the `phone-pairings` volume. A pairing grants full access to the phone's camera roll; treat the volume like a password.

## Host setup (once)

The Pix host needs `usbmuxd`, kept running all the time. Its stock service stops when no phone is plugged in, which breaks the socket the `phones` container uses.

```sh
sudo apt install usbmuxd
sudo systemctl edit usbmuxd
```

In the editor, add:

```
[Unit]
Before=docker.service

[Service]
ExecStart=
ExecStart=/usr/sbin/usbmuxd --user usbmux --foreground

[Install]
WantedBy=multi-user.target
```

Then:

```sh
sudo systemctl enable --now usbmuxd
ls -l /var/run/usbmuxd
docker-compose up -d --build
```

`ls` should show a socket (`srw-rw-rw-`). If `/var/run/usbmuxd` was missing when the containers started, Docker creates an empty folder there instead; fix it with `docker-compose stop phones && sudo rmdir /var/run/usbmuxd && sudo systemctl restart usbmuxd && docker-compose up -d`.

If the host's usbmuxd socket is somewhere else, set `USBMUXD_SOCKET` in `.env`.

## Link a phone

1. Plug the phone into the Pix server by USB and unlock it.
2. In Pix, open **Account › Phone backup** and press **Scan for phones**.
3. Press **Link** next to the phone and tap **Trust** on the phone when asked (enter the passcode if it asks). If the button reports that the phone is waiting for Trust, tap Trust and press **Link** again.
4. The first backup starts over USB. Keep the phone plugged in and unlocked until the progress line finishes; a large library takes a while.
5. Unplug it. From now on new photos are copied over Wi-Fi. **Back up now** starts a run straight away (over USB if it's plugged in, otherwise Wi-Fi).

Turning off **Back up new photos over Wi-Fi automatically** stops the hourly runs; **Back up now** still works. **Remove** forgets the pairing; photos already copied stay in Pix.

## Troubleshooting

| Message | Meaning |
| --- | --- |
| The phone service is not running. | The `phones` container is down: `docker-compose logs phones`. |
| The phone is not connected by USB. | Plug it in, unlock it, and check `ls -l /var/run/usbmuxd` on the host. |
| The phone is not reachable over Wi-Fi. | It's asleep, on another network, or the Wi-Fi switched off. Hourly runs show this quietly and try again; plug the phone in to charge on the same Wi-Fi. |
| The phone no longer trusts this server. | The pairing was reset on the phone (Settings › General › Transfer or Reset › Reset Location & Privacy). Remove and link it again over USB. |

To test a phone outside Pix, `scripts/iphone_wifi_pull.py` pairs, lists and copies from the command line (`pip install pymobiledevice3` in a virtualenv first).
