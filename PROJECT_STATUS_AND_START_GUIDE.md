# Job Agent: current implementation and start guide

Updated: 16 December 2026 (India time). This guide describes the code currently in this project. A feature being implemented does not mean an external account is connected; check its live indicator in Connections.

Latest update: the guided blue workspace, five-step workflow header, readiness checklist, company-board builder, scanner Draining state, separate Google sync toggle, resume export checks, keyword evidence inspector and one-command launcher are implemented. These additions preserve the existing local data and manual application workflow.

Version 2 adds **Application companion** to each job's resume review. Approve its PDF, choose **Send approved packet to Chrome**, and confirm per-job sharing. Reload the extension, open the queued posting, and load its packet on that tab. Download the verified PDF, copy answers and apply manually. After employer confirmation, use **Record my submission** in the popup. Confirmations retain the exact score/version/fingerprint and are deduplicated. The app does not infer success from webpage text. See `extension/README.md` for details.

The new `application_handoffs` table preserves queued/opened/cancelled/expired/confirmed history and shared snapshots. Jobs also store pipeline stage, supervised mode and opened time. Resume versions store matched/missing keyword snapshots; scan runs store structured summary counts. Handoffs expire after 24 hours and are revoked by cancellation or key rotation. Automatic portal filling and submission remain unimplemented under the repository's authorization rule.

LinkedIn email discovery is now implemented through the existing Google connection. In Sources or Connections, enable **Automatically import LinkedIn job alerts**. The importer checks every five minutes while the job scanner is Running; Import now requests one check. It applies known role/location/experience filters and deduplicates message/job IDs. Missing requirements remain unknown: imported cards appear as **Needs description** with pending fit scores, and cannot generate a resume until you supply the full posting. It reads supported LinkedIn job-alert emails from the last 14 days and never visits LinkedIn pages or sends mail. Employer-response tracking remains separate. Detailed operation/storage notes are in README.

## 1. What the app does today

The working flow is:

```text
Save your profile + upload and verify your resume
                         |
Save supported public sources + job preferences
                         |
Start from the dashboard or paired Chrome extension
                         |
Backend checks sources at your saved interval
                         |
Filter listings -> skip duplicates -> save matching jobs in SQLite
                         |
Prepare and optimize each eligible job's resume using Codex
                         |
Review the saved resume version and application answers
                         |
YOU submit on the employer's website
                         |
Record the actual submission and exact resume version
                         |
SQLite tracker -> optional Google Sheets / Drive sync
                         |
Optional Gmail read-only reconciliation of employer responses
```

**The app is not currently a LinkedIn auto-apply bot.** There is no LinkedIn search/submission adapter installed. The extension controls the local public-source monitor and opens saved jobs; it does not inspect or fill LinkedIn forms.

## 2. What is implemented, and its limits

