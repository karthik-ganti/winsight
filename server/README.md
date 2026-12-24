# WinSight cloud server

FastAPI service that receives heartbeats and incidents from enrolled agents, stores them,
sends alerts (Telegram / e-mail), serves the PWA dashboard and relays signed remote commands.

## Run locally

```powershell
pip install -r requirements.txt
uvicorn server.main:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000, register an account, then go to **Settings → Add device** to get a
one-time enrollment code (valid 15 minutes).

On the Windows machine to monitor:

```powershell
python -m agent enroll --server http://<server-host>:8000 --code ABCD1234
python -m agent            # now also sends heartbeats / incidents and accepts commands
```

## Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `WINSIGHT_DATA_DIR` | `server_data` | SQLite database, secret key, command-signing key |
| `WINSIGHT_DATABASE_URL` | `sqlite:///<data_dir>/winsight.db` | any SQLAlchemy URL (e.g. PostgreSQL) |
| `WINSIGHT_SECRET_KEY` | random, persisted in data dir | JWT signing key for dashboard sessions |
| `WINSIGHT_OPEN_REGISTRATION` | `1` | set `0` on a public server: only the first account can register |
| `WINSIGHT_TOKEN_HOURS` | `12` | dashboard login lifetime |
| `WINSIGHT_PUBLIC_URL` | `http://localhost:8000` | link placed in alert messages |
| `WINSIGHT_AGENT_DOWNLOAD_URL` | — | link for the dashboard's *Download WinSight* button; without it the server offers `<data_dir>/downloads/WinSight-Agent-Setup.exe` at `/download/agent` if that file exists, otherwise the button is hidden |
| `WINSIGHT_ALERT_COOLDOWN_S` | `600` | minimum gap between alerts for the same device and cause |
| `WINSIGHT_COMMAND_TTL_S` | `300` | remote commands expire after this |
| `TELEGRAM_BOT_TOKEN` | — | enables Telegram alerts (users enter their chat id in Settings) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | — | enables e-mail alerts |
| `WINSIGHT_VAPID_SUBJECT` | `mailto:admin@example.com` | contact sent to push services with Web Push alerts (set your own) |
| `WINSIGHT_REMEMBER_DAYS` | `30` | login lifetime when the client asks to stay signed in (the Android app) |
| `WINSIGHT_FCM_KEY` | `<data_dir>/fcm_service_account.json` | Firebase service-account key for Android app alerts; without it app push is off |
| `WINSIGHT_GOOGLE_CLIENT_IDS` | — | OAuth *Web client* id(s), comma-separated, that Google ID tokens must be issued to; turns on *Sign in with Google* in the Android app and the website, which uses the first id (not a secret) |

Web Push needs no account: the server creates its VAPID key pair on first start
(`<data_dir>/vapid_private.pem`). Users enable it per device under **Settings → Browser
notifications**; alerts then arrive even when the dashboard is closed (HTTPS required, and on
iPhone the PWA must be added to the home screen first).

**Android app alerts** use Firebase Cloud Messaging (HTTP v1). Put the service-account key
(Firebase console → Project settings → Service accounts → *Generate new private key*) at
`WINSIGHT_FCM_KEY`, readable only by the server user, and restart. Unlike Web Push, FCM is not
end-to-end encrypted, so app notifications carry only the headline (what happened, on which PC,
likely cause); the app loads details from this server. The APK is served at `/download/app`
when `<data_dir>/downloads/WinSight.apk` exists, and Android phones visiting the dashboard
see a *Get the app* banner.

**Sign in with Google** (Android app and website). In the Firebase console, turn on *Authentication
→ Sign-in method → Google* and add the release key's SHA-1 to the Android app (*Project settings*);
the google-services.json downloaded afterwards gives the app its client ids. Set
`WINSIGHT_GOOGLE_CLIENT_IDS` to the *Web client* id (the `client_type: 3` entry in that file) and
restart. For the website, also add the dashboard's address (for example `https://your-server`) under
*Authorized JavaScript origins* of that Web client (Google Cloud console → *APIs & Services →
Credentials*); Google refuses its button on other sites. The website learns the client id from
`GET /api/config` and loads Google's script only on its login and sign-up pages. The app and
the website send Google's ID token to `POST /api/auth/google`; the server checks its
signature against Google's published keys, its audience, issuer, expiry and that the email is
verified. A Google account is then signed in to the WinSight account it was connected to. The
first time, an account that already uses the same email is connected only after its password is
given once: sign-up does not verify email addresses, so matching by email alone would hand the
Google sign-ins to whoever registered the address first. Otherwise a new account (with no
password) is created, but only where `WINSIGHT_OPEN_REGISTRATION` allows new accounts.

## Security model

* **Dashboard users**: bcrypt password hashes, JWT bearer tokens, login rate limit. Google
  sign-in: ID tokens verified on the server (signature, audience, issuer, expiry, verified email);
  connecting an existing account needs its password once, under the same rate limit.
* **Agents**: enrollment exchanges a one-time code for a per-device secret. Every agent request
  is HMAC-SHA256 signed over method, path, timestamp and body; requests whose timestamp is more
  than 300 s off are rejected.
* **Remote commands**: signed by the server with Ed25519. The agent pins the server's public key
  at enrollment and independently verifies signature, device id, expiry and nonce, and then checks
  the action against an allowlist (`suspend`, `resume`, `lower_priority`, `terminate`), the target
  PID's name and start time, a list of protected system processes, its own process tree and the
  process owner. `--no-actions` disables remote actions entirely on that machine.
* The server cannot run arbitrary code on an agent; it can only request one of the four allowlisted
  actions against a single PID, and every command needs an explicit confirmation in the dashboard
  (rate limit 5 per minute per device).

## Deploying for remote access

The PWA needs HTTPS on any host other than `localhost` (service workers and notifications).
Simple options for a demo:

1. **Tunnel**: run the server locally and expose it, e.g. `cloudflared tunnel --url http://localhost:8000`.
2. **Small VM** (any cloud free tier): run uvicorn behind Caddy, which gets a TLS certificate
   automatically:

   ```
   winsight.example.com {
       reverse_proxy 127.0.0.1:8000
   }
   ```

Set `WINSIGHT_PUBLIC_URL` to the public HTTPS address so alert links open the dashboard.

## Tests

```powershell
python -m pytest tests -q
```
