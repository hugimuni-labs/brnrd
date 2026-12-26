#!/bin/sh
# Archives the store build: sh apps/ios/archive.sh /absolute/path/Brnrd.xcarchive [more xcodebuild arguments]
#
# Export signs an archive with what the archive's own signature asks for, and an unsigned archive asks for nothing:
# the build uploaded on 2026-12-15 went out without alerts and without the share sheet's app group. Xcode will not
# archive those entitlements without a profile, so they are signed in here, after it.
set -eu
out=$1
shift
entitlements=Brnrd/Brnrd.entitlements
if [ "${BRNRD_IOS_APPLE_SIGN_IN:-0}" = 1 ]; then
  apple_entitlements=$(mktemp "${TMPDIR:-.}/brnrd-apple-entitlements.XXXXXX")
  trap 'rm -f "$apple_entitlements"' EXIT
  cp "$(dirname "$0")/$entitlements" "$apple_entitlements"
  /usr/libexec/PlistBuddy -c 'Add :com.apple.developer.applesignin array'     -c 'Add :com.apple.developer.applesignin:0 string Default' "$apple_entitlements"
  entitlements=$apple_entitlements
  set -- "$@" SWIFT_ACTIVE_COMPILATION_CONDITIONS=APPLE_SIGN_IN
fi
cd "$(dirname "$0")"
# App Store Connect wants a higher build number at each upload of a version: the time, UTC.
xcodebuild -project Brnrd.xcodeproj -scheme Brnrd -configuration Release -destination 'generic/platform=iOS' \
  -archivePath "$out" CODE_SIGNING_ALLOWED=NO CURRENT_PROJECT_VERSION="$(date -u +%Y%m%d%H%M)" "$@" archive
app="$out/Products/Applications/Brnrd.app"
codesign -f -s - --entitlements Share/Share.entitlements "$app/PlugIns/Share.appex"
codesign -f -s - --entitlements "$entitlements" "$app"
