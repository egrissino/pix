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

## Signed builds from GitHub Actions (no Mac needed)

`.github/workflows/ios-signed.yml` builds an installable, signed `.ipa` for the phones listed in an Ad Hoc provisioning profile. It only runs when started by hand. Everything below is done from Linux, a browser and the paid Apple Developer account. A build installs only on registered phones and keeps working until the certificate or profile expires, one year at most.

### 1. Tools on Linux

```sh
sudo apt install libimobiledevice-utils ideviceinstaller openssl
```

### 2. Register each iPhone

Plug the phone in by USB, unlock it and tap **Trust** on the prompt. Then print its device ID:

```sh
idevice_id -l
ideviceinfo -k ProductType; ideviceinfo -k ProductVersion
```

In the developer website, open **Certificates, Identifiers & Profiles › Devices › +**, choose **iOS**, and paste the ID. Name it after the phone (e.g. "iPhone 8"). Repeat for every phone.

### 3. Register the app ID

**Identifiers › + › App IDs › App.** Description: `Pix Backup`. Bundle ID: **Explicit**, a reverse-DNS name you own, e.g. `com.yourname.pixbackup`. No capabilities need to be ticked. Use this same bundle ID everywhere below.

### 4. Create the signing certificate

Make a private key and a certificate request in a private folder:

```sh
mkdir -p ~/pix-signing && chmod 700 ~/pix-signing && cd ~/pix-signing
openssl genrsa -out distribution.key 2048
openssl req -new -key distribution.key -out distribution.csr -subj "/CN=Pix Backup Distribution/C=US"
```

In the developer website: **Certificates › + › Apple Distribution**, upload `distribution.csr`, and download the certificate into `~/pix-signing` (it's named `distribution.cer`). Then bundle the key and certificate into a password-protected `.p12`:

```sh
cd ~/pix-signing
openssl x509 -inform DER -in distribution.cer -out distribution.pem
openssl pkcs12 -export -legacy -inkey distribution.key -in distribution.pem -name "Pix Backup Distribution" -out distribution.p12
```

It asks for an export password; you'll store it as a GitHub secret in step 6. `-legacy` keeps the file readable by macOS's `security` tool.

### 5. Create the Ad Hoc provisioning profile

**Profiles › + › Distribution › Ad Hoc.** Pick the app ID from step 3, the certificate from step 4, and **every** phone that should run the app. Name it `Pix Backup Ad Hoc` and download it into `~/pix-signing`.

### 6. Store the signing files in GitHub

The Team ID is under **Membership details** in the developer account. From the Pix repository folder:

```sh
gh variable set IOS_TEAM_ID --body ABCDE12345
gh variable set IOS_BUNDLE_ID --body com.yourname.pixbackup
base64 -w0 ~/pix-signing/distribution.p12 | gh secret set IOS_CERTIFICATE_P12_BASE64
gh secret set IOS_CERTIFICATE_PASSWORD
base64 -w0 ~/pix-signing/Pix_Backup_Ad_Hoc.mobileprovision | gh secret set IOS_PROFILE_BASE64
```

`gh secret set IOS_CERTIFICATE_PASSWORD` prompts for the export password from step 4. Use the downloaded profile's actual file name in the last line.

Secrets are never shown in logs or given to pull requests from forks. Keep `~/pix-signing` (especially `distribution.key` and `distribution.p12`) out of the repository; a backup on an offline drive is enough.

### 7. Build

```sh
gh workflow run ios-signed.yml
sleep 5
RUN=$(gh run list --workflow ios-signed.yml --limit 1 --json databaseId -q '.[0].databaseId')
gh run watch "$RUN" --exit-status
rm -rf ~/pix-ipa && gh run download "$RUN" --name pix-backup-ipa --dir ~/pix-ipa
```

The download stays available for 3 days by default (the workflow's `retention_days` input). Because this repository is public, anyone signed in to GitHub can download it during that time, but it only installs on the phones in the profile.

The "Install provisioning profile" step prints the profile's expiry date and how many phones it covers, and stops if the profile doesn't match `IOS_TEAM_ID` and `IOS_BUNDLE_ID`.

### 8. Install on the phone

Plug the phone in, unlock it, and run:

```sh
ideviceinstaller -i ~/pix-ipa/PixBackup.ipa
```

Newer releases of `ideviceinstaller` use `ideviceinstaller install ~/pix-ipa/PixBackup.ipa` instead. Installing a newer build over an older one keeps the app's settings and upload history. Ad Hoc builds need neither Developer Mode nor a trust step on the phone.

If `ideviceinstaller` can't talk to a phone on a recent iOS version, install the same `.ipa` from a Mac instead: drag it onto the phone in Finder, or use Xcode's **Window › Devices and Simulators**.

### Adding a phone later

Register it (step 2), edit the profile in the developer website to tick the new phone, download it again, update `IOS_PROFILE_BASE64` (step 6) and build again (step 7). Apps already installed keep working.

### Once a year

The certificate and the profile expire after a year, and the app stops opening on the phones. Before that: create a new certificate request and certificate (step 4), regenerate the profile with the new certificate (step 5), update the three secrets (step 6), build and install again. The upload history on the phones is kept.

### When the signed build fails

| Message | Fix |
| --- | --- |
| `Missing repository setting: …` | Set the named variable or secret (step 6). |
| `The profile is for …` | The profile was made for a different app ID; recreate it for `IOS_BUNDLE_ID` (step 5) or fix the variables. |
| `security: SecKeychainItemImport: MAC verification failed` | Wrong `IOS_CERTIFICATE_PASSWORD`, or the `.p12` was made without `-legacy`. |
| `0 valid identities found` | The `.p12` doesn't contain the private key. Rebuild it with `-inkey distribution.key` (step 4). |
| `No profile for team … matching 'Pix Backup Ad Hoc'` | The profile doesn't include the certificate in the `.p12`; regenerate it (step 5). |
| `errSecInternalComponent` or "unable to build chain" | The runner is missing Apple's intermediate certificate. Download "Worldwide Developer Relations - G3" from Apple's certificate authority page and add `-certfile AppleWWDRCAG3.pem` (converted with `openssl x509 -inform DER`) when making the `.p12`. |
| Install fails with `ApplicationVerificationFailed` | The phone isn't in the profile. Add it (Adding a phone later). |

## Set up on the phone

1. In Pix, open **Account › API keys** and create a key for this phone.
2. In the app, open **Settings**, enter the Pix address (for example `pix.example.com`) and the key, then **Test connection** and **Save**.
3. Allow access to **all photos** when asked.
4. Leave the app open for the first backup of a large library; later runs only upload what's new.

If Pix uses a certificate from a private CA (see `docs/lan-https-setup.md`), the phone must trust that CA: install its profile and turn it on under Settings › General › About › Certificate Trust Settings.
