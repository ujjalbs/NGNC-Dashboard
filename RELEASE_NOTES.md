# NGNC-Dashboard Release Notes

---

## v1.11.2 (2026-12-01) — In-App Upgrade Notifier & 1-Click Self-Updater (Windows EXE & Android APK)

### Added
- **Server Version & Installer Distribution API ([app.py](file:///D:/AI-Projects/NGNC-Dashboard/app.py), [deploy.py](file:///D:/AI-Projects/NGNC-Dashboard/deploy.py))**:
  - Added public `GET /api/app/version` returning `latest_version`, `version_code`, `release_title`, `release_notes`, and availability/sizes for Windows Desktop & Android installers.
  - Added `GET /api/app/download/desktop` and `GET /api/app/download/android` serving the latest binaries from `/app_releases` (fallback `/builds`), and updated `deploy.py` (`sync_latest_release_binaries`) to upload the active `VERSION` EXE & APK and prune stale server copies automatically.
- **Windows Desktop EXE Update Notifier & Self-Launcher ([desktop_app/ngnc_desktop.py](file:///D:/AI-Projects/NGNC-Dashboard/desktop_app/ngnc_desktop.py))**:
  - Checks `/api/app/version` on login screen, right after sign-in, and every 5 minutes during polling.
  - Displays a header **`Upgrade vX.Y.Z`** pill button + login banner and pops up an upgrade dialog with release notes, live download progress bar over pinned HTTPS, and 1-click **"Download & Upgrade Now"** that saves `NGNC-Dashboard-Desktop-vX.Y.Z.exe`, launches the new EXE, and exits the old version cleanly.
- **Android APK Update Notifier & In-App Installer ([ApiClient.kt](file:///D:/AI-Projects/NGNC-Dashboard/android_app/app/src/main/java/com/link3/ngncdashboard/ApiClient.kt), [MainActivity.kt](file:///D:/AI-Projects/NGNC-Dashboard/android_app/app/src/main/java/com/link3/ngncdashboard/MainActivity.kt), [AndroidManifest.xml](file:///D:/AI-Projects/NGNC-Dashboard/android_app/app/src/main/AndroidManifest.xml))**:
  - Checks `/api/app/version` on login screen, launch, and every 5 minutes, showing a tappable **`New Version vX.Y.Z Ready`** banner + `AppUpdateDialog` with release notes and live progress bar.
  - Downloads the latest APK over OkHttp pinned TLS into `cacheDir/updates/` and launches Android Package Installer via `FileProvider` (`REQUEST_INSTALL_PACKAGES`).
- **Versioned Artifacts (`v1.11.2`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.11.2.exe`
  - `builds/NGNC-Dashboard-Android-v1.11.2.apk`

---

## v1.11.1 (2026-12-01) — WhatsApp `@lid` Staff Identity Learning & Normalized Staff Matching

### Fixes & Improvements
- **Baileys `@lid` Staff Identity Resolution ([whatsapp-bridge/server.js](file:///D:/AI-Projects/NGNC-Dashboard/whatsapp-bridge/server.js), [database.py](file:///D:/AI-Projects/NGNC-Dashboard/database.py))**:
  - Added participant `lid` ↔ `phoneNumber` extraction inside `refreshGroupDirectory()` in `whatsapp-bridge/server.js` so group members using WhatsApp `@lid` JIDs automatically populate `lid_map.json`.
  - Added `wa_staff.wa_lid` auto-learning and normalized staff name matching (`_norm_person_name` stripping prefixes like `Md`/`Mr` and unique first-token lookup such as `"Md Rana Mridha"` → `Rana Mridha`, `"Momin"` → `Momin Mia`) when Baileys delivers an unresolved `@lid` without phone digits, ensuring both messages and emoji reactions from `@lid` staff accounts always count accurately.
  - Added `service up` recognition to `_is_staff_solve_text` and re-ran `backfill_staff_ack_tracking_v2` against existing messages.
- **Versioned Artifacts (`v1.11.1`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.11.1.exe`
  - `builds/NGNC-Dashboard-Android-v1.11.1.apk`

---

## v1.11.0 (2026-12-01) — Outside-Staff WhatsApp Message SLA Lifecycle (`Unread` → `Acknowledged` → `Solved`) & Dashboard Tracker Table

### Added
- **Outside-Staff Request & Staff Response Lifecycle ([whatsapp-bridge/server.js](file:///D:/AI-Projects/NGNC-Dashboard/whatsapp-bridge/server.js), [database.py](file:///D:/AI-Projects/NGNC-Dashboard/database.py), [app.py](file:///D:/AI-Projects/NGNC-Dashboard/app.py))**:
  - Every non-staff ("outside from `wa_staff` list") message in the 3 tracked NGNC groups is stored in `whatsapp_ops.db` with `is_staff_sender = 0` and initial `ack_status = 'unread'`. Staff-authored messages (`is_staff_sender = 1`, `ack_status = 'staff_msg'`) are logged separately and excluded from unanswered group totals.
  - Added Baileys `messages.reaction` + `reactionMessage` interception (`POST /api/whatsapp/internal/events`) and quoted-message ID extraction (`contextInfo.stanzaId` → `quoted_wa_message_id`), dropping legacy `[reaction attachment]` pseudo-messages via one-time DB migration `backfill_staff_ack_tracking_v1`.
  - Automated state transitions:
    - **`Unread`**: Outside-staff message awaiting staff response (`unread_count`, `unread_installation`, `unread_troubleshoot`, `unread_sat`).
    - **`Acknowledged`**: Automatically transitioned when any active staff member in `wa_staff` **reacts** with an emoji or **replies** under that message (quoted reply, shared ticket/CR# ID, or recent thread); remains in the acknowledged list with responder proof (`acked_by`, `acked_at`, `ack_type`, `ack_note`).
    - **`Solved`**: Automatically transitioned when a staff member writes **`solved` / `done` / `resolved` / `fixed` / `clear` / `সমাধান` / `হয়েছে`** under that thread (`solved_by`, `solved_at`, `solve_note`), or via `POST /api/whatsapp/messages/<id>/ack`.
- **Main Dashboard Outside-Staff Tracker Table & Unanswered Counts ([static/index.html](file:///D:/AI-Projects/NGNC-Dashboard/static/index.html), [static/style.css](file:///D:/AI-Projects/NGNC-Dashboard/static/style.css), [static/script.js](file:///D:/AI-Projects/NGNC-Dashboard/static/script.js), [static/sw.js](file:///D:/AI-Projects/NGNC-Dashboard/static/sw.js))**:
  - Updated **WhatsApp OPS** quick widget to show unanswered outside-staff counts (`unread_count`, `unread_installation`, `unread_troubleshoot`, `unread_sat`) with alert highlighting and deep links (`?ack=unread`).
  - Added **`WhatsApp Outside-Staff Request Tracker`** database table on the Main Dashboard with live `All Outside` / `Unread` / `Acknowledged` / `Solved` filter chips, channel filter, staff response proof, and `Ack` / `Solve` / `+ Task` / `Reply` actions.
  - Bumped PWA Service Worker cache (`static/sw.js` → `ngnc-tasks-pwa-v10`).
- **WhatsApp OPS Console & Android Companion Parity ([static/whatsapp/index.html](file:///D:/AI-Projects/NGNC-Dashboard/static/whatsapp/index.html), [ApiClient.kt](file:///D:/AI-Projects/NGNC-Dashboard/android_app/app/src/main/java/com/link3/ngncdashboard/ApiClient.kt), [MainActivity.kt](file:///D:/AI-Projects/NGNC-Dashboard/android_app/app/src/main/java/com/link3/ngncdashboard/MainActivity.kt))**:
  - Added `Unread (Outside)`, `Acknowledged`, `Solved`, `Install Unread`, `T-Shoot Unread`, and `SAT Unread` KPIs, `Outside-Staff Only` & status filter controls, Card/Table view toggle, and `UNREAD`/`ACKNOWLEDGED`/`SOLVED` badges with manual Ack/Solved actions across Web and Android (`versionCode = 11100`).
- **Versioned Artifacts (`v1.11.0`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.11.0.exe`
  - `builds/NGNC-Dashboard-Android-v1.11.0.apk`

---

## v1.10.8 (2026-12-01) — Main Dashboard `WhatsApp OPS` Quick Launcher & Category Counter Widget

### Additions
- **`WhatsApp OPS` Widget Inside Portal Quick Links Bar ([static/index.html](file:///D:/AI-Projects/NGNC-Dashboard/static/index.html), [static/style.css](file:///D:/AI-Projects/NGNC-Dashboard/static/style.css), [static/script.js](file:///D:/AI-Projects/NGNC-Dashboard/static/script.js), [app.py](file:///D:/AI-Projects/NGNC-Dashboard/app.py))**:
  - Placed directly beside **NCSS Tasks** inside the Portal Quick Links bar with live counts synced via `/api/dashboard-state` (`wa_summary`).
  - Displays **`WhatsApp OPS`** with total live message badge (`today_relevant`), plus 3 clickable category counter pills underneath:
    - **`Installation`** → opens `/whatsapp/?domain=installation`
    - **`T-Shoot`** → opens `/whatsapp/?domain=troubleshoot`
    - **`SAT`** → opens `/whatsapp/?domain=sat`
  - Bumped PWA Service Worker cache (`static/sw.js` → `ngnc-tasks-pwa-v9`).
- **Versioned Artifacts (`v1.10.8`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.8.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.8.apk`

---

## v1.10.7 (2026-12-01) — Isolated `SAT & NGNC` Group Domain (`sat`) & Purple `SAT` Feed Cards

### Fixes
- **Separated `SAT & NGNC` Group Into Pure `sat` Domain ([database.py](file:///D:/AI-Projects/NGNC-Dashboard/database.py), [static/whatsapp/index.html](file:///D:/AI-Projects/NGNC-Dashboard/static/whatsapp/index.html))**:
  - Updated default `group_tag` for `SAT & NGNC` (`120363047149123050@g.us`) from `both` to **`sat`** (`SAT Only`), and added one-time DB migration (`migrate_sat_group_domain_v1`) reclassifying existing `SAT & NGNC` messages to `ngnc_domain = 'sat'`.
  - Messages in **SAT Only** now render with purple borders (`.msg-card.sat`) and purple **`SAT`** badges instead of orange `TROUBLESHOOT`, and **`TROUBLESHOOT`** KPI strictly counts `NGNC(B2B,Infra)Troubleshooting` without overlapping `SAT & NGNC` (`INSTALLATION` + `TROUBLESHOOT` + `SAT` = `TODAY RELEVANT`).
- **Versioned Artifacts (`v1.10.7`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.7.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.7.apk`

---

## v1.10.6 (2026-12-01) — Dedicated SAT KPI Counter & SAT Only Menu Across All Platforms

### Additions
- **Dedicated `SAT` KPI Card & Count ([database.py](file:///D:/AI-Projects/NGNC-Dashboard/database.py), [static/whatsapp/index.html](file:///D:/AI-Projects/NGNC-Dashboard/static/whatsapp/index.html))**:
  - Added `today_sat` counter inside `db_get_wa_stats()` counting today's relevant messages from `SAT & NGNC` (`120363047149123050@g.us`) and `sat`-tagged groups/domains, displayed live in the new **`SAT`** KPI card right alongside **Installation** & **Troubleshoot** (clicking any of `Today Relevant`, `Installation`, `Troubleshoot`, or `SAT` jumps straight to that view).
  - Added `sat` (`SAT Only`) classification support in `whatsapp_classifier.py`, `db_get_wa_messages(domain="sat")`, and the WhatsApp Groups tag dropdowns.
- **Dedicated `SAT Only` Navigation Menu**:
  - **Main Dashboard (`static/index.html`, `static/script.js`)**: Added purple **SAT Only** button beside **Troubleshoot Only**.
  - **WhatsApp Ops (`/whatsapp/`, `/whatsapp/sat`)**: Added **SAT Only** top menu tab and toolbar filter chip.
  - **Desktop & Android Parity (`ngnc_desktop.py`, `ApiClient.kt`, `MainActivity.kt`)**: Added **SAT** filter chip, `SAT` header counter, and `SAT Only` Full Web nav button (`versionCode = 11006`).
- **Versioned Artifacts (`v1.10.6`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.6.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.6.apk`

---

## v1.10.5 (2026-12-01) — Strict 3-Group NGNC Filter & Dedicated Troubleshoot Only Menu

### Improvements
- **Keep Only the 3 Core NGNC WhatsApp Groups (`database.py`, `app.py`, `static/whatsapp/index.html`)**:
  - Automatically pruned non-NGNC WhatsApp groups (`prune_to_core_3_groups_v1`) so only **`SAT & NGNC`** (`120363047149123050@g.us`), **`NGNC(B2B,Infra)Installation`** (`120363227435886041@g.us`), and **`NGNC(B2B,Infra)Troubleshooting`** (`120363211529202689@g.us`) remain (`3 of 3 groups`).
  - Prevented Baileys sync (`db_upsert_wa_groups(..., allow_new=False)`) and message ingestion (`db_ingest_wa_messages(..., allow_untracked=False)`) from re-inserting unrelated WhatsApp groups, while still refreshing member counts and titles for tracked NGNC groups and allowing manual additions via **Add**.
  - Added `POST /api/whatsapp/groups/prune` and **Keep Only Tagged** button in the WhatsApp Groups modal.
- **Dedicated `Troubleshoot Only` Menu Across All Platforms**:
  - **Main Dashboard (`static/index.html`, `static/script.js`)**: Added orange **Troubleshoot Only** header button opening `/whatsapp/?domain=troubleshoot` directly alongside **WhatsApp Ops**.
  - **WhatsApp Ops Top Menu (`static/whatsapp/index.html`, `app.py`)**: Added topbar mode tabs (**All WA Ops**, **Installation Only**, **Troubleshoot Only**) and dedicated `/whatsapp/troubleshoot` & `/whatsapp/installation` routes.
  - **Desktop Widget (`desktop_app/ngnc_desktop.py`)**: Added **Troubleshoot Only** button in `Full Web` navigation bar.
- **Versioned Artifacts (`v1.10.5`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.5.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.5.apk`

---

## v1.10.4 (2026-12-01) — Service Worker Network-First HTML Fix & Crisp Fresh-QR Enforcement

### Fixes
- **Bypassed Stale Service Worker HTML Cache (`static/sw.js`, `app.py`)**:
  - Updated `sw.js` (`ngnc-tasks-pwa-v8`) to serve HTML navigations and `/whatsapp/` strictly **Network-First**, and set `Cache-Control: no-store` on `/whatsapp/` so users always receive the updated WhatsApp Pairing UI immediately without stale cache holding old `v1.10.2` HTML.
- **Fresh-QR & Scan Readability Improvements (`whatsapp-bridge/server.js`, `static/whatsapp/index.html`)**:
  - Increased QR PNG padding & size (`margin: 4`, `scale: 8`, `264x264` display), lowered QR poll interval to `1s`, and automatically triggers a fresh QR if an existing QR is older than `12s` when opening **Connect / QR**.
- **Versioned Artifacts (`v1.10.4`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.4.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.4.apk`

---

## v1.10.3 (2026-12-01) — Specific Number Pairing Code Mode & QR Scan Validity Fix

### Improvements & Fixes
- **Link via Phone Number (8-Digit Pairing Code) (`whatsapp-bridge/server.js`, `app.py`, `static/whatsapp/index.html`)**:
  - Added **Specific WhatsApp No.** input (`017XXXXXXXX` / `88017XXXXXXXX`) and **Link via Code** (`POST /api/whatsapp/pairing-code`) using Baileys `sock.requestPairingCode()` with `Browsers.ubuntu('Chrome')`, displaying a selectable 8-character code (`XXXX-XXXX`) for direct **WhatsApp -> Linked Devices -> Link with phone number instead** pairing.
  - Optional specific-number guard when linking via QR (`target_phone`) automatically verifies the paired phone number matches if specified.
- **Fixed "Not a valid QR code" & Pairing Completion Stalls (`whatsapp-bridge/server.js`, `static/whatsapp/index.html`)**:
  - Switched browser fingerprint to `Browsers.ubuntu('Chrome')`, cleared stale/expired `lastQrDataUrl` & `qrAvailable` immediately when `connection === 'close'`, increased QR quiet-zone padding (`margin: 3`, `scale: 7`), and enforced only live `status === 'connecting'` QR rendering in `pollQr()`.
  - Added immediate `250ms` reconnect handling on `515 restartRequired` (WhatsApp's mandatory post-scan handshake restart) so linking finishes right after scanning instead of waiting in backoff.
- **Versioned Artifacts (`v1.10.3`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.3.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.3.apk`

---

## v1.10.2 (2026-12-01) — Live WhatsApp Web QR Pairing Fix & 1-Click Connect Diagnostics

### Bug Fixes
- **Fixed Baileys `405 Connection Failure` Preventing QR Generation (`whatsapp-bridge/server.js`)**:
  - Updated `connectWhatsApp()` to resolve the live WhatsApp Web client version via `fetchLatestWaWebVersion()` (`2.3000.1056685290`) with fallback to `fetchLatestBaileysVersion()`, replacing the stale GitHub-list version (`2.3000.1043857760`) that WhatsApp servers rejected before emitting a QR code.
  - Added Baileys stability timeouts (`connectTimeoutMs: 60s`, `defaultQueryTimeoutMs: 120s`, `keepAliveIntervalMs: 25s`, `retryRequestDelayMs: 1s`) and exposed `lastError` / `phone` in `GET /qr`.
- **Upgraded 1-Click Connect / QR UX (`static/whatsapp/index.html`)**:
  - Clicking **Connect / QR** now automatically triggers `/api/whatsapp/connect` when disconnected/no active QR is ready, polls `/api/whatsapp/qr` every 2.5s, and surfaces clear status/error diagnostics in the modal instead of failing silently.
- **Versioned Artifacts (`v1.10.2`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.2.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.2.apk`

---

## v1.10.1 (2026-12-01) — Pre-Seeded Link3 NGNC WhatsApp Groups, Group Manager & Staff & Teams (NGNC-Engineer)

### Highlights
- **Pre-Seeded Marked NGNC WhatsApp Groups (from `WhatsApp Autopilot`)**:
  - Verified exact Group JIDs against `isp_automation_prod.dump` and pre-seeded them automatically into `whatsapp_ops.db`:
    - `SAT & NGNC` (`120363047149123050@g.us`) → `both` (**Installation & Troubleshoot**)
    - `NGNC(B2B,Infra)Troubleshooting` (`120363211529202689@g.us`) → `troubleshoot` (**Troubleshoot Only**)
    - `NGNC(B2B,Infra)Installation` (`120363227435886041@g.us`) → `installation` (**Installation Only**)
- **Pre-Seeded Staff & Teams — NGNC-Engineer (16) Directory (`static/whatsapp/index.html`, `app.py`, `database.py`)**:
  - Added `wa_staff_teams` and `wa_staff` SQLite tables in `whatsapp_ops.db` with BD WhatsApp number normalization (`017...` / `+880...` → canonical `880...` digits & JID).
  - Pre-seeded all **16 NGNC-Engineer** members (`Name`, `Designation`, `Emp. code`, `WhatsApp`, `Status: active`) imported from `isp_automation_prod.dump` (`Alamgir Hossen` through `Shahid Sarwar Sajeeb`).
  - Added `/api/whatsapp/staff`, `/api/whatsapp/staff/<id>` (`PATCH`/`DELETE`), and `/api/whatsapp/staff/report` endpoints plus automatic sender attribution on the live WhatsApp Ops inbox (`Name (Designation · Emp. code)`).
  - Added full **Staff & Teams** modal under WhatsApp Ops (`Directory` with Add/Edit/Deactivate/Delete per member grouped by team, and `Activity Report` tab with unrecognised sender quick-add).
- **WhatsApp Groups Manager Enhancements**:
  - Added **Add Group bar** (`WA Group ID`, `Title`, `NGNC Tag`, `Add` -> `POST /api/whatsapp/groups/add`), **Search & Tag Filter** (`X of Y groups`), and per-row **Delete** action (`DELETE /api/whatsapp/groups/<jid>`).
  - Enabled **Tagged NGNC Groups Only** filtering across Web UI, Desktop (`NGNC Only` / `All Groups`), and Android (`versionCode = 11001`).
- **Deployment Hardening (`database.py`, `deploy.py`)**:
  - Made Gunicorn multi-worker group/staff seeding race-safe (`INSERT OR IGNORE`) and added pre-flight syntax & DB checks in `deploy.py` before restarting remote services.
- **Versioned Artifacts (`v1.10.1`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.1.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.1.apk`

---

## v1.10.0 (2026-12-01) — NGNC WhatsApp Installation & Troubleshoot Module (WhatsApp Autopilot Integration)

### Highlights
- **Built-in WhatsApp Web Bridge (`whatsapp-bridge/server.js`, Port `3050`)**:
  - Integrated directly from `WhatsApp Autopilot` architecture using `@whiskeysockets/baileys` (`6.7.24`) with persistent multi-file auth (`whatsapp-bridge/auth_state/`), QR code DataURL pairing, 60-second cached `groupFetchAllParticipating()`, `@lid`-to-phone mapping, `isPlumbing` protocol filter, `CIPHERTEXT` handling, and HMAC-derived `.ngnc_secret` bridge authentication (`X-WA-Bridge-Secret`).
  - Runs automatically in `start-local.bat` and remote Kubernetes pod `deploy.py` (`start.sh`) with portable Node v22 LTS (`/.tools/node`).
- **NGNC Installation & Troubleshoot Bilingual Classifier ([whatsapp_classifier.py](file:///D:/AI-Projects/NGNC-Dashboard/whatsapp_classifier.py))**:
  - Ported from `WhatsApp Autopilot`'s Bangla / Banglish / English rules (`issueTaxonomy.js`, `ruleExtractor.js`, `resolutionDetector.js`) with Unicode NFC normalization, Bengali digit conversion (`০-৯`), and Bangladeshi mobile masking (`01XXXXXXXXX`) prior to ID extraction.
  - Classifies messages into **`installation`** (`installation`, `olt_provisioning`, `fiber_splicing`, `link_shifting`) and **`troubleshoot`** (`fiber_los`, `no_internet`, `pppoe_disconnect`, `router_offline`, `network_equipment`, `slow_internet`, `high_ping`, `video_buffering`, `credential_reset`, `bandwidth_change`, `power_issue`), plus extracts CR#, TKI#, Client IDs, VLAN tags, OLT/PON names, and Optical Power (`dBm`).
- **Dedicated SQLite Store (`whatsapp_ops.db`) & Authenticated Flask APIs (`app.py`, `database.py`)**:
  - Group tagging (`Installation & Troubleshoot`, `Installation Only`, `Troubleshoot Only`, `Auto-Detect`, `Ignore`) with instant message reclassification.
  - Endpoints: `/whatsapp/`, `/api/whatsapp/status`, `/api/whatsapp/qr`, `/api/whatsapp/connect`, `/api/whatsapp/disconnect`, `/api/whatsapp/logout` (admin-only), `/api/whatsapp/groups`, `/api/whatsapp/groups/tag`, `/api/whatsapp/sync`, `/api/whatsapp/messages`, `/api/whatsapp/ingest` (external webhook/relay compatible), `/api/whatsapp/send`, and 1-click `/api/whatsapp/messages/<id>/create-task`.
- **Full Cross-Platform UI (Web, Desktop & Android)**:
  - **Web Console** ([static/whatsapp/index.html](file:///D:/AI-Projects/NGNC-Dashboard/static/whatsapp/index.html)): Header `WhatsApp Ops` button, QR pairing modal, Group Tagging modal, live KPI cards, Installation/Troubleshoot filter chips, 1-click `+ Start Task` / `+ Pending`, and direct `Reply in WA`.
  - **Windows Desktop Widget** ([desktop_app/ngnc_desktop.py](file:///D:/AI-Projects/NGNC-Dashboard/desktop_app/ngnc_desktop.py)): Native `WhatsApp` tab + `WhatsApp Ops` button inside `Full Web` mode with filter chips and 1-click `+ Start Task`.
  - **Android Companion App** ([MainActivity.kt](file:///D:/AI-Projects/NGNC-Dashboard/android_app/app/src/main/java/com/link3/ngncdashboard/MainActivity.kt)): Dedicated `WA Ops` bottom tab (`All Relevant`, `Install`, `T-Shoot`) with 1-tap `+ Start Task` (`versionCode = 11000`).
- **Versioned Artifacts (`v1.10.0`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.10.0.exe`
  - `builds/NGNC-Dashboard-Android-v1.10.0.apk`

---

## v1.9.0 (2026-12-01) — NCSS Task Management Module, Modular SQLite Databases & PWA Support

### Highlights
- **NCSS Task Management Module**:
  - Added live **NCSS Tasks** Quick Launcher widget inside the Portal Quick Links bar displaying real-time `Unassigned`, `Pending`, and `Today Total` counters (`db_get_ncss_summary` via `/api/dashboard`).
  - Added full NCSS Task Management modal (`#ncssTasksModal`) with category tagging (`Installation`, `Troubleshooting / Support`, `Shifting / Migration`, `Configuration / CR`, `Other`), live duration timers, search & multi-filter controls (`Scope`, `User`, `Category`, `Status`), and dedicated sub-modals for **Assign / Transfer** (`#ncssReassignModal`), **Progress Update / Edit** (`#ncssUpdateModal`), **Move to Pending** (`#ncssPendingModal`), and **Assignment & Status History** (`#ncssHistoryModal`).
  - Implemented backend REST endpoints (`/api/ncss-tasks`, `/api/ncss-tasks/<task_id>`, `/api/ncss-tasks/export`) with Admin-only unassignment enforcement, 2-way synchronization into `tasks.db` (`_sync_ncss_to_main_task`), and Excel export (`NCSS_Tasks` sheet).
- **Modular SQLite Database Architecture (`database.py`)**:
  - Split module storage into dedicated WAL-mode SQLite databases: `ncss_tasks.db`, `projects.db`, `duty_roster.db`, and `engineer_breaks.db` alongside `tasks.db`, with automatic one-time non-destructive migration (`_migrate_legacy_tables_to_separate_dbs()`).
  - Updated `.gitignore`, `.git/info/exclude`, and `deploy.py` so live modular `.db` files are preserved on the server and excluded from Git commits.
- **Progressive Web App (PWA) Support**:
  - Added `static/manifest.json`, `static/sw.js` (`ngnc-tasks-pwa-v7`), `static/favicon.ico`, and `static/icons/` (`icon-192.png`, `icon-512.png`, `icon-maskable-192.png`, `icon-maskable-512.png`, `favicon.png`), wired into `static/index.html` and `static/script.js` (`beforeinstallprompt` & service worker registration).
- **Versioned Artifacts (`v1.9.0`)**:
  - `builds/NGNC-Dashboard-Desktop-v1.9.0.exe`
  - `builds/NGNC-Dashboard-Android-v1.9.0.apk`

---

## v1.8.2 (2026-11-30) — Unified Single-Folder Build Pipeline (`builds/`)

### Changes
- **Single-Folder Build Output (`D:\AI-Projects\NGNC-Dashboard\builds\`)**:
  - Updated [build_desktop.bat](file:///D:/AI-Projects/NGNC-Dashboard/desktop_app/build_desktop.bat) (`--distpath "%~dp0..\builds"`) and [build_android.bat](file:///D:/AI-Projects/NGNC-Dashboard/android_app/build_android.bat) so **all versioned Windows `.exe` and Android `.apk` builds** are emitted directly into one unified **`builds/`** directory.
  - Added root [build_all.bat](file:///D:/AI-Projects/NGNC-Dashboard/build_all.bat) to build both Desktop (`NGNC-Dashboard-Desktop-vX.Y.Z.exe`) and Android (`NGNC-Dashboard-Android-vX.Y.Z.apk`) in a single command without scattering outputs across multiple folders.
  - Consolidated existing `v1.8.0` and `v1.8.1` release binaries alongside `v1.8.2` in `builds/`.

---

## v1.8.1 (2026-11-30) — Direct Universal Live HTTPS NodePort (`203.76.96.218:30443`)

### Changes
- **Live External HTTPS Endpoint (`https://203.76.96.218:30443`)**:
  - Updated `DEFAULT_LIVE_URL` in [ngnc_desktop.py](file:///D:/AI-Projects/NGNC-Dashboard/desktop_app/ngnc_desktop.py) and default/`Live HTTPS` URLs in [MainActivity.kt](file:///D:/AI-Projects/NGNC-Dashboard/android_app/app/src/main/java/com/link3/ngncdashboard/MainActivity.kt) from `:9443` to external Kubernetes NodePort **`https://203.76.96.218:30443`**.
  - Added automatic config migration from legacy `:9000` / `:9443` URLs to `https://203.76.96.218:30443` on both Windows Desktop and Android.
  - Enables universal direct pinned-TLS + Bearer-authenticated connections for all team members with **zero SSH tunnel required**, while preserving `Tunnel (:9443)` and `Local (:5050)` as fallback options.
- **Versioned Artifacts (`v1.8.1`)**:
  - `releases/v1.8.1/NGNC-Dashboard-Desktop-v1.8.1.exe`
  - `releases/v1.8.1/NGNC-Dashboard-Android-v1.8.1.apk`

---

## v1.8.0 (2026-11-29) — Secure Docked Supervisor Widget, Embedded Full Web View & Versioned Builds

### Highlights
- **Two-Layer Transport & Session Security**:
  - **Layer 1 (Self-Signed SAN SSL + Certificate/SPKI Pinning)**: Dual HTTP (`9000`) and HTTPS (`9443`) support (`NGNC_SSL=1`), SANs covering `203.76.96.218`, `10.42.0.11`, `127.0.0.1`, `10.0.2.2`, and `localhost`. Desktop `ApiClient` pins `desktop_app/server.crt`, WebView2 enforces SPKI pinning (`--ignore-certificate-errors-spki-list`), and Android `ApiClient` pairs System CAs with `R.raw.server_cert`.
  - **Layer 2 (Authentication & Rate Limiting)**: Per-user `scrypt` password hashing (`hash_password` / `verify_password`) with seamless legacy upgrade, SQLite login rate limiting (`429`), and HMAC-SHA256 Bearer token enforcement (`401`/`403`) across web, desktop, and mobile APIs without altering existing `tasks.xlsx` or admin/engineer credentials.
- **Redesigned Docked Supervisor Desktop Widget (`desktop_app/ngnc_desktop.py`)**:
  - Anchors to the right screen edge (`460px` compact width) with **zero-gap flush positioning directly on top of the Windows taskbar** using `DwmGetWindowAttribute` (`DWMWA_EXTENDED_FRAME_BOUNDS`).
  - **Transparency Controls**: Preset cycle button (`Solid 100%` / `Trans XX%`) plus inline live **Transparency** bar (`35%–100%` slider and `−` / `+` step buttons), synchronized to both the widget and embedded Web View.
  - **Auto-Hide on Application Overlap**: Automatically collapses to a slim `28x136` right-edge pill when another foreground application overlaps the docked area (`Hide:ON/OFF`), while ignoring interactions inside the widget or its embedded WebView child.
  - **High-Contrast White Button Text**: Explicit `#ffffff` text color (`text_color` and `text_color_disabled`) on `BACK (Go Online)` and all action controls.
  - **Reorganized Quick, Supervisor & Breaks Tabs**: Quick presets + 1-Tap Start + Break Mode controls; Supervisor KPIs (`Duty`, `Avail`, `Busy`, `Break`), status filters, search, and clickable engineer drill-down details; Breaks tab with category/engineer totals and daily log.
  - **Embedded Full Web View (`Full Web` tab / `Web` button)**: Hosts Edge WebView2 (`pywebview` via `--webview-host`) directly inside `web_host_frame` as a Win32 `WS_CHILD` (`SetParent`) panel — stays strictly inside the app boundary (no separate popup window), auto-authenticates via `localStorage`, intercepts `window.open`/`target="_blank"` navigation, and exposes `Dashboard`, `Customer Tracker`, `OLT T-Shoot`, `VLAN Search`, and `Reload` controls.
  - **One-Click `Init` / `Init Size` Restore**: Un-maximizes Windows `zoomed` or widened states back to the initial `460px` right-docked panel.
- **Android Companion App (`android_app/`, v1.8.0)**:
  - Synchronized SemVer (`versionName = "1.8.0"`, `versionCode = 10800`, dynamic `VERSION` & `BuildConfig.APP_VERSION` header/login display), bundled SAN SSL pinning + Bearer token auth, 1-tap Break Mode & Quick Task presets, and live Duty & Break Status dashboard.
- **Separate Versioned Release Artifacts**:
  - `releases/v1.8.0/NGNC-Dashboard-Desktop-v1.8.0.exe` (and `desktop_app/dist/NGNC-Dashboard-Desktop-v1.8.0.exe`)
  - `releases/v1.8.0/NGNC-Dashboard-Android-v1.8.0.apk` (and `android_app/app/build/outputs/apk/debug/NGNC-Dashboard-Android-v1.8.0.apk`)

---

## v1.7.0 (2026-11-29) — Quick Task Presets, Break Mode, Duty Analytics & Initial Native Clients
- Added Quick Task Presets (`/api/task-presets`, `/api/tasks/quick-finish`) and `1-Tap Start`.
- Added Button-driven Break Mode (`Break`, `Lunch Break`, `Evening Break`, `Dinner Break`, `Refreshment Break`, `Prayer Break`) + `BACK (Go Online)` (`/api/breaks/start`, `/api/breaks/back`, `/api/breaks/summary`).
- Added `/api/duty-status` real-time Duty, Availability, Busy-task, and category/engineer break analytics.
- Introduced initial Windows Desktop Console (`desktop_app/`) and Kotlin Jetpack Compose Android Console (`android_app/` v1.7.0).

---

## v1.6.0 & Earlier
- **v1.6.0**: Project Work multi-person tagging, Finish button with timestamp, roster import fix, customer tracker.
- **v1.5.0**: Huawei Bandwidth Rate-Limit & QoS Policy Generator and Security Console Password Pop-up Window.
- **v1.4.0**: Admin user-wise sorting and filtering on dashboard.
- **v1.3.0 – v1.3.3**: Hourly GitHub database sync, 4-column user-wise escalation hierarchy, MEETING category auto-detection, MIS status editing.
