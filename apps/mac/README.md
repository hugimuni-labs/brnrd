# brnrd for Mac

The [iPhone app](../ios/README.md) shares a public setup URL. It contains no account information. A new Mac runs the bundled [installer](../../docs/public/install.sh) after consent. It needs Git, may prompt for Apple Command Line Tools, and installs OpenCode for the free model. The first run downloads these dependencies using the same network trust model as CLI setup. Review that path before releasing.

The Mac shows a short-lived proof as a QR and text. Scanning fills the field. Only tapping Connect approves it. The poll secret and daemon credential stay on the Mac. The local service starts at login and the app opens its loopback board. Approving a Mac does not grant cloud board consent. A running local board reopens without another setup. The helper declines to adopt an unrelated existing home.

## Availability

“Keep awake while plugged in” is off by default. Change it in setup or the Availability menu. Leave the app running and the lid open. The display can sleep. The preference persists across launches, but quitting the app ends the assertion even if the login service continues. No system settings change.

## Preview

On a Mac with Xcode run `./build.sh` here. Unzip `build/brnrd-mac.zip` locally. This ad hoc preview targets macOS 14+ on Apple silicon and Intel. Do not distribute it. To test a fresh install use a clean Mac account, a server containing the Apple-only sender fix and an updated iPhone build. The phone must use the account you intend to pair. Check that the first letter reaches the board once and the reply reaches the phone. Quit and reopen the Mac app to verify the existing board returns.

## Distribution

1. Deploy the relay and server changes first. Run the Apple-only integration test in [test_apple_signin.py](../../tests/test_apple_signin.py).
2. Set `MAC_IDENTITY` to the Developer ID Application identity and `NOTARY_PROFILE` to a configured notarytool keychain profile. Run `./release.sh`. Test the stapled archive on a second Mac.
3. Publish the verified archive as `brnrd-mac.zip` on a GitHub release tagged `mac-v0.1.0`. Set the corresponding frontend build argument `VITE_MAC_RELEASE=mac-v0.1.0` and check the download from /mac on a clean browser. Without a release tag, the page displays the preview status.
4. Only then ship the iPhone build that shares this page. Keep manual pairing available for older phones and Linux.
