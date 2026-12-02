# Pix Backup (iOS)

A small iPhone app that copies new photos and videos from the phone's library to a Pix server. Nothing on the phone is changed or deleted, and nothing deleted from the phone is removed from Pix.

- Runs on iOS 16 and later (iPhone 8 and newer).
- Uploads the original of each photo and video, and the motion clip of Live Photos, through Pix's normal upload API with an API key. Pix pairs Live Photos and skips files it already has (SHA-1 checksum).
- Edits made in the Photos app are not uploaded; the original is.
- Backs up when the app is opened, keeps going for a short while after it's closed, and asks iOS for a background run while the phone is charging. iOS decides when that runs, usually overnight.
- Remembers what it has uploaded in the app's own storage. Reinstalling the app resets this; the next run then re-reads the library and skips everything Pix already has.

## Build

The Xcode project is generated from `project.yml` with [XcodeGen](https://github.com/yonaskolb/XcodeGen), so only `project.yml` and the Swift sources are kept in git.

On a Mac with Xcode:

```sh
brew install xcodegen
cd ios
PIX_TEAM_ID=<your 10-character Team ID> PIX_BUNDLE_ID=<reverse-DNS id you own, e.g. com.yourname.pixbackup> xcodegen generate
open PixBackup.xcodeproj
```

Your Team ID is in the Apple Developer account under Membership details. Run `xcodegen generate` again with the same variables whenever files are added or `project.yml` changes.

In Xcode, pick the connected iPhone as the destination and press Run. With automatic signing, Xcode registers the phone and creates the provisioning profile. The first time, the phone may ask you to trust the developer under Settings › General › VPN & Device Management, and to turn on Developer Mode (iOS 16+) under Settings › Privacy & Security.

The GitHub Actions workflow `.github/workflows/ios.yml` builds the app for the simulator without signing on every push that touches `ios/`, as a compile check.

## Set up on the phone

1. In Pix, open **Account › API keys** and create a key for this phone.
2. In the app, open **Settings**, enter the Pix address (for example `pix.example.com`) and the key, then **Test connection** and **Save**.
3. Allow access to **all photos** when asked.
4. Leave the app open for the first backup of a large library; later runs only upload what's new.

If Pix uses a certificate from a private CA (see `docs/lan-https-setup.md`), the phone must trust that CA: install its profile and turn it on under Settings › General › About › Certificate Trust Settings.
