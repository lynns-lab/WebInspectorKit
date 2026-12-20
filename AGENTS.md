# Repository Guidelines

## Releases

- For an approved release, use [the release script](Scripts/release.py).
  Run `python3 Scripts/release.py start --help` for the required arguments.

## Testing

- Package tests can be run from Xcode through the shared `WebInspectorKit` scheme.
- Default validation command:

```sh
xcodebuild test \
  -workspace WebInspectorKit.xcworkspace \
  -scheme WebInspectorKit \
  -destination 'platform=iOS Simulator,name=iPhone 17,OS=latest'
```
