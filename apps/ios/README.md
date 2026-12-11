# brnrd on the iPhone

A thin native shell. Chat is native. Yours, Work and Made are the website, drawn inside the app, and the app does not sort or label them. Sign-in is the Connect page; the bearer token stays in the Keychain. An alert carries only its kind: the app fetches the letter over the authenticated API.

The Xcode build was not run. This machine has no room for it, and CI does not build Swift. Open `Brnrd.xcodeproj` in Xcode 15 or later (iOS 17).

## What is not in this build

Live notifications and TestFlight need Arseni's Apple Developer account. Nothing here enrolls it.

- Team ID, set as `DEVELOPMENT_TEAM` on both targets, and as `BRNRD_APNS_TEAM_ID` on the server.
- An APNs auth key: its key id as `BRNRD_APNS_KEY_ID`, and the `.p8` file base64-encoded as `BRNRD_APNS_PRIVATE_KEY_B64`.
- The bundle id `dev.brnrd.ios` registered to that team, with the Push capability. The same string is `BRNRD_APNS_TOPIC`. The share extension is `dev.brnrd.ios.share`.
- The app group `group.dev.brnrd.ios`, on both the app and the share extension. Without it, the share sheet can take a picture and then says so.
- A signing certificate. `aps-environment` in the app entitlement is `development`. A Debug run registers a sandbox device token; a Release run (TestFlight or the store) registers a production one.
- A device or TestFlight to install it. A cable install from Xcode lasts seven days and still will not deliver notifications until the key and the topic are set on the server.

Quiet hours hold a banner back only while the app is open. A locked phone still shows Apple's banner.

A picture the phone sends goes up with the letter. A picture already on a letter is fetched from `GET /v1/loom/file/<sha>`, which the cloud router does not serve, so the phone shows the file's kind and size instead.
