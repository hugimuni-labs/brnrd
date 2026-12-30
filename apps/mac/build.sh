#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
out=${1:-"$PWD/build"}
mkdir -p "$out"
out=$(cd "$out" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
app="$tmp/brnrd.app"
mkdir -p "$app/Contents/"{MacOS,Resources} "$tmp/AppIcon.iconset"
for arch in arm64 x86_64; do
    xcrun swiftc -O -parse-as-library -target "$arch-apple-macos14.0" Brnrd.swift Awake.swift -o "$tmp/$arch"
done
lipo -create "$tmp/arm64" "$tmp/x86_64" -output "$app/Contents/MacOS/brnrd"
for size in 16 32 128 256 512; do
    for scale in 1 2; do
        suffix=""
        if [ "$scale" = 2 ]; then suffix="@2x"; fi
        sips -Z $((size * scale)) ../ios/Brnrd/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png \
            --out "$tmp/AppIcon.iconset/icon_${size}x${size}${suffix}.png" >/dev/null
    done
done
iconutil -c icns "$tmp/AppIcon.iconset" -o "$app/Contents/Resources/AppIcon.icns"
cp setup.py ../../docs/public/install.sh "$app/Contents/Resources/"
cp Info.plist "$app/Contents/"
codesign --force --options runtime --sign "${MAC_IDENTITY:--}" "$app"
codesign --verify --strict "$app"
ditto -c -k --keepParent "$app" "$out/brnrd-mac.zip"
