#!/bin/bash
# Builds "IPTV Downloader.app", to open the app from an icon like any other on the Mac.
# Usage: macos/build_app.sh [folder]        without a folder, it is left in dist/
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
name="IPTV Downloader"
bundle_id="io.github.eibidia.iptv-downloader"
version="$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' "$root/iptv_downloader/__init__.py")"
out="${1:-$root/dist}/$name.app"

if ! xcrun --find swiftc >/dev/null 2>&1; then
  echo "Apple's command line tools are missing. Install them with: xcode-select --install" >&2
  exit 1
fi
if [ -e "$out" ] && ! grep -q "$bundle_id" "$out/Contents/Info.plist" 2>/dev/null; then
  echo "There is something else at $out. Nothing has been touched." >&2
  exit 1
fi

work="$(mktemp -d "${TMPDIR:-/tmp}/iptv-downloader.XXXXXX")"
trap 'rm -rf "$work"' EXIT
app="$work/$name.app"
resources="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$resources/app/bin" "$work/AppIcon.iconset"

cp -R "$root/iptv_downloader" "$resources/app/"
find "$resources/app" \( -name __pycache__ -o -name .DS_Store \) -prune -exec rm -rf {} +
cp "$root/LICENSE" "$resources/"

echo "Compiling the AirDrop helper and drawing the icon..."
xcrun swiftc -O -module-cache-path "$work/cache" "$root/macos/airdrop.swift" -o "$resources/app/bin/airdrop"
xcrun swiftc -module-cache-path "$work/cache" "$root/macos/icon.swift" -o "$work/icon"
"$work/icon" "$work/AppIcon.iconset"
iconutil -c icns "$work/AppIcon.iconset" -o "$resources/AppIcon.icns"

cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$name</string>
  <key>CFBundleDisplayName</key><string>$name</string>
  <key>CFBundleIdentifier</key><string>$bundle_id</string>
  <key>CFBundleExecutable</key><string>iptv-downloader</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleInfoDictionaryVersion</key><string>6.0</string>
  <key>CFBundleShortVersionString</key><string>$version</string>
  <key>CFBundleVersion</key><string>$version</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.video</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>LSUIElement</key><true/>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
plutil -lint "$app/Contents/Info.plist" >/dev/null

cat > "$app/Contents/MacOS/iptv-downloader" <<'LAUNCHER'
#!/bin/bash
# Starts the app and leaves. If this kept running, a second double click would not open the browser again.
cd "$(dirname "$0")/../Resources/app" || exit 1
data="${IPTVD_DATA_DIR:-$HOME/Library/Application Support/IPTV Downloader}"
mkdir -p "$data" && chmod 700 "$data"
for python in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3 ""; do
  [ -x "$python" ] && "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null && break
done
if [ -z "$python" ]; then
  case "$(defaults read -g AppleLanguages 2>/dev/null | tr -d ' (\n"')" in
    es*) message="Necesita Python 3.9 o posterior. Puedes instalarlo con: brew install python" ;;
    *) message="It needs Python 3.9 or later. You can install it with: brew install python" ;;
  esac
  osascript -e "display alert \"IPTV Downloader\" message \"$message\"" >/dev/null
  exit 1
fi
# What it prints includes the key to get in, so only the errors are kept.
nohup "$python" -E -s -B -m iptv_downloader "$@" >/dev/null 2>>"$data/launcher.log" </dev/null &
LAUNCHER
chmod 755 "$app/Contents/MacOS/iptv-downloader"

xattr -cr "$app"
codesign --force -s - "$resources/app/bin/airdrop"
codesign --force -s - "$app"
codesign --verify --deep --strict "$app"

mkdir -p "$(dirname "$out")"
rm -rf "$out"
mv "$app" "$out"
echo "Done: $out"
