# Della for Mac

`make mac-install` builds the Mac app and installs `/Applications/Della.app` (signed to run on this
Mac; no Apple Developer membership needed). It talks to the same Della server as your iPhone
(default `http://localhost:8000`, i.e. the Docker stack on this Mac) and pairs as its own device,
which you can revoke from Settings → Device sessions on either device.

## What's in it
- **Window** — sidebar with live counts: Today, Inbox, Upcoming, All Tasks, Waiting, Completed,
  Chat, Memory, People. Offline it shows your last-synced data, labelled.
- **Today** — counts at a glance, quick add (“What needs doing?” + No date / Today / Tomorrow /
  Next week, `!` for high priority), Needs attention with Acknowledge / Snooze, Due today, your
  plan, suggestions, Google Calendar (when connected), Mac calendar “Next up”, This week.
- **Tasks** — sortable table (task, due, priority, reminders, repeats, area), filter field,
  inspector with the full task detail, reminders and history; double-click to edit.
- **Chat / Memory / People** — the same features as on iPhone.
- **Quick Capture** — a floating window (⇧⌘N or from the menu bar): Return adds a task,
  ⌘Return asks Della instead (it can propose a task with a proper deadline).
- **Menu bar** — today's counts, quick add, clipboard capture, folder indexing (one folder you
  choose; nothing uploads until you click Send), Open Della.
- **Settings** (⌘,) — the same settings as iPhone, including integrations and device sessions.

## Keyboard
| Keys | Action |
|---|---|
| ⌘N | New task |
| ⇧⌘N | Quick Capture |
| ⌘1 … ⌘6 | Today, Inbox, Upcoming, All Tasks, Chat, Memory |
| ⌘↩ or Space | Complete selected tasks |
| ⌘R | Sync now |
| ⌥⌘I | Show/hide the inspector |

## By design
- The **iPhone is the alert device**; the Mac doesn't schedule duplicate notifications.
- Calendar and Contacts are read on the Mac only when you tap Connect, and never uploaded.
