#!/bin/bash
set -eo pipefail

platform="$1"
case "$platform" in
  iOS)
    scheme=WebInspectorKitTests
    destination='generic/platform=iOS Simulator'
    ;;
  macOS)
    scheme=WebInspectorKit
    destination='platform=macOS,arch=arm64'
    ;;
esac
if [[ "$TEST_SUITE" == native ]]; then
  scheme=WebInspectorNativeBridgeTests
fi

derived_data="$RUNNER_TEMP/build-$platform"
xcodebuild build-for-testing \
  -workspace WebInspectorKit.xcworkspace -scheme "$scheme" \
  -destination "$destination" -disableAutomaticPackageResolution \
  -derivedDataPath "$derived_data" \
  -enableCodeCoverage NO ARCHS=arm64 ONLY_ACTIVE_ARCH=YES | tee "$RUNNER_TEMP/build-$platform.log"
python3 "$(dirname "$0")/prepare-xctestrun.py" "$derived_data/Build/Products" \
  | tee "$RUNNER_TEMP/prepare-$platform.log"
