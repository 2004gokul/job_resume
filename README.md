# Local Job Agent

A local-first job search application. A Next.js dashboard talks to a FastAPI service, which hosts the existing job workflow, SQLite database, APScheduler monitor, and Codex optimization queue. The Docker Compose setup stores its data in local folders and exposes the dashboard and API on this computer only.

## Current workflow and one-command local start

### LinkedIn job alerts through Gmail

The Gmail job-alert importer uses the existing authorized Google connection and read-only Gmail scope. In **Sources** or **Connections**, turn on **Automatically import LinkedIn job alerts**. While the job scanner is Running, it checks every five minutes. **Import now** requests one check even while the scanner is stopped. This is separate from employer-response Gmail tracking and the Sheets/Drive background-sync toggle.

Create LinkedIn email alerts for your roles/location first. The importer searches only supported LinkedIn job-alert senders in the last 14 days, excludes spam/trash, parses HTML/plain-text cards locally and never opens LinkedIn pages, remote images or attachments. It processes up to three 25-message pages per check with a persistent continuation token. Message IDs are tracked per Google account; LinkedIn job IDs deduplicate cards across emails and existing manual jobs. Changing filters rechecks cached cards without rereading the full email. Pairing credentials and Google tokens are never put in job URLs; LinkedIn tracking parameters are discarded.

Role/related-IT matching, known location and stated experience filters apply. Senior titles are skipped when your maximum experience is two years or less. Most alerts omit complete requirements: these provisional jobs appear in **Opportunities → Needs description**, with fit/resume scores pending. The minimum-fit threshold cannot truthfully be verified from a short card. Open a job, paste the full posting, confirm it is complete, then save and review/freeze requirements before generating or optimizing a resume. Imported alerts never prove submission, change an existing application's status or automatically queue incomplete resume packets. Actual job-alert importing needs no new credentials when the current Gmail permission and API are available.

Importer settings are in SQLite `app_settings.gmail_job_alerts`; processed-card metadata and outcomes are in `gmail_alert_messages`; scan logs and skip counts use the existing Activity archive. No full email or attachment is stored by this importer. LinkedIn alerts are delivered on LinkedIn's schedule, so checking Gmail every five minutes does not make LinkedIn alerts real-time. The computer/backend must remain running.


Search now defaults to **Include related IT & software roles** in Sources. Selected roles also match common engineer/developer alternatives and compound titles; related roles such as platform, DevOps, QA and database roles still pass the saved experience/location/fit checks. This is local rule-based discovery, not a Codex call per listing. Candidate-fit estimates can recognize responsibility topics when at least two named technologies are all supported by verified evidence, and report those topic matches separately. This does not add claims or increase a saved resume's score. Leadership, years, credentials and mandatory gaps are not inferred from topic overlap.

Experience extraction considers candidate-experience context rather than every “X years” phrase, ignores company-history figures and preferred-only experience, and logs separate requirement mentions instead of inventing a combined range. Missing experience remains unknown. The existing minimum/maximum experience and fit thresholds remain in force. Activity shows counts of checked, title-skipped, experience-skipped and fit-skipped listings for new structured scan logs.


The version 2 companion adds an **approved application handoff**. In a job's Resume preview, approve a PDF, choose **Send approved packet to Chrome**, and confirm sharing for that job. Reload the extension, open its popup, select Open posting, then Load packet for this tab to download the exact PDF and copy saved answers. Upload/fill/submit manually on the employer site. After employer confirmation, record your manual submission in the popup; the tracker and Sheets outbox retain the exact version, score and fingerprint. Confirmation retries are deduplicated. Handoffs expire after 24 hours and can be cancelled; pairing rotation revokes pending access. See [extension v2 instructions](extension/README.md).

This implements the permitted manual handoff portions of the supplied v2 plan. Browser autofill/automatic submission remains unavailable without a platform-authorized integration. The extension has no portal scripts or portal host permissions. Its `activeTab` permission checks the URL on which you invoke the popup. Pairing credentials stay on the local backend connection.

