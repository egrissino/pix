# HTTPS on the LAN with a private certificate authority

Pix is served at `https://pix.com` on the LAN only. Pi-hole resolves `pix.com` to the LAN server, Nginx Proxy Manager (NPM) on that server terminates HTTPS, and NPM forwards to the `pix-server` container on port 80 over the shared Docker network.

No public certificate authority can issue a certificate for this setup, so the certificate comes from a private authority made with `mkcert`. Each device trusts that authority once; after that, browsers show a normal padlock.

HTTPS is also what lets the browser check for duplicates before uploading: that check needs a secure context.

## 1. Create the authority and the certificate

On the LAN server:

```sh
sudo apt install mkcert
mkcert -CAROOT
mkcert pix.com
```

- `mkcert -CAROOT` prints the folder that holds the authority (usually `~/.local/share/mkcert`). The first `mkcert` run creates `rootCA.pem` and `rootCA-key.pem` there.
- `mkcert pix.com` writes `pix.com.pem` (certificate) and `pix.com-key.pem` (private key) to the current folder, and prints the expiry date. Note that date for renewal.

`rootCA-key.pem` can sign certificates that your devices trust for any website. Back it up somewhere private (a password manager or an encrypted USB stick) and never copy it to another device. Devices only ever get `rootCA.pem`.

## 2. Nginx Proxy Manager

1. **SSL Certificates → Add SSL Certificate → Custom**
   - Name: `pix.com (LAN CA)`
   - Certificate Key: `pix.com-key.pem`
   - Certificate: `pix.com.pem`
   - Intermediate Certificate: leave empty
2. **Proxy Hosts → pix.com**
   - Details: scheme `http`, forward hostname `pix-server`, port `80`, **Websockets Support** on
   - SSL: select `pix.com (LAN CA)`, turn on **Force SSL** and **HTTP/2 Support**

## 3. Pi-hole

**Local DNS → DNS Records:** `pix.com` → the LAN server's IP.

## 4. Trust the authority on each device

Make a copy of the root certificate with an extension phones recognise:

```sh
cp "$(mkcert -CAROOT)/rootCA.pem" lan-root.crt
```

Send `lan-root.crt` to each device by AirDrop, email or USB stick.

### iPhone and iPad

1. Open the file from AirDrop or in Safari. iOS reports "Profile Downloaded".
2. **Settings → General → VPN & Device Management →** tap the profile **→ Install**.
3. **Settings → General → About → Certificate Trust Settings →** turn on full trust for the mkcert root. Without this step Safari still shows a warning.
4. **Settings → Wi-Fi → (i) next to the home network →** turn off **iCloud Private Relay**. Otherwise Safari may look up `pix.com` through Apple instead of Pi-hole and fail to load it.

### Mac

1. Double-click `lan-root.crt` and add it to the **System** keychain in Keychain Access.
2. Double-click the certificate, open **Trust**, and set **When using this certificate** to **Always Trust**.
3. Turn off iCloud Private Relay for the home network: **System Settings → Wi-Fi → Details… next to the network**.

### Android

1. **Settings → Security → More security settings → Encryption & credentials → Install a certificate → CA certificate** (the path varies by manufacturer).
2. Chrome trusts it straight away. Firefox for Android also needs **Use third party CA certificates** turned on in its settings.

### Windows

Double-click `lan-root.crt` → **Install Certificate → Local Machine →** place it in **Trusted Root Certification Authorities**.

### Linux desktop

```sh
sudo cp lan-root.crt /usr/local/share/ca-certificates/
sudo update-ca-certificates
```

That covers `curl` and other system tools. Chromium-based browsers (Chrome, Opera, Brave, Edge) ignore the system store and use their own per-user store, so add the root there too:

```sh
sudo apt install libnss3-tools
certutil -d sql:$HOME/.pki/nssdb -A -t "C,," -n "Pix LAN root" -i lan-root.crt
```

Quit the browser completely (every window, plus any background process) and reopen it. `certutil -d sql:$HOME/.pki/nssdb -L` should list `Pix LAN root` with `C,,`.

Firefox keeps a separate store per profile: **Settings → Privacy & Security → Certificates → View Certificates → Authorities → Import**, then tick **Trust this CA to identify websites**.

## 5. Check

On each device, open `https://pix.com`. The page should load with a normal padlock and no warning. Signing in and seeing new uploads appear without a reload confirms the websocket passes through NPM too.

## 6. Renew about every two years

Apple devices reject server certificates valid for more than 825 days, so the `pix.com` certificate is short-lived while the root lasts about ten years. A few weeks before the expiry date from step 1, on the LAN server:

```sh
mkcert pix.com
```

The same authority is reused, so devices need nothing new. In NPM, add the new files as a new custom certificate, select it on the `pix.com` proxy host, then delete the old one.

## Keep an eye on the real pix.com

`pix.com` is a real, registered domain that currently has no public DNS records, so devices away from home cannot reach anything at that name. If its owner ever publishes records, a device away from home would connect to their server and send it the Pix session cookie. From outside the LAN, check now and then:

```sh
dig +short pix.com
```

Any address in the output means it is time to move Pix to another name.
