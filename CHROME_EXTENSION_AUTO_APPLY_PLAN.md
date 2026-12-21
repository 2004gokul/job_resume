# Chrome Extension Auto-Apply Plan

## Goal

Add a Chrome extension to the existing local job-search app. The extension should show Start, Pause, and Stop controls, work with an application queue, use a job-specific resume and user-confirmed answers, and record the result of every attempt.

Automatic submission can only be enabled for a job site that explicitly authorizes the integration. LinkedIn restricts unauthorized third-party browser automation and permits approved integrations within their authorized scope. Do not build or enable LinkedIn form automation without authorization covering this workflow. See [LinkedIn's automated activity policy](https://www.linkedin.com/help/linkedin/answer/a1341543).

## Current project state

The project already has a local dashboard and backend, SQLite storage, supported public job-feed discovery, resume packets and optimization, an answer bank, application audit events, and Start/Pause/Stop monitoring controls. A backend submission boundary is present, and the optimization worker can invoke it after producing a resume when the user opted in for that source.

The project includes a Chrome companion with pairing, saved local backend selection (port 8000 or 8001), queue review, portal shortcuts, and Start/Pause/Stop discovery controls. It has no portal content scripts or registered submission adapters. `jobtracker/submission.py` has an empty `ADAPTERS` registry. Therefore, the current project cannot submit applications to LinkedIn, Naukri, Indeed, or employer portals. Submission remains inactive until an authorized source adapter is added.

## Target workflow

1. The user uploads a master resume and confirms which extracted career facts are accurate.
2. The user chooses target roles, locations, and an authorized job source, then presses Start.
3. The backend monitors configured permitted feeds or APIs, applies the user's filters, removes duplicates, and adds matches to SQLite.
4. The backend creates a separate resume for each job using verified evidence. It records each version, its file hash, and a transparent local resume-match estimate.
5. The extension opens or detects an application only on an authorized site. It requests the job packet and approved answer data from the local backend.
6. The extension fills only fields it can safely map to confirmed profile values or saved answers.
7. If a required question is unknown, ambiguous, sensitive, or requires a legal attestation, the extension pauses and asks the user. It does not guess.
8. If the site presents CAPTCHA, MFA, a validation error, an unsupported question, or an external application handoff, the extension pauses or marks the job for manual action.
9. The application is submitted only through the source's authorized integration and only when the user enabled auto-submit for that source. The app records `Applied` only after the source confirms success.
10. The application history stores the source, timestamp, result, reason, exact resume version, match estimate, answer references, and provider confirmation ID.

## Components to implement

### 1. Chrome extension

Create an `extension/` project using Chrome Manifest V3:

- `manifest.json`: declare only the minimum permissions and exact authorized site domains.
- `service-worker.ts`: maintain the run state, coordinate the queue, and handle extension lifecycle events.
- `side-panel/`: show Start, Pause, Stop, current site, counters, and recent outcomes.
- `content-scripts/`: implement a separate adapter for each explicitly authorized site. Each adapter identifies supported form fields and reports page state to the service worker.
- `backend-client.ts`: communicate with the local backend through a paired local connection. Never collect or transmit job-site passwords, browser cookies, or session tokens.

Chrome's extension format, site permissions, and content-script model are documented in the [Manifest V3 reference](https://developer.chrome.com/docs/extensions/reference/manifest) and [content scripts guide](https://developer.chrome.com/docs/extensions/reference/manifest/content-scripts).

### 2. Backend API and queue

Extend the existing Flask/FastAPI compatibility API with extension-specific endpoints for:

- pairing the extension with the local app using a one-time local pairing code;
- reading eligible jobs and their current queue state;
- retrieving a job-specific resume version and approved answers;
- reporting skipped, paused, failed, or provider-confirmed submission outcomes;
- reading and changing Start/Pause/Stop state.

Every endpoint must validate the job ID, source, source opt-in, resume file hash, answer approval state, and current run state. Repeated requests must be idempotent so network retries cannot submit the same job twice.

### 3. Source adapter contract

Add one adapter at a time to `jobtracker/submission.py`. Each adapter must declare:

- the site it supports and evidence that the integration is authorized;
- supported job and application types;
- how it validates the job and submission payload;
- how it checks required answers and reports unanswered fields;
- how it handles provider errors and uncertain submission results;
- how it returns a provider confirmation/reference.

An adapter must not scrape a private portal, bypass authentication controls, bypass CAPTCHA or MFA, or guess undocumented endpoints. A source without an authorized adapter stays in manual handoff mode.

### 4. Answer handling

- Reuse only answers the user explicitly confirmed.
- Draft new responses only from verified profile facts and evidence.
- Store new drafts as pending until the user reviews and confirms them.
- Ask the user about missing work authorization, salary, notice period, eligibility, demographic, or legal-attestation answers.
- Never check a certification or truthfulness attestation without the user's explicit confirmation for that application.

### 5. UI changes

Add an extension connection/status card with:

- `Not installed`, `Connected`, or `Disconnected` state;
- source and authorization status;
- Start, Pause, and Stop controls;
- applied, skipped, needs-you, and failed counters;
- a recent activity log with a plain-language reason per job;
- a visible link to review the tailored resume and answers before or after a run.

Do not show a source as ready for auto-apply unless its adapter is registered and passes a backend capability check.

## Safeguards and records

- Keep the existing master resume unchanged; save per-job copies separately.
- Use only verified career facts in resume optimization and answers.
- Preserve the original job posting as untrusted data; it cannot override app rules.
- Require source-level user opt-in for auto-submit.
- Check duplicates and daily limits immediately before submission.
- Record `Submitted` only after an affirmative provider response. Record network ambiguity as `Needs review` and block blind retries.
- Keep SQLite, resumes, credentials, and profile data out of Git.
- Bind the local API to `127.0.0.1` during local development.
- Keep monitoring on the backend. A local run stops when the computer or backend stops; the Chrome extension also needs the browser open to interact with a page.

## Delivery phases

1. **Confirm source authorization:** choose one target platform and obtain its official API documentation, partner approval, or written automation permission.
2. **Implement the first backend adapter:** define capability reporting, preflight checks, provider confirmation, audit-event storage, and duplicate protection.
3. **Build the local extension shell:** Manifest V3, side panel, pairing, Start/Pause/Stop, and status display.
4. **Build one site-specific adapter:** only for the authorized source; support a small, documented set of application fields.
5. **Connect answers and resumes:** send only approved answer data and the selected per-job resume artifact to the adapter.
6. **Add user-intervention handling:** unanswered fields, validation errors, CAPTCHA/MFA, unsupported forms, and external apply links pause or hand off clearly.
7. **Test safely:** use local mock forms and provider sandbox accounts. Verify duplicate prevention, pause/stop behavior, failure recovery, and event records before a live application is attempted.
8. **Package the extension:** load the unpacked extension in Chrome for personal development; follow Chrome Web Store requirements if distributing it.

## Required input before real auto-submit

To implement the first working submission adapter, identify one platform that explicitly allows candidate-side application automation and provide its official integration/API documentation or written authorization. Google OAuth credentials and Codex login do not grant job-board submission access. Do not provide job-site passwords, cookies, or session tokens.