| Part | Implemented behavior | Important limit |
| --- | --- | --- |
| Dashboard | Sidebar, separate pages, responsive layout, job review tabs, compact service indicators | This is a local application, not an already-deployed public service |
| Guided workflow | Five clickable pipeline stages, onboarding readiness checks, permanent saved-CV filename and opportunity stage tabs | Scanner Start stays disabled until the displayed prerequisites are satisfied |
| Source builder | Greenhouse/Lever identifier-to-URL builder or RSS URL, test fetch, then add to draft | Click Save preferences to persist a new source |
| Test 1 job | Paste a description for a match preview against verified evidence | Does not save a job, invoke AI, or send an application |
| Profile | Saved contact details, base summary, authorization, notice period, relocation and compensation | Save accurate facts; AI must not invent missing information |
| Master resume | PDF, DOCX, TXT and Markdown import; extracted text review; verification; source upload history | Scanned PDFs need OCR first; the uploaded master is not rewritten by optimization |
| Search preferences | Saved role chips with remove buttons, custom roles, locations, experience and fit filters | There is no three-role limit; changing roles does not connect a job portal |
| Discovery | Public RSS/Atom and the implemented Greenhouse/Lever public JSON formats; matching, deduplication and scan logs | It is not a universal website crawler or arbitrary API client |
| Controls | Start, Pause, Stop and Check now; saved monitor state | A request or optimization already running may finish after Pause/Stop |
| Resume preparation | Frozen job requirements, relevant verified evidence, job-specific packets | Requirements are an extraction draft and should be checked |
| AI optimization | Codex CLI, configurable target, 1–3 rounds, evidence checks, version history and score estimates | A 95% target is not guaranteed or an employer ATS result |
| Resume review tools | Export checks, version pills, keyword evidence chips, copy answers and reveal in Windows Explorer | Layout checks are text heuristics; adding evidence requires your description, source and confirmation |
| Application answers | Guided common questions, saved confirmed answers, job-specific drafts | No automatic reading of employer forms; unknown answers require the user |
| Application tracker | Per-job status, submission date, selected resume version, score snapshot and file fingerprint | Creating a job or resume does not mean an application was submitted |
| Activity | Scan details, errors, skip reasons, hide/archive and restore | Hide log is a soft deletion from the normal view, not deletion from SQLite |
| Chrome companion | Pairing, portal shortcuts, counts, recent jobs and monitor controls | No LinkedIn content scripts, portal login access or auto-submit |
| Google | OAuth setup, Sheets tracker sync, Drive resume copies, optional read-only Gmail reconciliation | Requires your authorized account, enabled APIs and a successful connection |
| CSV | Tracker export without Google authorization | Importing/updating an external sheet from CSV remains your action |
| Persistence | SQLite records and local files survive closing and reopening | Unsaved edits are not committed; keep the same data folders |
| Docker/deployment files | Docker Compose and Oracle deployment configuration remain in the project | They do not mean the app is currently hosted or operating while Windows is off |

## 3. Start locally: use these addresses consistently

For your current setup:

| Component | Address |
| --- | --- |
| Dashboard | `http://127.0.0.1:3001` |
| Backend health check | `http://127.0.0.1:8001/healthz` |
| Dashboard and extension API address | `http://127.0.0.1:8001/legacy` |
| Google OAuth redirect URI | `http://localhost:8001/legacy/api/google/callback` |

Docker Desktop is **not needed** for these local commands. Keep the two terminals below open. Do not start a Docker backend or the Flask-only `app.py` against the same database at the same time.

### Recommended: start both services with one command

After the first-time dependency installation, open PowerShell in the project folder and run:

```powershell
cd C:\Users\OrCon\Documents\gokul_saturam\job_tracker
.\start-app.ps1
```

The launcher starts hidden backend/dashboard processes and opens `http://127.0.0.1:3001` only after both respond. Starting it again reuses healthy services. To shut down the processes it owns:

```powershell
.\start-app.ps1 -Stop
```

It leaves independently started services alone and refuses conflicting port owners. Logs and recorded process identities are in `data/launcher/`. `-Stop` requests cancellation of active optimization before terminating the owned process trees; an interrupted run may need restarting. Saved records remain. The two-terminal commands below remain available as an alternative. The launcher uses a development server locally; it does not deploy the app publicly.

### First-time installation only

Skip these installation commands if your environment and dependencies are already installed. Run from PowerShell:

```powershell
cd C:\Users\OrCon\Documents\gokul_saturam\job_tracker

# Create only if .venv does not already exist:
py -m venv .venv

.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt

cd frontend
npm ci
```

If PowerShell blocks activation, the backend startup script below uses the environment's Python directly and does not require activation.

### Terminal 1: backend and background workers

```powershell
cd C:\Users\OrCon\Documents\gokul_saturam\job_tracker
$env:JOB_TRACKER_UI_ORIGIN = "http://127.0.0.1:3001"
.\start-backend.ps1 -Port 8001
```

The script selects `.venv`, sets the Google callback for port 8001, starts the backend on loopback, and reloads Python source changes. Do not start multiple backend instances. There is no `start-frontend.ps1`; use Terminal 2 below.

### Terminal 2: dashboard

```powershell
cd C:\Users\OrCon\Documents\gokul_saturam\job_tracker\frontend
$env:NEXT_PUBLIC_API_BASE = "http://127.0.0.1:8001/legacy"
npm run dev -- --hostname 127.0.0.1 --port 3001
```

Open **http://127.0.0.1:3001**. This command runs the development server locally; it is not public hosting. Restart the UI after changing `NEXT_PUBLIC_API_BASE`.

