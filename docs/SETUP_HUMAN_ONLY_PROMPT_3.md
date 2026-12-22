# Prompt 3 — owner-only steps (iPhone reminders)

No API key and no paid Apple membership are needed for anything on this page. Never paste
passwords, keys or tokens into Claude Code.

## 1. Let the phone reach your Mac's Della server (once)
The phone can't use `localhost`. Use a private tunnel, not a public port:
1. Install Tailscale on the Mac and the iPhone and sign in to both with the same account.
2. On the Mac: `tailscale serve --bg 8000` (serves the local API over HTTPS on your tailnet only).
3. Note the `https://<mac-name>.<tailnet>.ts.net` address it prints.
4. In Della on the phone: on the pairing screen choose that server address, then pair with a code
   from `cd backend && uv run della admin pairing-code` (or `make pairing-code` with Docker).

## 2. Install the new build (free Personal Team)
1. `make ios-project`, open `apple/Della.xcodeproj`, select your iPhone 13, press Run.
2. Free provisioning expires after 7 days: re-run from Xcode weekly. **When it expires, no reminders
   fire at all** until you reinstall.

## 3. First real notification (2 minutes)
1. Della › gear › Notifications › **Allow iPhone alerts** → Allow.
2. Tap **Send a local test notification**. It should say iOS accepted it.
3. Close Della (swipe up) and wait ~2 minutes. Record in PROMPT_3_TEST_REPORT.md whether the banner
   appeared and made a sound.

## 4. Locked-phone and action test
1. Create a task due in ~70 minutes with Reminders = Minimal (fires 30 minutes before).
   Or set Default for timed tasks to Minimal first.
2. Lock the phone. When the alert appears, long-press it and try **Acknowledge**, then on another
   task **Snooze 15m** and **Open Task**.
3. Open Della: the reminder shows "Acknowledged"; the task is still open; the snoozed one fires again
   ~15 minutes later.

## 5. Offline test
1. With an alert scheduled, turn on Airplane Mode. The alert should still fire.
2. Acknowledge it from the notification. Open Della: "pending sync".
3. Turn Airplane Mode off and open Della: the pending count goes to zero.

## 6. Travel test
Settings › General › Date & Time › turn off Set Automatically › choose Kolkata. A task due at
4:00 PM Los Angeles time must still alert at the same moment (shown in the deadline's own zone).
Date-only tasks keep their date. Switch back afterwards.

## 7. Focus / Do Not Disturb
Turn on a Focus mode and note whether Della alerts are silenced (they should be unless you allowed
Della in that Focus). Della cannot and does not bypass Focus.

## Known limits (by design, not bugs)
- No remote push: tasks created on the server while the phone is offline alert only after the
  phone next syncs.
- If the Mac sleeps, the server pauses; alerts already registered on the phone still fire.
- Remote push (APNs) needs the paid Apple Developer Program; see PROMPT_4_CLAUDE_CODE.md.
