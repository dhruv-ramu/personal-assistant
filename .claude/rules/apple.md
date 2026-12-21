# Apple rules (apple/**)
- Swift 6 language mode; code must build with `make test-swift` and `make ios-build` with no warnings.
- Views never see tokens; all HTTP goes through `DellaAPI`. Refresh token only in Keychain.
- No dead buttons: unavailable features open `FeatureLaterSheet` naming the gate.
- Never show "connected", "sent" or "delivered" unless the server confirmed it.
- Keep iOS-only modifiers behind `#if os(iOS)` so the package still typechecks on macOS.
- Preview/demo data is synthetic and labelled "[Sample]" or "Demo".
