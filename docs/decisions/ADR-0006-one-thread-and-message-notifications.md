# ADR-0006: One continuous thread with Della; Messages-style notifications

Status: accepted (2026-12-22). Owner request: "one contiguous conversation… the default should be
an SMS-looking page… same notification features as iMessage". Reversible.

## 1. One thread
- `conversations.is_primary` (migration 0012) with a partial unique index: at most one primary
  thread per owner, safe under concurrent first use.
- `GET /v1/chat/thread` returns it, **adopting the owner's most recently used personal chat** the
  first time so nothing is lost; otherwise it creates one titled "Della".
- A turn sent without `conversation_id` in the personal domain joins the thread (was: create a new
  chat). Explicit `conversation_id` still works; other domains still start their own conversation.
- `GET /v1/chat/thread/messages` pages **all** of the owner's messages by `seq` across every
  conversation, filtered by device domains, so earlier separate chats read as older history.
- The model's context is still built per conversation (the thread), so older separate chats are
  visible to the owner but not re-sent to the model — no extra cost, no surprise context.
- The iOS chat list was removed; Della opens on the thread (iPhone tab 1, Mac sidebar top, ⌘1).

## 2. Notifications for Della's replies
- Posted by the app (local notifications, category `DELLA_MESSAGE`, id `della.msg.<message id>`,
  userInfo carries the message id only) when a finished reply arrives and the thread is not on
  screen in an active window. Inline **Reply** sends through the same idempotent outbox as the
  composer. Tapping opens the thread. Unread count drives the app/Dock badge; reading clears it
  and removes delivered message banners.
- Bookkeeping is `ThreadTracking` (pure, tested): the first page a device sees is history (never
  announced); each reply is announced once; polling never moves past a reply still being written.
- **Limit (honest):** there is no server push (APNs needs a paid Apple Developer account; see
  ADR-0003). The Mac app keeps running in the menu bar and polls every 20 s, so Mac banners are
  reliable. The iPhone posts banners while Della is open or briefly after it is backgrounded;
  replies that finish later show as unread badge/next-open, not as a lock-screen banner.

## 3. Reminder alerts on the Mac
- Optional (Settings › Notifications, default on): the Mac schedules the same reminder alerts as
  the iPhone with Acknowledge / Snooze. It **never sends schedule receipts**
  (`LocalNotificationCoordinator(sendsReceipts: false)`), so `local_schedule_confirmed` and
  notification attempts remain about the phone (Gate B2 rule: the server never claims a device
  was notified). Acknowledge/Snooze from the Mac use the same idempotent server actions.
