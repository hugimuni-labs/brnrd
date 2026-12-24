# brnrd on the iPhone

A thin native shell around the server's board. The app is brnrd.dev's board, whole (Work, Yours, Made and the conversation with brnrd, with the board's own write box), in one web view that lives as long as the session: one UI codebase, so a web change reaches the phone at its next open. The phone's key rides as the `brnrd_app` cookie on `/v1/loom/*` (set in the app's own cookie store), so pictures, files and the event stream load as in a browser. brnrd.dev is the app's bound domain (`WKAppBoundDomains`), which lets the board's service worker keep its page on the phone: the board opens on the last state it held, with no network, and says how old it is. Links off brnrd.dev open in Safari's sheet; the account page opens in Safari, where you are signed in.

Native only where a web page cannot reach: alerts, the share sheet, sign-in that stays, and settings. Sign-in is the Connect page in an in-app Safari sheet that shares your brnrd.dev sign-in and closes itself when you approve the phone; the key stays in the Keychain. An alert carries only its kind and an id; tapping it opens that letter or that delivered work on the board, and Reply, Yes and No answer from the alert itself. A shared file lands in the conversation's write box. Settings open from the board's first screen (a button the board shows only inside the app). Links in letters open in Safari's sheet; of other schemes only mail and phone links open, so a link someone wrote cannot launch an arbitrary app. Signing out clears the key and everything the web view held.

The split (what is stored, how stale state is marked, what a tap does offline) is in the self, `threads/ios-app`.

On every change here CI builds it with Xcode 26, archives it as the store build, and opens it on a 6.9-inch simulator (`.github/workflows/ios.yml`). It runs on iOS 17 or later. Apple takes only uploads built with Xcode 26 or later.

## Put it on your phone

About ten minutes the first time. A free Apple ID is enough: the Debug build carries no push or app-group entitlement, so a personal team can sign it.

1. In Xcode: Settings, Components. Install the iOS platform if it is not there.
2. Xcode: Settings, Accounts. Add your Apple ID.
3. Open `apps/ios/Brnrd.xcodeproj`. Click the blue Brnrd project at the top left, then for each of the two targets, Brnrd and Share: Signing & Capabilities, Team, pick your name.
4. Plug the iPhone in with a cable and unlock it. Tap Trust on the phone.
5. On the iPhone: Settings, Privacy & Security, Developer Mode, on. It restarts.
6. In Xcode, choose your iPhone in the bar at the top, then press Run (the triangle, or Cmd R).
7. With a free Apple ID the first launch is refused. On the iPhone: Settings, General, VPN & Device Management, your Apple ID, Trust. Then open brnrd.
8. In the app, tap Sign in. A Safari sheet opens brnrd.dev (sign in with GitHub if it asks). Tap Connect iPhone: the sheet closes and the app opens on the board.

With a free Apple ID, the bundle id `fr.hugimuni.brnrd` belongs to the HugiMuni team, so change it in step 3 to something of your own, like `fr.hugimuni.brnrd.arseni`, and the Share one to the same plus `.share`.

A free-account install stops opening after seven days; press Run again to renew it. The board works, the conversation included. Alerts and the share sheet wait on the developer account below.

## What is not in this build

Live notifications and TestFlight need Arseni's Apple Developer account. Nothing here enrolls it.

- Team ID: HugiMuni's is `4T53KHM395`, set as `DEVELOPMENT_TEAM` on both targets; the same as `BRNRD_APNS_TEAM_ID` on the server.
- An APNs auth key: its key id as `BRNRD_APNS_KEY_ID`, and the `.p8` file base64-encoded as `BRNRD_APNS_PRIVATE_KEY_B64`.
- The bundle id `fr.hugimuni.brnrd` (the App Store Connect record) registered to that team, with the Push capability. The same string is `BRNRD_APNS_TOPIC`. The share extension is `fr.hugimuni.brnrd.share`.
- The app group `group.fr.hugimuni`, on both the app and the share extension. Without it, the share sheet can take a picture and then says so.
- A signing certificate. `aps-environment` in the app entitlement is `development`; an App Store export changes it to `production`. A Debug run registers a sandbox device token; a Release run (TestFlight or the store) registers a production one.
- A device or TestFlight to install it. A cable install from Xcode lasts seven days and still will not deliver notifications until the key and the topic are set on the server.

Alerts are switched off in the app itself (`Alerts.on` in `Brnrd/Notifications.swift`) until HugiMuni has a basis for sending push tokens to Apple in the US, as brnrd.dev/privacy says: the app asks for no notification permission and no push token, and Settings hides quiet hours. The entitlement stays, so switching them on is a new build and nothing in the account.

## Upload a build

Both ids, `fr.hugimuni.brnrd` and `fr.hugimuni.brnrd.share`, need the App Groups capability with `group.fr.hugimuni`, and the first needs Push Notifications and Sign in with Apple too (developer.apple.com, Identifiers). Then, with an Admin key from App Store Connect:

```sh
BRNRD_IOS_APPLE_SIGN_IN=1 sh apps/ios/archive.sh /tmp/Brnrd.xcarchive
xcodebuild -exportArchive -archivePath /tmp/Brnrd.xcarchive -exportOptionsPlist apps/ios/ExportOptions.plist \
  -exportPath /tmp/brnrd-export -allowProvisioningUpdates \
  -authenticationKeyPath <AuthKey_….p8> -authenticationKeyID <key id> -authenticationKeyIssuerID <issuer id>
```

`BRNRD_IOS_APPLE_SIGN_IN=1` puts Sign in with Apple in the build, the code and the entitlement both. The store build needs it; without it the archive has neither, and nothing warns you.

Every CI run also keeps its archive, made with that setting, as the `ios-archive` artifact (`Brnrd.xcarchive.tgz`, 14 days): unpack it and run only the second command to upload exactly what CI built from that commit, with no build on this Mac.

The second command signs in Apple's cloud and uploads to App Store Connect, where TestFlight and the store page pick the build up. It can create a certificate and profiles in the team's account.

Quiet hours hold a banner back only while the app is open. A locked phone still shows Apple's banner.

A picture the phone sends goes up with the letter. Pictures on incoming and resident letters are fetched from `GET /v1/loom/file/<sha>`, live from the home's blob store through the cloud's bounded RAM proxy. An offline home leaves the kind and size visible until the picture can be fetched.
