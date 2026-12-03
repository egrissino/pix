# Download iCloud Photos into Pix

Pix can sign in to iCloud for a user and copy their iCloud photo library, with no Mac and no app on the phone. It's meant for two jobs:

- **Once (or rarely):** copy the whole library, including the photos that only exist in iCloud because the phone uses *Optimize iPhone Storage*.
- **Filling gaps:** if a phone linked in **Phone backup** was away from home and iOS moved some new photos off the phone into iCloud before Pix could copy them, Pix notices and fetches just that period from iCloud.

Day to day, new photos still come straight from the phone over Wi-Fi (see [iphone-backup.md](iphone-backup.md)).

## How it works

The `icloud` container runs [icloudpd](https://github.com/icloud-photos-downloader/icloud_photos_downloader) for Pix. It is the only part of Pix that connects to the internet (Apple's servers). It sits on its own Docker network with no route to the database or Redis, keeps each account's iCloud session in the `icloud-sessions` volume, and downloads into the `icloud-downloads` volume. The worker imports each finished file as a normal upload of the account that signed in, so it counts against that account's quota, follows the storage template, and is skipped if Pix already has the same file. The server and worker reach the container only through a Unix socket and keep their no-outbound-connections guard.

The Apple ID password is passed to icloudpd once while signing in and is never stored. What's stored is the session icloudpd gets back, which Apple lets last about two months. After that, the account shows **Signed out** and needs the password and a new code.

Treat the `icloud-sessions` volume like a password: it grants access to the iCloud account until the session expires.

## Sign in

1. In Pix, open **Account › iCloud Photos**, enter the Apple ID and password, and press **Sign in to iCloud**.
2. Apple shows a six-digit code on the user's iPhone or other Apple devices. Enter it and press **Verify**. The code expires in a few minutes; if it does, press **Start over**.
3. The first full download starts by itself. A large library takes many hours; the progress line shows how many files have been copied. If it stops part way (a restart, **Stop**, or an expired sign-in), **Continue full download** picks up from where it reached, oldest photos last.

For this to work the Apple ID needs iCloud Photos turned on, and if it uses Advanced Data Protection, **Settings › [name] › iCloud › Access iCloud Data on the Web** must be on.

## Gaps from a phone

Each phone backup remembers the newest photo it saw on the phone. On the next backup, if that photo is no longer on the phone, or the phone's oldest photo is newer than it, photos from that point on may have left the phone for iCloud before Pix copied them. Pix then:

- shows "Some photos taken since … left the phone for iCloud" under the phone, and
- if the same Pix account is signed in to iCloud, fetches photos taken since a day before that point from iCloud.

Deleting the newest photo on the phone also triggers this. That costs one short iCloud check; nothing is copied twice.

**Fetch recent photos** runs the same catch-up by hand, from the last iCloud sync (or the phone gap, if earlier).

## Limits

- Only the original of each photo is copied, plus the motion clip of a Live Photo. Edits made in the Photos app are not.
- Files from iCloud and from the phone are matched by content. If Apple serves a file that differs by even a byte from the copy on the phone, Pix keeps both.
- The catch-up goes by the date a photo was taken. A photo added to iCloud later with an old date (for example a saved picture from someone else) is only picked up by a full download.
- Shared Libraries and shared albums are not downloaded.

## Troubleshooting

| Message | Meaning |
| --- | --- |
| The iCloud service is not running. | `docker-compose logs icloud`. |
| Apple did not accept the Apple ID or password. | Check both, then sign in again. |
| iCloud Photos is not turned on for this Apple ID. | Turn on iCloud Photos on the iPhone, or finish setting up iCloud at icloud.com. |
| This Apple ID uses Advanced Data Protection. | Turn on Access iCloud Data on the Web (above). |
| The iCloud sign-in has expired. | Sign in again; downloads continue from where they stopped. |