SQLite migrations add persisted pipeline/opened metadata, immutable keyword snapshots, structured scan counts and `application_handoffs`. Old records and files remain; historical rows lacking snapshots are not assigned invented scores. The legacy routes use the existing Flask compatibility layer under FastAPI; IDs remain strings and existing profile/answer field names are retained.

With Python and frontend dependencies installed, run this from the project root:

```powershell
.\start-app.ps1
```

This starts the backend on **8001** and dashboard on **3001** in hidden processes and opens the dashboard after both respond. Running it again reuses healthy services. Stop launcher-owned services with `.\start-app.ps1 -Stop`; it checks each recorded PID, executable, creation time and project before terminating its process tree. It never kills an arbitrary port owner. Independently started services remain running. Private startup logs and process metadata are in `data/launcher/`. The launcher uses the local Next.js development server, not public production hosting. `-NoBrowser` starts without opening a browser.

The dashboard now guides **Profile & CV → Public sources → AI tailoring → Your review → Apply & track**. A readiness checklist keeps the saved resume filename visible. The scanner header offers Running/Stopped, reports Draining while active work finishes, and can cancel a running optimization. Google background sync has its own saved sidebar toggle; stopping the scanner does not disable it.

In Sources, **Add company board** builds/tests Greenhouse, Lever or RSS URLs before adding a draft source. Click **Save preferences** to persist the draft. **Test 1 job** is a no-write, no-AI matching preview; it sends no application. Opportunities has stage filters. Resume review includes saved version pills, export checks, verified/missing keyword chips, copyable answers and Windows Explorer reveal. Adding evidence requires an actual description, source and user confirmation; re-optimization rebuilds the packet with those facts.

New version files have distinct immutable copies with clean filenames. Four saved export checks report text structure markers, standard headings, known acronym expansions and filenames. These are heuristics, not proof of visual PDF layout or employer ATS compatibility. Existing versions are preserved and checks are filled when inspected. Recent unoptimized public-feed jobs from the last 24 hours are recovered while the scanner is enabled and Codex is ready, within the daily cap; repeated checks do not enqueue the same job twice. Interrupted source scans are marked interrupted on worker startup rather than appearing to run forever.

No LinkedIn submission connector is installed. Applications still use the reviewed resume and a manual employer-site submission. See [the full status and start guide](PROJECT_STATUS_AND_START_GUIDE.md).

## Run locally with Docker Desktop

Open PowerShell in this project folder. Start Docker Desktop, then run:

```powershell
docker compose up --build -d
docker compose ps
```

Open <http://localhost:3000>. The API health check is <http://localhost:8000/healthz>. Follow logs with `docker compose logs -f job-agent-api` or `docker compose logs -f job-agent-ui`; stop the services with `docker compose down`.

The containers restart while Docker Desktop is running. The worker checks configured feeds at the selected interval (15 minutes minimum; default 30 minutes), and continues the SQLite-backed optimization queue. Monitoring stops when Windows or Docker is stopped and resumes when the containers restart. This is local continuous operation, not an always-on service after shutdown. Keep the computer plugged in and prevent sleep if it should monitor overnight.

Data and generated files persist in `data/`, `profile/`, and `applications/`. These folders contain private data and are excluded from Git. The Codex CLI reads the host's `~/.codex` directory mounted read-only into the API container. The UI container does not receive Codex credentials. The normal local Compose file binds app ports to loopback. Use the Oracle overlay below for remote access; it puts Caddy in front of the app, enables HTTPS, and requires a username and password.

### Run the current dashboard locally without Docker

For everyday local backend startup, run `.\start-backend.ps1` from this folder. It selects this project's `.venv`, pins the application directory, binds port 8000 to loopback, and reloads Python code changes automatically. If another backend or container already occupies port 8000, stop that instance first. Keep this terminal open while using the app.

For backend port 8001, use `.\start-backend.ps1 -Port 8001`. The script sets the matching Google callback to `http://localhost:8001/legacy/api/google/callback`; register that exact URI in the OAuth client. Set the UI's `NEXT_PUBLIC_API_BASE` to `http://127.0.0.1:8001/legacy` before starting the UI. The companion extension still uses its separately configured API address.