### If you see WinError 10048: port already in use

An existing process already owns that port. First open the backend health address: if it returns the expected service, the backend may already be running.

To identify the listener without stopping anything:

```powershell
Get-NetTCPConnection -LocalPort 8001 -State Listen |
    Select-Object LocalAddress, LocalPort, OwningProcess
```

Return to that app's terminal and use `Ctrl+C` before restarting it. Do not launch another copy or stop an unidentified process.

## 4. First use: follow this order

### Step 1 — Profile & settings

Open `/settings`. Enter your name, email, phone, location and base professional summary. Add your actual work authorization, notice period, relocation preference and compensation expectation. Save the profile.

The summary describes your real background, including AI work if you actually performed it. The saved summary remains source material; job-specific packets can select relevant wording and Codex can tailor supported content for that job.

### Step 2 — Resume studio

Open `/resume`, choose your master resume and click **Save resume**. Expand **Review extracted resume text**, check it, and select **I reviewed and verified these details** when accurate. Review any other evidence facts you add before marking them verified.

The current upload is stored locally. Replacing it archives the previous source file. New imported resume evidence starts unverified; an upload alone does not approve it for use.

### Step 3 — Check Codex

Check the Codex indicator. **Ready** means the app found the CLI and its authentication check succeeded. If the CLI is installed but signed out, run this in another PowerShell terminal:

```powershell
codex login
codex login status
```

If PowerShell says `codex` is not recognized, the command is not available on that terminal's PATH. The app also checks certain local CLI install locations, so use the actual dashboard status rather than assuming it is missing. Google credentials do not authenticate Codex.

Discovery can work without Codex when automatic tailoring is disabled. Automatic AI optimization needs Codex to be ready. While the scanner is enabled, the worker now recovers unoptimized public-feed jobs from the last 24 hours after Codex becomes available, within the daily cap. Older jobs and jobs with a previous optimization attempt still need manual review/retry.

### Step 4 — Application answers

Open `/answers`. The app presents common questions one at a time. Enter your answer, tick **Confirm answer**, and use **Save & next**, or choose **Skip for now**.

Topics include notice period, location, relocation, expected compensation, work authorization, sponsorship, experience, start date, work arrangements, employment, education, certifications, portfolio, shifts, travel, languages and reasons for changing roles. Technical questions are added according to selected roles.

Saved answers and guide progress survive reopening. This question bank is implemented locally and does not need an MCP server. It cannot predict every employer's questions. AI drafts from a job's Screening answers tab need review and confirmation before reuse.

### Step 5 — Search preferences

Open `/search` and enter:

| Field | What to enter |
| --- | --- |
| Feed or API URLs | One supported public source per line |
| Job roles | Select suggested roles or add custom roles; use × to remove |
| Locations | One location per line, or leave blank for any |
| Min./max. experience | Your intended listing range; the current filter uses simple text extraction |
| Minimum job fit | Threshold for adding jobs to the queue; a high value filters out more listings |
| Check every | 15–1440 minutes; default is 30 |
| Resume match target | Desired custom match estimate, such as 95; not a guaranteed result |
| Optimization rounds | 1–3 |
| Automatically optimize | Enable if you want eligible new matches queued for Codex preparation |

Click **Save preferences**. **Cancel edits** restores the last saved settings; it does not delete saved history.

Use **Add company board** for the interactive builder: choose Greenhouse, Lever or RSS/Atom, enter the employer's board identifier or supported URL, and click **Test & add**. A successful test adds the URL to your draft; click **Save preferences** to keep it. A valid board can have no currently open listings. The builder is not a LinkedIn search connector.

Supported source URL patterns include the following templates. Replace the placeholders with an employer's actual public board identifier; these templates themselves are not runnable sources:

```text
https://boards-api.greenhouse.io/v1/boards/<board-token>/jobs?content=true
https://api.lever.co/v0/postings/<company-slug>?mode=json
```

An employer's public RSS/Atom feed can also be used. A normal LinkedIn homepage or `/jobs` URL is not a feed. The current application rejects it; adding `/jobs` will not enable LinkedIn discovery. There is no default all-company job source configured.

### Step 6 — Start search

