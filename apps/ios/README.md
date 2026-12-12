# brnrd on the iPhone

A thin native shell. Chat, Yours, Work and Made are native. Yours, Work and Made draw the view the server computed (`GET /v1/loom/view/{name}`), sections and rows in the order sent, and the website stays behind a tab whose view did not load. The app does not sort or label them. Sign-in is the Connect page; the bearer token stays in the Keychain. An alert carries only its kind: the app fetches the letter over the authenticated API.

CI compiles it unsigned on every change here (`.github/workflows/ios.yml`). It needs Xcode 16 or later and runs on iOS 17 or later.

## Put it on your phone

About ten minutes the first time. A free Apple ID is enough: the Debug build carries no push or app-group entitlement, so a personal team can sign it.

1. In Xcode: Settings, Components. Install the iOS platform if it is not there.
2. Xcode: Settings, Accounts. Add your Apple ID.
3. Open `apps/ios/Brnrd.xcodeproj`. Click the blue Brnrd project at the top left, then for each of the two targets, Brnrd and Share: Signing & Capabilities, Team, pick your name.
4. Plug the iPhone in with a cable and unlock it. Tap Trust on the phone.
5. On the iPhone: Settings, Privacy & Security, Developer Mode, on. It restarts.
6. In Xcode, choose your iPhone in the bar at the top, then press Run (the triangle, or Cmd R).
7. With a free Apple ID the first launch is refused. On the iPhone: Settings, General, VPN & Device Management, your Apple ID, Trust. Then open brnrd.
8. In the app, tap Sign in. Safari opens brnrd.dev: approve the phone there, then come back to the app.

If Xcode says the bundle id `dev.brnrd.ios` is not available, change it in step 3 to something of your own, like `dev.brnrd.ios.arseni`, and the Share one to the same plus `.share`.

A free-account install stops opening after seven days; press Run again to renew it. Chat, Yours, Work and Made work. Alerts and the share sheet wait on the developer account below.

## What is not in this build

Live notifications and TestFlight need Arseni's Apple Developer account. Nothing here enrolls it.

- Team ID, set as `DEVELOPMENT_TEAM` on both targets, and as `BRNRD_APNS_TEAM_ID` on the server.
- An APNs auth key: its key id as `BRNRD_APNS_KEY_ID`, and the `.p8` file base64-encoded as `BRNRD_APNS_PRIVATE_KEY_B64`.
- The bundle id `dev.brnrd.ios` registered to that team, with the Push capability. The same string is `BRNRD_APNS_TOPIC`. The share extension is `dev.brnrd.ios.share`.
- The app group `group.dev.brnrd.ios`, on both the app and the share extension. Without it, the share sheet can take a picture and then says so.
- A signing certificate. `aps-environment` in the app entitlement is `development`. A Debug run registers a sandbox device token; a Release run (TestFlight or the store) registers a production one.
- A device or TestFlight to install it. A cable install from Xcode lasts seven days and still will not deliver notifications until the key and the topic are set on the server.

Quiet hours hold a banner back only while the app is open. A locked phone still shows Apple's banner.

A picture the phone sends goes up with the letter. Pictures on incoming and resident letters are fetched from `GET /v1/loom/file/<sha>`, live from the home's blob store through the cloud's bounded RAM proxy. An offline home leaves the kind and size visible until the picture can be fetched.
