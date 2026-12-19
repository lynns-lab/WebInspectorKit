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
settings=()
if [[ -n "${XCODE_RUNNER_PUBLIC_CACHE:-}" ]]; then
  settings=(COMPILATION_CACHE_ENABLE_CACHING=YES COMPILATION_CACHE_CAS_PATH="$XCODE_RUNNER_PUBLIC_CACHE")
fi

xcodebuild build-for-testing \
  -workspace WebInspectorKit.xcworkspace -scheme "$scheme" \
  -destination "$destination" -disableAutomaticPackageResolution \
  -derivedDataPath "$derived_data" \
  -enableCodeCoverage NO ARCHS=arm64 ONLY_ACTIVE_ARCH=YES \
  "${settings[@]}" | tee "$RUNNER_TEMP/build-$platform.log"
python3 "$(dirname "$0")/prepare-xctestrun.py" "$derived_data/Build/Products" \
  | tee "$RUNNER_TEMP/prepare-$platform.log"
