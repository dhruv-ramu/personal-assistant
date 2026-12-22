# Google Calendar (read-only) — owner setup

Della's connector is built and tested against a fake Google. To use your real calendar you create
an OAuth client in **your own** Google Cloud project. Never paste the client secret into chat.

## 1. Google Cloud project (once, ~10 minutes)
1. Go to console.cloud.google.com → create a project (e.g. "Della personal").
2. **APIs & Services → Library** → enable **Google Calendar API**.
3. **APIs & Services → OAuth consent screen**: User type **External**; app name "Della"; your email
   as support and developer contact. Scopes: add `.../auth/calendar.readonly` only.
   Leave publishing status **Testing** and add your Google account under **Test users**.
4. **APIs & Services → Credentials → Create credentials → OAuth client ID**:
   type **Web application**; **Authorized redirect URI**:
   `https://dhruvs-macbook-air-2.tail5a1645.ts.net/v1/integrations/google_calendar/callback`
   (your Tailscale HTTPS address; your iPhone reaches it while Tailscale is on).
5. Copy the **Client ID** and **Client secret** into the repo-root `.env` (git-ignored):
   ```
   DELLA_GOOGLE_CLIENT_ID=...apps.googleusercontent.com
   DELLA_GOOGLE_CLIENT_SECRET=...
   DELLA_GOOGLE_REDIRECT_URI=https://dhruvs-macbook-air-2.tail5a1645.ts.net/v1/integrations/google_calendar/callback
   ```
6. `make up`, then in Della: **Settings → Integrations → Google Calendar → Connect (read-only)**.

## Know before you rely on it
- **Testing mode tokens expire after about 7 days** for this scope. Della then shows
  "Reconnect needed" instead of stale events. Publishing the app (and Google's verification) is a
  separate, later decision; for a personal-use app review Google's current exception rules first.
- UCSD Google Workspace accounts may block third-party apps; connect a personal account first.
- Della reads only the **primary** calendar, polls every 15 minutes (push needs a public server),
  never writes to your calendar, and deletes its copy when you disconnect.
- Events reach your iPhone's Today screen with "Synced N min ago"; if sync falls behind it says so.