Use the header's **Running** control to start. If it is disabled, complete the readiness checklist: profile, verified master resume, a supported source, and Codex if automatic tailoring is enabled. The backend requests an initial scan and then checks at the saved interval. The scheduler checks for due work every 15 seconds; this does not mean every source is fetched every 15 seconds. The Chrome popup retains its Start/Pause/Stop controls and validates setup before Start.

Use **Test 1 job** to paste a description and preview matching without saving a job or running Codex. It is a dry run, not a tailored resume generation or an application submission.

In `/activity`, open a scan to see returned listings, filters, skips, duplicates and errors. In `/jobs`, review the matches that passed your settings. A failed source produces an error; a successful scan with no matching roles can add zero jobs.

Closing the browser or extension popup does not stop the backend. Closing the backend, shutting down Windows or letting the computer sleep prevents normal continuous monitoring.

### Step 7 — Review each job and resume

Open a job from Opportunities. Its review tabs are **Resume preview**, **Requirements**, **Version history**, **Screening answers** and **Application status**.

For a manually added job: review and freeze its requirements, generate its packet, then use **Optimize for this job**. For eligible feed-discovered jobs with automatic optimization enabled and Codex ready, the worker automatically freezes the extracted draft requirements, builds a baseline packet and queues optimization, subject to the daily cap. Check those extracted requirements and the resulting resume before use.

Optimization uses the job description, frozen requirements, verified career evidence and the packet's current resume. It can run up to the configured three rounds and retains the best valid result. It records version files and a local match estimate. A newly generated version still needs review and approval; generation does not imply approval.

Select the saved version you want, read the preview, download it and click **Approve this version** after checking it. The preview displays extracted text, not an exact PDF rendering. The master resume stays unchanged.

The current approval button is **Approve & lock version**. Saved-version pills show each baseline/AI-run result and the best saved estimate; they do not imply that every intermediate AI round has a separate exported version. The right-hand panel shows four export checks and matched/missing keyword evidence. Click a missing keyword only if you can provide actual supporting experience and a source; confirmation stores a verified fact. Optional re-optimization creates a fresh packet using the updated evidence. **Reveal file in Explorer** selects that exact saved version on Windows. The answer drawer copies confirmed saved answers and exact profile values for manual application forms.

### Step 8 — Submit and record the application

In the current version, use **Original posting** to open the employer's application page. Upload the exact downloaded job-specific resume and complete the application yourself. Only after the site confirms submission, update **Application status**, choose the version actually used, record the date and save.

The tracker records that version's ID, score estimate and SHA-256 fingerprint. It does not independently prove a manually recorded submission. Later status changes retain the original submission date.

### Step 9 — Optional Google connection

Open `/connections`. Upload the **Web application OAuth client JSON**, save it and select **Authorize Google**. The Google Cloud project must have the required Drive, Sheets and Gmail APIs enabled. If the consent app is in Testing, your account must be an allowed test user.

Register this exact redirect URI in the OAuth client's **Authorized redirect URIs**, not JavaScript origins:

```text
http://localhost:8001/legacy/api/google/callback
```

After authorization, use **Sync Sheets and Drive**. The app creates/uses its tracker sheet and resume folder and retries pending work. Background Sheets/Drive sync checks run about every minute. Enable **Read Gmail for employer responses** only if wanted; its background check runs about every five minutes.

Gmail reconciliation deduplicates messages and attempts to match employer responses to existing submitted applications. Ambiguous matches need review. It does not send or reply to email, import LinkedIn job-alert feeds, or enable LinkedIn submission. CSV export works without Google.

An enabled feature and a successful account connection are different things. A red indicator or sync error means the connection/API needs attention. Do not keep refreshing an old OAuth callback URL; begin a fresh attempt from Connections.

### Step 10 — Optional Chrome companion

1. Open `chrome://extensions` and enable **Developer mode**.
2. Select **Load unpacked** and choose `C:\Users\OrCon\Documents\gokul_saturam\job_tracker\extension`.
3. In dashboard Connections, create a pairing key and copy it.
4. Open **Job Agent Local Companion** using Chrome's puzzle menu. You can pin its icon.
5. Enter backend address `http://127.0.0.1:8001/legacy`, paste the key and click **Connect**.
6. Use **Start search**, **Pause**, **Stop**, or **Review application** from the popup.

