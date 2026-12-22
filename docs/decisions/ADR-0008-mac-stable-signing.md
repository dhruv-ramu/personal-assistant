# ADR-0008: Mac app may be signed with a stable local identity

## Status
Accepted (2026-12-22)

## Context
The Mac app was always ad-hoc signed (`CODE_SIGN_IDENTITY = -`). Its refresh token lives in the
login keychain (`app.della.credentials`), and macOS ties a keychain item's "Always Allow" to the
app's designated requirement. An ad-hoc build's designated requirement is its cdhash, which changes
on every rebuild, so the owner was asked for the keychain password after each build.

## Decision
The Mac targets read `DELLA_MAC_SIGN_IDENTITY` and `DELLA_MAC_TEAM` from `Signing.xcconfig`.
The committed defaults keep ad-hoc signing (`-`, no team), so clean checkouts build without an
account. A developer's git-ignored `Local.xcconfig` can set
`DELLA_MAC_SIGN_IDENTITY = Apple Development` and `DELLA_MAC_TEAM = $(DEVELOPMENT_TEAM)`. The
designated requirement then names the bundle id and certificate, and stays the same across rebuilds.
Signing stays Manual, so no provisioning profile is fetched. The existing entitlements (sandbox,
network client, calendars, contacts, user-selected files) need none.

## Consequences
- After one more "Always Allow", the keychain stops prompting across rebuilds.
- iOS builds (`make ios-build`, `CODE_SIGNING_ALLOWED=NO`) are unchanged.
- No credentials or team id are committed.

## Reversibility
Delete the two lines from `Local.xcconfig` (or set them back to `-` and empty) and rebuild.
