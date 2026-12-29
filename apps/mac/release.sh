#!/bin/bash
# Produce a stapled archive locally. This never publishes a release.
set -euo pipefail
cd "$(dirname "$0")"
: "${MAC_IDENTITY:?Set the Developer ID Application identity}"
: "${NOTARY_PROFILE:?Set the notarytool keychain profile}"
[[ "$MAC_IDENTITY" == "Developer ID Application: "* ]] || exit 2
out=${1:-"$PWD/build"}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
./build.sh "$tmp"
xcrun notarytool submit "$tmp/brnrd-mac.zip" --keychain-profile "$NOTARY_PROFILE" --wait
ditto -x -k "$tmp/brnrd-mac.zip" "$tmp/unpacked"
app="$tmp/unpacked/brnrd.app"
xcrun stapler staple "$app"
xcrun stapler validate "$app"
spctl --assess --type execute --verbose "$app"
mkdir -p "$out"
ditto -c -k --keepParent "$app" "$out/brnrd-mac.zip"