Selecting LinkedIn/Naukri/Indeed/Glassdoor adds shortcuts, not a portal integration. After an extension code update, click **Reload** on its card in `chrome://extensions`. The extension stores its pairing key locally; SQLite stores the hash. Rotating or revoking the dashboard key invalidates the previous one.

## 5. What Start, Pause, Stop and Cancel mean

| Action | Result |
| --- | --- |
| Save preferences/profile | Commit the corresponding form values to SQLite |
| Cancel edits | Restore the saved form values; unsaved text is discarded |
| Start search | Enable the monitor and request a scan |
| Running / Stopped header | Start the prepared scanner, or stop new scheduled work; Draining appears while a running optimization/source request finishes |
| Check now | Request one scan; it does not itself enable recurring monitoring |
| Pause / Stop | Disable further scheduled discovery and new automatic optimizer starts; keep records and queue |
| Cancel an optimization | Request cancellation of that particular optimizer run |
| Force cancel run | Cancel the active optimization shown in the Draining banner; do not cancel unrelated jobs |
| Google background sync | Enable/disable scheduled Google sync independently of the scanner; manual Sync remains available |
| Hide log / Hide all | Hide scan records from the normal UI while retaining them in SQLite |
| Show archived logs / Restore | Inspect hidden scans or return them to the visible list |

The older Pause and Stop controls have essentially the same worker effect, with different saved states. They do not kill an in-flight feed request or guarantee immediate cancellation of an already-running optimization. The new header shows Draining until active work finishes and offers a separate Force cancel action for Codex. Google background sync is controlled separately in the sidebar. Hide log does not stop monitoring. Do not assume Remove on a fact or saved answer has the same soft-delete behavior as scan logs.

## 6. Where your data is stored

Default locations relative to this project:

| Data | Storage |
| --- | --- |
| Main database | `data/job_tracker.sqlite3` |
| Profile and summary | SQLite `app_settings`, key `career_profile` |
| Search preferences and monitor state | SQLite `app_settings`, key `discovery` |
| Portal selections and companion metadata | SQLite `app_settings` |
| Verified resume/career evidence | SQLite `profile_facts` |
| Answer values and question progress | SQLite `saved_answers`, `answer_guide_progress` |
| Jobs and submission/status history | SQLite `jobs`, `application_events` |
| Resume version metadata and score snapshots | SQLite `resume_versions` |
| Saved resume export checks | SQLite `resume_versions.ats_checks_json` |
| Google background sync preference | SQLite `app_settings`, key `google_background_sync` |
| Discovery logs and hidden state | SQLite `discovery_runs` |
| Hide/restore audit trail | SQLite `log_visibility_events` |
| Optimization progress and logs | SQLite `optimizer_runs` |
| Pending tracker synchronization | SQLite `sync_outbox` |
| Current master resume and previous uploads | `profile/private/`, including `archive/` |
| Job-specific packets, resumes and reports | `applications/` |
| New immutable version copies | Within each packet's `versions/<version-id>/` directory |
| Google OAuth client and account token | `data/credentials.json`, `data/token.json` |

`JOB_TRACKER_DATA_DIR`, if set, changes the database/data directory. It does not relocate every project file folder automatically. Reopen with the same configuration to see the same records.

Saved values are loaded back into the UI. A file picker showing **No file chosen** after reopening does not mean a previously saved upload vanished; use the stored-file/connection status. Unsaved draft edits and Cancel actions are not a complete versioned audit history. Scan log hide/restore actions are audited separately.

Back up the database and private file folders together while the backend is stopped. Keep them, credentials and generated packets out of Git. Google copies do not replace a backup of the local SQLite database.

## 7. How AI is used, and where the code lives

