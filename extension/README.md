# Local Job Agent Companion

## Version 2: approved application handoff

Reload this extension in `chrome://extensions` after updating its files. Version 2 adds `activeTab` so the popup can check the posting URL when you invoke it. It adds no portal host permissions, content scripts, cookie access or scripting permissions.

1. Open a job in the dashboard, prepare its PDF, and approve the exact saved version.
2. In **Application companion**, select **Send approved packet to Chrome** and confirm per-job sharing of contact details and confirmed answers.
3. Open Job Agent's popup. In **Approved application handoffs**, select **Open posting**.
4. On that posting, reopen the popup and select **Load packet for this tab**. Download the approved PDF and use Copy for saved answers. Fill, upload and submit on the employer's site yourself.
5. After seeing the employer's confirmation, select **Record my submission**, verify the displayed resume/version, tick the confirmation checkbox, optionally enter its reference, and record it. This action also works after the employer redirects to a confirmation page. It is your confirmation, not a provider-verified receipt.

Only an explicitly queued task shares a packet. Full packet access/download checks its exact posting URL, approval, PDF fingerprint, pairing and 24-hour expiry. Downloaded bytes are checked again in the popup. Rotation, revoke, cancellation, changed files and replaced approval block access. Retried/concurrent confirmations write one submission event. Contact/answer values stay in popup memory rather than Chrome storage and are never automatically sent to a portal. The backend keeps the shared snapshot locally with handoff history.

Automatic form filling and auto-submit from the pasted v2 blueprint remain unavailable: `AGENTS.md` requires an official or explicitly authorized integration for those portal actions. Public Greenhouse/Lever discovery does not grant submission authorization.


This extension belongs to this project. You do not need to install AutoApply CV or provide it with your credentials.

## Install

1. Run the local backend on `127.0.0.1:8000` and dashboard on `127.0.0.1:3000` using the commands in the project's README. Docker is optional.
2. In Chrome, open `chrome://extensions` and enable **Developer mode**.
3. Select **Load unpacked** and choose `C:\Users\OrCon\Documents\gokul_saturam\job_tracker\extension`.
4. Open the dashboard and find **Browser companion**. Select your preferred portals and click **Save portals**.
5. Click **Create pairing key**, then **Copy key**.
6. Open **Job Agent Local Companion** from Chrome's extensions menu. Paste the key and click **Connect**.

The popup shows tracked roles, prepared CVs, confirmed submissions, recent jobs, and portal shortcuts. **Start search**, **Pause**, and **Stop** control the backend's public-feed monitor. Configure a supported RSS/Atom feed or public job API before starting; LinkedIn's homepage and job-search page are not feeds. Clicking **Review application** opens the selected job in your local dashboard. Portal shortcuts open only when clicked.

The local backend must stay running. Closing the popup does not stop the monitor. Pause prevents new automatic optimizer jobs from starting; an optimization already in progress can finish. Stop preserves the queue and stored records.

## Current submission capability

The popup accepts the local backend address shown in dashboard Connections. Use `http://127.0.0.1:8001/legacy` when running the API on port 8001, or `http://127.0.0.1:8000/legacy` for port 8000. The address and key are saved in Chrome only after a successful pairing check. Other hosts and ports are rejected before sending the key. Existing port-8000 pairings continue to work. After updating extension files, click **Reload** on its card in `chrome://extensions` and reopen the popup.

This extension does not read, fill, or submit portal forms. It has no content scripts and no access to portal pages, sessions, cookies, or passwords. The project has no authorized job-board submission connector. Selecting LinkedIn, Naukri, Indeed, or Glassdoor saves a preference and provides a shortcut; it does not connect automatic applications.

To add automatic submission, implement and validate a platform-authorized integration as described in `CHROME_EXTENSION_AUTO_APPLY_PLAN.md`. This limitation is required by repository instructions in `AGENTS.md`. A connector must confirm required answers, the approved exact resume version, user opt-in, and successful submission before recording Applied.

## Pairing and privacy

The pairing key is a local access credential; do not share it. SQLite stores its hash; Chrome stores the key in extension-local storage. The key reads limited queue metadata and controls discovery. Explicit per-job sharing also permits access to that approved PDF, contact details and confirmed answers under the checks above. It cannot access Google/Codex credentials or the full career-fact library. Creating a new key revokes the previous key and pending shares. **Revoke access** in the dashboard invalidates it immediately. **Disconnect this browser** removes its local copy.

## Credentials

Resume optimization uses the app's existing Codex CLI integration; check its readiness card in the dashboard. Google OAuth is optional for Drive, Sheets, and read-only Gmail. Upload the OAuth client JSON only in the existing Google integration section and authorize your own account. Google credentials do not authorize LinkedIn or other job portals. No additional credentials were supplied or imported as part of this extension change.

## Troubleshooting

- Connection error: keep the API running on port 8000 and select Refresh in the popup.
- Invalid key: create a replacement in the dashboard and reconnect.
- Missing endpoint/404: restart the Python backend to load this source change.
- Start fails: save a supported public feed/API in the dashboard first.
- Popup code changed: select Reload on the extension card in `chrome://extensions`.
