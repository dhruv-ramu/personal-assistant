# Wireframes → implementation map (Gate A)

Source wireframes: PROMPT_1 §E (E1–E8). Implemented in `apple/DellaKit/Sources/DellaUI/`.

| Screen | File | Implemented states | Honest placeholders |
|---|---|---|---|
| E1 Today | `TodayView.swift` | loading skeleton, error + retry, empty, offline banner, demo banner, attention count | Next up = "No connected calendar yet"; Voice/Photo open Gate B sheet |
| E2 Chat | `ChatView.swift` | user/assistant bubbles, timestamps, "Mock model" tag, pending sync, failed + retry, proposal card confirm/dismiss/saved, copy | `+` and 🎤 open Gate B sheet |
| E3 Tasks | `TasksView.swift` | Today/Upcoming/All, add task (none/date/date+time, domain), detail with origin/history/reminders, complete/reopen, conflict reload | No Snooze button (Gate B) |
| E4 Memory | `OtherScreens.swift` | empty state, disabled categories, explanation of future result fields | Search disabled until Gate C |
| E5 People | `OtherScreens.swift` | "Contacts not yet connected", Learn about permissions | Never requests Contacts permission |
| E6 Settings | `OtherScreens.swift` | device + server, integrations (all "Not connected"), notification readiness, device sessions with revoke, sign out | "Test local notification" opens Gate B sheet |
| E7 Pairing | `PairingView.swift` | code entry, server URL (HTTPS or loopback only), invalid/expired/used code, rate limit with minutes, revoked banner, invalid certificate, offline | — |

Components (E8): `PriorityTaskCard`, `NextEventCard`, `SourceStatus`, `MessageBubble`,
`ActionProposalCard`, `EmptyState`, `ErrorBanner`, `OfflineBanner`, `LoadingSkeleton`,
`FeatureLaterSheet` — system font and semantic colours, teal accent, 44 pt targets, VoiceOver labels.

Previews: every screen has a `PreviewProvider` using `AppModel.demo()` (synthetic "[Sample]" data
through `FixtureTransport`). Verified in the iPhone 17e simulator by `make ios-uitest`; screenshots in `docs/screenshots/`.
Still to review manually: light/dark, largest Dynamic Type, VoiceOver pass on each
tab, offline (airplane mode) send → pending → reconnect → sent.