| File | Responsibility |
| --- | --- |
| `backend/main.py` | FastAPI entry point, health check, local CORS and `/legacy` mount |
| `jobtracker/web.py` | Workflow routes, packet/optimization queue, tracker updates, scheduler and integration endpoints |
| `jobtracker/workflow.py` | Readiness/status, scanner controls, source validation, dry-run matching, resume review tools and recent-job recovery |
| `jobtracker/discovery.py` | Public source fetching, filters, scores, duplicate handling and scan logging; discovery itself is not an AI agent |
| `jobtracker/codex_client.py` | CLI readiness, `_prompt()` for resume optimization, evidence checks and iteration handling |
| `jobtracker/documents.py` | Master resume text extraction, baseline packet assembly and document exports |
| `jobtracker/scoring.py` | Requirement extraction and transparent custom match scoring |
| `jobtracker/application_answers.py` | Saved-answer matching and validated job-specific answer-drafting rules |
| `jobtracker/answer_guide.py` | Common/role-dependent question catalog and saved progress |
| `jobtracker/resume_versions.py` | Saved version files, metadata and fingerprints |
| `jobtracker/google_workspace.py` | OAuth, Drive uploads, Sheets sync and read-only Gmail access |
| `jobtracker/companion.py` | Restricted pairing, snapshot and monitor-control API |
| `jobtracker/submission.py` | Submission adapter boundary; `ADAPTERS` is currently empty |
| `jobtracker/db.py` | SQLite connection and schema |
| `frontend/src/app/WorkspacePage.tsx` | Main dashboard page sections and actions |
| `frontend/src/app/ui/` | Sidebar shell, service status, connection and overview components |
| `frontend/src/app/workflow.css` | Blue workflow controls, stepper, readiness cards, review panels and responsive styling |
| `start-app.ps1` | One-command local startup and ownership-checked shutdown |
| `frontend/src/app/inspector/[id]/page.tsx` | Per-job requirements, resume review, answers and status |
| `extension/manifest.json`, `extension/panel.js` | Chrome popup permissions and local-backend controls |

Codex is used for resume optimization and supported answer drafting. Google credentials are for Google storage/mail access. The Chrome pairing key authorizes limited access to your local backend. None of these credentials automatically supplies LinkedIn authorization.

## 8. What is still missing for your requested full automation

| Requested outcome | Current gap |
| --- | --- |
| Search LinkedIn automatically | Gmail alert import is implemented; direct portal searching is not connected |
| Open each LinkedIn Easy Apply form | No portal form adapter/content script in the extension |
| Upload the exact tailored resume automatically | Local file generation exists; no LinkedIn upload integration is connected |
| Answer actual employer questions automatically | Saved answers/drafts exist; no live form-field mapping or multi-step form workflow |
| Submit automatically | Submission boundary exists, but no adapter is registered |
| Optimize and submit without per-version review | New resume versions start unapproved; there is no configured automatic approval policy |
| Automatically use the latest tailored CV as the source for every future job | Current sources are the master/verified evidence and the current job's packet; there is no universal cross-job “latest CV” selection policy |
| Run while Windows is off | Requires an independently running host; no such deployment was completed here |
| Public production SaaS | Existing local UI does not provide a complete multi-user hosted service, account isolation, operations or uptime guarantees |

A future authorized LinkedIn connector must cover search, eligibility checks, exact-version uploads, approved answers, source opt-in, cancellation, duplicate prevention and reliable submission confirmation. Missing required answers or CAPTCHA/MFA must pause for the user. An uncertain submission must not be blindly retried. The current code includes some submission gates and audit fields, but that is not an end-to-end working connector.

The repository's `AGENTS.md` allows submissions only through an official or explicitly authorized integration. The previously discussed third-party MCP server was inspected but was **not installed or connected**. MCP or Playwright is a technical interface, not proof of a platform authorization. Specific approved integration details are still needed before implementing live LinkedIn automation within those repository instructions.

## 9. Everyday use after setup

Run `.\start-app.ps1` or use the two-terminal alternative above. Open the dashboard, check service status, and choose Running if the saved monitor is paused/stopped. If it was left running, the persisted state can resume monitoring when the backend starts. Review Activity for source errors and Opportunities for new matches. Download and submit reviewed packets, record the actual version used, and check Google synchronization if enabled.

You do not need to re-upload the resume, re-enter saved preferences or answer the same confirmed guide questions every session. You do need to keep the backend and computer running for local monitoring.

This document was checked against the source code. It is not a claim that every external service is connected or that LinkedIn applications have been sent.
