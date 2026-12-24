# WinSight for Android

A native Flutter app for the WinSight cloud server. It shows the same data as the web
dashboard and adds instant phone notifications.

* **Devices:** live CPU, memory, disk and slowdown risk, a one-hour chart, the busiest
  processes (with browser tabs named by the WinSight extension), network use and paused programs.
* **Incidents:** diagnosis and confidence, "uncertain" handling, why the early warning fired,
  the SHAP explanation, evidence, network details and recommendations.
* **Remote actions:** suspend, lower priority, resume, end a process, close or discard a browser
  tab. Each action must be confirmed. The server signs the command and the agent re-checks it
  before acting.
* **Alerts:** Firebase Cloud Messaging. Android shows them even when the app is closed, and
  tapping one opens the incident.
* **Settings:** enrollment codes for new PCs, Telegram and e-mail alerts, sign-out.
* **Sign in with Google:** Android's account picker gives a Google ID token, which the server
  checks itself. The first time, an existing account with the same email asks for its password
  once to connect Google; after that one tap signs in.

It uses the same REST API as the web dashboard (`/api/...`). The server only adds phone-token
registration (`/api/push/fcm/register`), Google sign-in (`/api/auth/google`) and longer sessions
for the app (`remember: true` at login, 30 days).

## Security and privacy

* HTTPS only. Release builds refuse plain HTTP (`usesCleartextTraffic="false"`), and only debug
  builds may use `http://localhost` for testing against a local server.
* The session token is stored in Android's Keystore-backed encrypted storage
  (`flutter_secure_storage`). App backup is off, so the token never leaves the phone.
* Notifications go through Google (FCM is not end-to-end encrypted), so they contain only the
  headline, for example *"Slowdown detected on Laptop · Likely cause: Disk bottleneck"*. Process
  names, evidence and recommendations are loaded from your server when you open the incident.
* Permissions: internet and notifications only.

## Build

Requirements: Flutter 3.32+, Android SDK 36 and Java (Android Studio's bundled JBR works).

```powershell
cd mobile
flutter test
flutter build apk --release --dart-define=WINSIGHT_SERVER=https://your-server
# -> build\app\outputs\flutter-apk\app-release.apk
```

`WINSIGHT_SERVER` pre-fills the server address on the sign-in screen, so the address does not
have to be in the source code. Users can still change it.

Two files are kept out of git:

| File | What | Without it |
|---|---|---|
| `android/app/google-services.json` | Firebase app config (Firebase console → Project settings → Android app `com.karthikganti.winsight`) | builds without push; alerts show only while the app is open |
| `android/key.properties` | points to the release keystore (stored outside the repo) | release APK is signed with the debug key |

**Sign in with Google** needs two things in the Firebase console before google-services.json is
downloaded: *Authentication → Sign-in method → Google* turned on, and the SHA-1 fingerprint of the
release key added to the Android app (`keytool -list -v -keystore <keystore> -alias <alias>`).
The file then holds the OAuth clients, and the plugin reads the Web client id from it
(`default_web_client_id`); `--dart-define=WINSIGHT_GOOGLE_CLIENT_ID=...` overrides it. The server
needs the same Web client id in `WINSIGHT_GOOGLE_CLIENT_IDS`. Without them the button reports
that Google sign-in is not set up.

**Keep the keystore safe.** Android installs an update only if it is signed with the same key,
so losing the key means users must uninstall the old app first.

## Publish on the server

Copy the APK to `<data_dir>/downloads/WinSight.apk` on the server. The dashboard then offers it
under **Settings → Android app**, and Android phones see a *Get the app* banner. The app is not
on the Play Store, so Android asks the user to allow their browser to install apps.