Keep the Docker files if you want them later. For a local Python/Next.js run, first stop Compose so ports 3000 and 8000 are free:

```powershell
docker compose down
```

In PowerShell terminal 1, from the project folder, install the Python requirements once and start the local API/worker:

```powershell
cd C:\Users\OrCon\Documents\gokul_saturam\job_tracker
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:JOB_TRACKER_UI_ORIGIN = "http://127.0.0.1:3000"
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

In PowerShell terminal 2, start the Next.js dashboard:

```powershell
cd C:\Users\OrCon\Documents\gokul_saturam\job_tracker\frontend
npm ci
$env:NEXT_PUBLIC_API_BASE = "http://127.0.0.1:8000/legacy"
npm run dev -- --hostname 127.0.0.1 --port 3000
```

Open <http://127.0.0.1:3000>. Keep both terminals open while using the app; closing the API terminal stops the worker. Stop each process with `Ctrl+C`. To use the older Flask-only page instead, run `python app.py` from the project root; it uses port 5000 and does not start the Next.js dashboard. Do not run both app modes against the same data directory at the same time.

The local API also accepts dashboard connections from port 3001. If you run the UI there, create the companion pairing key from that dashboard so extension review links open the same port. Restart the backend after changing its source code. A `Failed to fetch` message means the browser could not complete its backend request; check that the API is running on port 8000 and refresh the page after restarting it.

Your saved professional summary is the source text. Resume packets select and order relevant source sentences for each job. Codex optimization can further tailor the summary using verified career evidence, without changing the saved profile or master resume. Save only accurate, confirmed background details.

### Dashboard pages

The sidebar separates everyday work from setup. Overview (`/`) shows real queue totals and search controls. Opportunities (`/jobs`) has search, status filters, and the add-job form. Resume studio (`/resume`) keeps the master upload, source history, and links to tailored packets. Each opportunity opens a review page with separate tabs for the saved resume preview, requirements, version history, screening answers, and application status.

Application answers (`/answers`) retains the guided questions and saved responses. Activity (`/activity`) includes the log archive and restore controls. Search preferences (`/search`) contains feeds, roles, filters, and optimization settings. Connections (`/connections`) contains Google and Chrome pairing; Profile & settings (`/settings`) contains career details and service readiness. The sidebar becomes a menu on small screens. Existing dashboard hash links redirect to the corresponding pages.

These pages use the existing SQLite records and local storage folders; the redesign does not reset saved data or require a migration. Save confirms persistent changes, Cancel restores the saved profile/preferences, and leaving with unsaved form edits prompts before discarding them. Resume previews show extracted text from the selected saved file; downloads return that exact version and reject a file whose fingerprint changed. The preview is a reading view rather than an exact PDF layout.

Every page includes compact Codex, Google, Chrome, and submission status indicators. Failures show a red icon; select an indicator for Manage/Retry actions. Setup instructions and error details are collapsed. Chrome is marked Active only after a valid paired snapshot within 45 seconds; a saved key alone shows Paired. Submission stays Not configured until an authorized adapter is installed.

Connection indicators and setup cards share one status request every 30 seconds while the tab is visible. Codex checks are cached for 30 seconds when ready and 5 seconds otherwise; Retry bypasses that cache. Settings/profile pages load their saved data on entry, and other workspace pages refresh at 30-second intervals while visible. Editing a field is preserved during refresh.

Unsupported portal URLs and private/local addresses are rejected before discovery preferences are saved or monitoring starts. Pause and Stop remain available for older saved configurations. Google operations are serialized within the single backend process; credential and token JSON files are replaced atomically, and concurrent refresh requests reuse the first refreshed token. Continue running one backend worker against the data directory.

## First-time setup

The project now includes a Chrome companion in `extension/`. It displays the SQLite job queue, portal shortcuts, and public-feed Start/Pause/Stop controls. Follow [the extension installation instructions](extension/README.md) to load and pair it. It does not fill or submit job-site forms; no authorized submission connector is installed.

1. Upload a text-based PDF, DOCX, TXT, or Markdown master resume. The original is kept in `profile/private/`; extracted evidence starts unverified. Review it and mark it verified before it can enter generated packets. Scanned PDFs need OCR first.
2. Add search preferences and permitted public job sources. The worker supports public RSS/Atom feeds and supported Greenhouse/Lever public job APIs. Sources are not preconfigured. Job boards without a permitted API/feed are not searched by this app.
3. Save your confirmed application answers once. Start, pause, or stop monitoring from the dashboard. Each run logs fetched listings, matches, filters, duplicates, and source errors. Add a job manually if you have its description or public URL.
4. Open a job, review and freeze the extracted requirements, then prepare and optimize its resume. Up to three evidence-checked rounds are used. Approve the exact version you reviewed; each version keeps its own file fingerprint and match estimate.
5. When an application is actually submitted, record the selected resume version and date. The tracker stores the score snapshot for that exact file and syncs it to Sheets/Drive when Google is authorized. CSV remains available without Google access.

Automatic optimization uses only verified evidence, preserves the uploaded master resume (prior uploads are archived locally), caps automatic runs at 10 per day, and stops after at most three passes. It cannot add unsupported experience, employers, dates, skills, or results. If it cannot honestly reach the target, review the match and gaps instead of treating the threshold as guaranteed. Saved answers are reused only after user confirmation; AI-generated new answers remain drafts until confirmed.

## Connect Google Drive, Sheets, and Gmail

This is optional and requires an OAuth client you create in Google Cloud. There is no API key or paid hosting included. In Google Cloud, enable the Google Sheets, Drive, and Gmail APIs; configure an OAuth consent screen for your account; create a **Web application** OAuth client; add the redirect URI below; download the client JSON as `credentials.json`; then upload it in the dashboard and click **Authorize Google**. The redirect URI used by the app is:

```text
http://localhost:8000/legacy/api/google/callback
```

The app asks Google for Sheets access, Drive file access, and read-only Gmail access. It never sends email. Do not upload an API key, your Google password, or a service-account key in place of the OAuth client JSON. For an OAuth app in Testing mode, add your Google account as a test user.

After authorization, the app creates a tracker spreadsheet and Drive folder, then periodically upserts tracker rows by stable Job ID and uploads the master resume and job-specific resume versions. The sheet includes the submitted version ID, score snapshot, and file fingerprint. Turn on Gmail monitoring only if desired. Gmail access is read-only; recent messages are deduplicated and matched only when a unique company and already-submitted application are found. Ambiguous messages remain for review. The app never sends or replies to email. Google API/consent configuration and access depend on Google's current account and project rules.

OAuth client credentials and tokens are stored in `data/credentials.json` and `data/token.json`, which are excluded from Git. Disconnecting removes the local token. If integration setup is unavailable, the tracker CSV remains usable.

The Google panel displays the saved credentials filename/date, whether authorization is stored, and whether the connection is active. The browser's file picker clears after saving or reopening; use this status panel to check stored setup. A complete OAuth client JSON can keep its downloaded filename when uploading; the app stores its local copy as `data/credentials.json`. Saving the client JSON and authorizing a Google account are separate steps. Metadata, tracker links, and Google preferences persist under the SQLite `app_settings` key `google_workspace`; secrets are not returned to the dashboard.

Google sign-in keeps its PKCE verifier, callback URI, client fingerprint, and creation time in the pending SQLite attempt. The callback restores the same verifier and URI, consumes the attempt once, and rejects attempts older than 15 minutes or made with replaced client credentials. After updating an older backend, start a fresh authorization from Connections; previously issued callback links cannot be reused. The status endpoint reports `oauth_flow_version: 2` when the updated flow is running.

Profile details, search preferences, saved answers, jobs, and discovery runs are persisted in the local SQLite database. Removing a scan log from the dashboard archives it from the default view; the full scan and its messages remain in SQLite and can be restored from **Show archived logs**.

### Saved values and hidden logs

The Answers section now asks common application questions one at a time. Select **Save & next** after confirming an answer, or **Skip for now**. The app stores confirmed responses in `saved_answers` and skipped/completed progress in `answer_guide_progress`; reopening resumes at the first unanswered question. Suggestions copied from saved profile fields remain unconfirmed until reviewed. Technical questions are added from selected job roles; refresh the dashboard after changing roles to reload the guide.

**Browse all questions** lets you revisit an answer or skipped question. Additional employer-specific questions can be added through **Add an additional question you encountered**. This local question bank does not require AI, MCP, or new credentials. It covers common screening topics, not every employer form. The existing job-specific AI drafting workflow remains available for questions supplied to a job; new factual answers still require confirmation. The guide does not read or submit portal forms.

The default database is `data/job_tracker.sqlite3` (or the directory selected by `JOB_TRACKER_DATA_DIR`). The app reloads saved values when reopened; a successful Save is required to keep edits. **Cancel edits** in the search and contact panels restores the last saved values.

| Content | SQLite storage |
| --- | --- |
| Profile and professional summary | `app_settings`, key `career_profile` |
| Search filters, roles, sources, and monitor state | `app_settings`, key `discovery` |
| Portal preferences | `app_settings`, key `preferred_portals` |
| Confirmed application answers | `saved_answers` |
| Scan results, messages, and errors | `discovery_runs` |
| Log hide/restore history | `log_visibility_events` |
| Application tracker and events | `jobs`, `application_events` |

Each scan has a visible **Hide log ×** button, even when collapsed. **Hide all logs ×** hides all existing visible scans. Neither action deletes database rows or stops monitoring. `hidden_at` preserves the hidden state after a restart; each hide/restore action is also recorded. **Show archived logs** displays only hidden entries, with pagination and Restore controls. New scans can still appear while monitoring is running.

Uploaded resume files stay in `profile/private/`, and generated resume files stay in `applications/`; SQLite stores their references and version records. These private files and the database are excluded from Git.

## Deploy on an Oracle Ubuntu VM

The Oracle deployment uses a domain name (or subdomain) pointed at the VM's public IP. Caddy obtains and renews HTTPS certificates, then asks for a dashboard username and password before forwarding requests. Do not expose ports 3000 or 8000. In the Oracle VCN, allow inbound TCP 80 and 443; restrict SSH port 22 to your own public IP. The Compose file publishes the application ports only on the VM's loopback interface.

1. Create an Ubuntu A1.Flex VM in your home region and verify the shape, boot volume, and network resources are Always Free eligible. Oracle can reclaim Always Free instances that remain below its activity thresholds; free hosting does not guarantee uninterrupted uptime.
2. Point a DNS A record for your hostname to the VM public IP. Wait until it resolves before starting Caddy.
3. Install Docker Engine and the Compose plugin on Ubuntu using [Docker's official Ubuntu steps](https://docs.docker.com/engine/install/ubuntu/). Connect to the VM with your SSH private key.
4. Transfer a source archive from your Windows project folder. From PowerShell, create an archive that omits private data and development files:

   ```powershell
   tar.exe -czf "$env:TEMP\job-agent-source.tar.gz" --exclude=.git --exclude=.venv --exclude=venv --exclude=__pycache__ --exclude=.pytest_cache --exclude=frontend/node_modules --exclude=frontend/.next --exclude=data --exclude=profile --exclude=applications --exclude=job-descriptions --exclude=credentials.json --exclude=token.json --exclude=*.pem --exclude=*.key .
   scp -i "$env:USERPROFILE\.ssh\job-agent-oci" "$env:TEMP\job-agent-source.tar.gz" ubuntu@YOUR_VM_IP:/home/ubuntu/
   ```

   On the VM, extract it into `~/job_tracker`:

   ```bash
   mkdir -p ~/job_tracker
   tar -xzf ~/job-agent-source.tar.gz -C ~/job_tracker
   cd ~/job_tracker
   ```

5. Copy `env.oracle.example` to `.env.oracle`. Set `APP_DOMAIN` to your DNS hostname and choose `DASHBOARD_USER`. Generate a Caddy bcrypt hash for your password without putting the password in shell history:

   ```bash
   read -rsp "Dashboard password: " DASHBOARD_PASSWORD; echo
   docker run --rm caddy:2-alpine caddy hash-password --plaintext "$DASHBOARD_PASSWORD"
   unset DASHBOARD_PASSWORD
   ```

   Put the returned hash in `DASHBOARD_PASSWORD_HASH` in `.env.oracle`, wrapped in single quotes. Do not put the plaintext password in `.env.oracle` or Git. Keep `.env.oracle` private; `.env.*` is git-ignored.
6. Start the protected service:

   ```bash
   docker compose -f docker-compose.yml -f docker-compose.oracle.yml --env-file .env.oracle up --build -d
   docker compose -f docker-compose.yml -f docker-compose.oracle.yml --env-file .env.oracle ps
   ```

   Open `https://YOUR_HOSTNAME`. Your browser prompts for the dashboard username and password. Caddy redirects HTTP to HTTPS and protects both the dashboard and API.
