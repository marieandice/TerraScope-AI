#!/usr/bin/env bash
set -euo pipefail

if [[ "$(uname -s)" != Darwin ]]; then
  echo "This device build requires the macOS runner's Xcode and iPhone SDK." >&2
  exit 1
fi

output="${1:?Provide a new absolute output directory}"
build_number="${2:?Provide a positive build number}"
[[ "$output" == /* && ! -e "$output" && "$build_number" =~ ^[1-9][0-9]*$ ]]
cd "$(dirname "$0")"

# The unsigned IPA ships only the native shell and lets the user configure HTTPS on-device.
node -e 'const c = require("./ios/App/App/capacitor.config.json"); if (c.server) process.exit(1)'
mkdir -p "$output/Payload"
xcodebuild -version
xcodebuild -project ios/App/App.xcodeproj -scheme App -configuration Release \
  -destination 'generic/platform=iOS' -sdk iphoneos -derivedDataPath "$output/build" \
  CODE_SIGNING_REQUIRED=NO CODE_SIGNING_ALLOWED=NO CODE_SIGN_IDENTITY= \
  ARCHS=arm64 TARGETED_DEVICE_FAMILY=1 CURRENT_PROJECT_VERSION="$build_number" build

product="$output/build/Build/Products/Release-iphoneos/App.app"
executable="$(/usr/libexec/PlistBuddy -c 'Print CFBundleExecutable' "$product/Info.plist")"
/usr/bin/xcrun lipo -verify_arch arm64 "$product/$executable"
/usr/bin/xcrun vtool -show-build "$product/$executable" | grep -E 'platform[[:space:]]+IOS$'
[[ ! -e "$product/embedded.mobileprovision" ]]
ditto "$product" "$output/Payload/TerraScopeAI.app"
ditto -c -k --norsrc --keepParent "$output/Payload" "$output/TerraScopeAI.ipa"
unzip -tq "$output/TerraScopeAI.ipa"
echo "Unsigned IPA: $output/TerraScopeAI.ipa"
