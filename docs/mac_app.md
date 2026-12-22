# Della for Mac

`make mac-install` builds the Mac app and installs `/Applications/Della.app` (signed to run on this
Mac; no Apple Developer membership needed). It talks to the same Della server as your iPhone
(default `http://localhost:8000`, i.e. the Docker stack on this Mac) and pairs as its own device,
which you can revoke from Settings → Device sessions on either device.

## What's in it
- **Della (the default view)** — one continuous conversation, like Messages: blue bubbles for you,
  grey for Della, time headers, a typing indicator, "Delivered", Return to send. It is the same
  thread as on your iPhone; earlier separate chats appear as older history.
- **Window** — sidebar with live counts: Della (unread badge), Today, Inbox, Upcoming, All Tasks,
  Waiting, Completed, Memory, People. Offline it shows your last-synced data, labelled.
- **Today** — counts at a glance, quick add (“What needs doing?” + No date / Today / Tomorrow /
  Next week, `!` for high priority), Needs attention with Acknowledge / Snooze, Due today, your
  plan, suggestions, Google Calendar (when connected), Mac calendar “Next up”, This week.
- **Tasks** — sortable table (task, due, priority, reminders, repeats, area), filter field,
  inspector with the full task detail, reminders and history; double-click to edit.
- **Memory / People** — the same features as on iPhone.
- **Quick Capture** — a floating window (⇧⌘N or from the menu bar): Return adds a task,
  ⌘Return asks Della instead (it can propose a task with a proper deadline).
- **Menu bar** — today's counts, quick add, clipboard capture, folder indexing (one folder you
  choose; nothing uploads until you click Send), Open Della.
- **Settings** (⌘,) — the same settings as iPhone, including integrations and device sessions.

## Keyboard
| Keys | Action |
|---|---|
| ⌃⌥Space (any app) | Quick Capture panel (toggle in Settings › Notifications) |
| ⌘F (in Della) | Search the conversation |
| ⌘N | New task |
| ⇧⌘N | Quick Capture |
| ⌘1 … ⌘6 | Della, Today, Inbox, Upcoming, All Tasks, Memory |
| ⌘↩ or Space | Complete selected tasks |
| ⌘R | Sync now |
| ⌥⌘I | Show/hide the inspector |

## From any app
- **Services menu**: select text anywhere, then right-click › Services › **Send to Della** (posts it
  in your conversation) or **Add as Della Task** (first line = title, the rest = notes).
- In the conversation: right-click a message for tapbacks, **Pin**, and Copy. 👍 on a proposal
  confirms it; ✅ on an overdue nudge completes that task (after you confirm).

## Notifications (like Messages)
- Della's replies arrive as banners with **Reply** while Della is running (closing the window
  keeps it in the menu bar). Unread replies badge the Dock icon and the sidebar.
- **Reminder alerts on this Mac** (Settings › Notifications, on by default): the same reminders
  as your iPhone, with Acknowledge and Snooze. Your iPhone stays the device Della reports reminder
  delivery for (ADR-0006).

## By design
- Calendar and Contacts are read on the Mac only when you tap Connect, and never uploaded.