7. Sign in, upload the resume and permitted feeds, then start monitoring. The Oracle overlay stores SQLite, profile, packets, and Codex credentials on the VM's persistent disk. Google OAuth must be re-authorized on the VM. If you use Google integration, register `https://YOUR_HOSTNAME/legacy/api/google/callback` as an authorized redirect URI in your Google OAuth client before connecting.
8. Check service logs with `docker compose -f docker-compose.yml -f docker-compose.oracle.yml --env-file .env.oracle logs -f job-agent-api`. Start Codex CLI login inside the API container if optimization is needed: `docker compose -f docker-compose.yml -f docker-compose.oracle.yml --env-file .env.oracle exec job-agent-api codex login`. It saves credentials under `data/codex/` on the VM.

Do not copy your Windows `data/`, `profile/`, `applications/`, `.codex/`, `.env`, Google token, or private SSH key into the source archive. If you want to move existing tracker records, make a separate backup and transfer only through a protected channel. The dashboard password protects web access; the SSH key separately protects server administration. Oracle's Always Free compute can be reclaimed when it stays below usage thresholds, so this is a $0 best-effort host rather than an uptime guarantee.

## Supported scope and limits

- **Discovery:** public feeds and supported public job APIs only. Protected portals and anti-bot controls are not bypassed.
- **Preparation:** requirement review, evidence-backed resume packets, ATS-style estimate, Codex-assisted optimization, and PDF/DOCX/text downloads.
- **Applications:** this workspace has no authorized job-board submission adapters installed. It prepares evidence-based answers and resumes, then hands off to the employer page. A submission adapter may be added only where the source explicitly authorizes it; unauthorized browser automation and CAPTCHA/MFA bypass are not supported.
- **Recruiter contact:** no automated LinkedIn messaging or outbound email. The app does not send or reply to email.
- **Persistence:** SQLite and files are local. Continuous monitoring requires the computer and Docker to remain on.
- **Privacy:** the local Compose file binds app ports to `127.0.0.1`. The Oracle overlay exposes only Caddy on ports 80 and 443; app/API ports remain private behind HTTPS and password authentication.

## Troubleshooting

```powershell
docker compose ps
docker compose logs --tail 200 job-agent-api
docker compose logs --tail 200 job-agent-ui
docker compose restart job-agent-api job-agent-ui
```

If the dashboard cannot reach the backend, confirm both containers are healthy and ports 3000 and 8000 are free. If Codex is unavailable in Docker, check `codex login status` on the host and restart the API container. If monitoring finds no jobs, confirm the feed URL is publicly reachable, supported, and returns new postings matching the selected filters; use the Activity log to see fetch and filter results.

## API

The compatibility API is available under `http://localhost:8000/legacy`. Useful endpoints include `GET /api/jobs`, `POST /api/jobs`, `GET /api/discovery/status`, `POST /api/discovery/settings`, `GET /api/google/status`, `POST /api/google/sync`, and CSV export at `/export/tracker.csv`. FastAPI health is `GET /healthz`.
