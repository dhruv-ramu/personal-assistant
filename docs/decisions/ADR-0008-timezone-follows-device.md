# ADR-0008: Home time zone follows the owner's devices

Status: accepted (2026-12-22). Owner request: "make home time zone set to wherever my location is".

- iOS/macOS already set the device zone from location, so no location permission is used. Each
  app reports `TimeZone.current` to `PATCH /v1/me/timezone` **only when its own zone changed**
  (or the first time), and again on `NSSystemTimeZoneDidChange` while running. A Mac left at home
  therefore never keeps overriding the phone the owner travels with: the last device whose zone
  changed wins.
- With "Follow my location" on (default, stored in `users.preferences_json`), `home_timezone`
  follows the reported zone; otherwise only `current_timezone` changes (the owner can pick a home
  zone explicitly). Changing home re-plans reminders under the schedule lock and bumps the
  schedule revision, so date-only deadlines, quiet hours that follow home, check-ins and Della's
  morning brief all use local time. Timed deadlines keep their own stored zones.
- Reversible: turn off "Follow my location" in Settings › Time zone.

Found while verifying: the Mac app ran `bootstrap()` in the `.task` of a transient "Starting…"
view, which SwiftUI cancelled when the phase flipped to paired — cancelling the profile request
and the first reminder sync. Bootstrap now runs once in its own unstructured task. Also, a
rejected sync cursor (left from a previous pairing) now restarts the offline cache instead of
failing forever, and pairing clears the old cache.
