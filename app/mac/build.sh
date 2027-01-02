#!/bin/bash
# Build NXRemaster.app (native SwiftUI macOS 14+ app).
# Usage:
#   bash app/mac/build.sh [--no-install] [--app-dir DIR] [--payload DIR]
#
#   --payload DIR   the app to give to others: DIR is what tools/bundle_mac.py made, and the app then needs nothing else on
#                   the Mac it runs on. Without it the app uses this checkout.
#
# Output:
#   app/mac/build/NXRemaster.app
#   /Applications/NXRemaster.app (unless --no-install is passed)
set -euo pipefail

MAC="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$MAC/../.." && pwd)"
BUILD="$MAC/build"
APP_NAME="NXRemaster.app"
APP="$BUILD/$APP_NAME"
ICON_SRC="$ROOT/docs/img/icon.png"

INSTALL=true
APP_DIR="/Applications"
PAYLOAD=""

while [ $# -gt 0 ]; do
  case "$1" in
    --no-install)
      INSTALL=false
      shift
      ;;
    --app-dir)
      APP_DIR="$2"
      shift 2
      ;;
    --payload)
      PAYLOAD="$2"
      shift 2
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

# Copy Info.plist and stamp the repo path so the app finds tools/launcher.py reliably.
cp "$MAC/Support/Info.plist" "$APP/Contents/Info.plist"
if [ -n "$PAYLOAD" ]; then
  cp "$PAYLOAD/payload.tar.xz" "$PAYLOAD/payload.id" "$APP/Contents/Resources/"
  /usr/libexec/PlistBuddy -c "Set :NXRemixRepoPath ''" "$APP/Contents/Info.plist"
else
  /usr/libexec/PlistBuddy -c "Set :NXRemixRepoPath $ROOT" "$APP/Contents/Info.plist"
fi

# Build AppIcon.icns from docs/img/icon.png across all standard iconset sizes.
if [ ! -f "$ICON_SRC" ]; then
  echo "Missing icon source: $ICON_SRC" >&2
  exit 1
fi

ICONSET="$BUILD/AppIcon.iconset"
rm -rf "$ICONSET"
mkdir -p "$ICONSET"

make_icon_size() {
  local px="$1"
  local name="$2"
  sips -z "$px" "$px" "$ICON_SRC" --out "$ICONSET/$name" >/dev/null
}

make_icon_size 16   "icon_16x16.png"
make_icon_size 32   "icon_16x16@2x.png"
make_icon_size 32   "icon_32x32.png"
make_icon_size 64   "icon_32x32@2x.png"
make_icon_size 128  "icon_128x128.png"
make_icon_size 256  "icon_128x128@2x.png"
make_icon_size 256  "icon_256x256.png"
make_icon_size 512  "icon_256x256@2x.png"
make_icon_size 512  "icon_512x512.png"
make_icon_size 1024 "icon_512x512@2x.png"

iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"

# Compile SwiftUI app.
swiftc -O -swift-version 5 -parse-as-library -target arm64-apple-macos14.0 \
  -framework AppKit -framework SwiftUI -framework GameController \
  "$MAC"/Sources/*.swift \
  -o "$APP/Contents/MacOS/NXRemaster"

# Ad-hoc sign and touch bundle so Finder/Dock caches pick up AppIcon.icns immediately.
codesign --force --sign - "$APP" >/dev/null
touch "$APP"

echo "Built $APP"

if [ "$INSTALL" = true ]; then
  mkdir -p "$APP_DIR"
  DEST="$APP_DIR/$APP_NAME"
  rm -rf "$DEST"
  cp -R "$APP" "$DEST"
  codesign --force --sign - "$DEST" >/dev/null
  touch "$DEST"
  echo "Installed $DEST"
fi
