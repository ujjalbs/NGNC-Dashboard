# Changelog

All notable changes to **NGNC-Dashboard** are documented in this file.
Format follows Semantic Versioning (`MAJOR.MINOR.PATCH`), synchronized with `VERSION`, `RELEASE_NOTES.md`, and `C:\Users\ujjal.biswas\.gemini\config\skills\ngnc-dashboard\SKILL.md`.

## [1.11.2] - 2026-12-01
### Added
- **In-App Upgrade Notifier & 1-Click Self-Updater (`app.py`, `deploy.py`, `desktop_app/ngnc_desktop.py`, `android_app/`)**: Added `GET /api/app/version`, `GET /api/app/download/<desktop|android>`, and `deploy.py` `app_releases/` sync; Windows Desktop EXE & Android APK now automatically detect newer server versions on login/startup and every 5 minutes, show an upgrade banner & modal with release notes + download progress, and launch the downloaded vX.Y.Z binary directly.

## [1.11.1] - 2026-12-01
### Fixed
- **WhatsApp `@lid` Staff Matching & Auto-Learning (`whatsapp-bridge/server.js`, `database.py`)**: Extracted participant `lid <-> phoneNumber` pairs in `refreshGroupDirectory()`, added `wa_staff.wa_lid` column with automatic `@lid` persistence on normalized staff name match (`"Md Rana Mridha"`, `"Momin"` -> `wa_staff`), added `service up` solve phrase recognition, and ran `backfill_staff_ack_tracking_v2`.

## [1.11.0] - 2026-12-01
### Added
- **Outside-Staff WhatsApp SLA Tracking (`whatsapp-bridge/server.js`, `database.py`, `app.py`)**: Track every non-staff message in tracked NGNC groups (`is_staff_sender = 0`) through `unread` -> `acknowledged` (on active staff reaction/reply via Baileys `messages.reaction`, `quoted_wa_message_id`, or ID/thread match) -> `solved` (when staff posts `solved`/`done`/`fixed`/`সমাধান`/`হয়েছে`), plus `wa_message_events` audit log, `POST /api/whatsapp/internal/events`, `POST /api/whatsapp/messages/<id>/ack`, and one-time cleanup `backfill_staff_ack_tracking_v1`.
- **Dashboard Tracker Table & Unanswered Group Counts (`static/index.html`, `static/script.js`, `static/style.css`, `static/whatsapp/index.html`, `android_app/`)**: Updated **WhatsApp OPS** widget to display unanswered outside-staff counts (`unread_*`), added **WhatsApp Outside-Staff Request Tracker** table on the Main Dashboard, and added `UNREAD`/`ACKNOWLEDGED`/`SOLVED` KPIs, Table View, and Ack/Solve controls across `/whatsapp/` and Android (`1.11.0`).

## [1.10.8] - 2026-12-01
### Added
- **Main Dashboard `WhatsApp OPS` Quick Widget (`static/index.html`, `static/style.css`, `static/script.js`, `app.py`)**: Added live **WhatsApp OPS** widget beside **NCSS Tasks** inside Portal Quick Links bar showing total count (`#waWidgetTotal`) and clickable category pills (`Installation`, `T-Shoot`, `SAT`) populated from `/api/dashboard-state` (`wa_summary`) that deep-link straight to the matching category in `/whatsapp/`.

## [1.10.7] - 2026-12-01
### Fixed
- **Clean Separation of `SAT` vs `Troubleshoot` & `Installation` (`database.py`, `static/whatsapp/index.html`)**: Switched `SAT & NGNC` (`120363047149123050@g.us`) to dedicated `group_tag = 'sat'`, migrated existing `SAT & NGNC` messages to `ngnc_domain = 'sat'` (`migrate_sat_group_domain_v1`), and added purple `.msg-card.sat` styling so **SAT Only** shows strictly `SAT`-badged cards and **Troubleshoot Only** stays non-overlapping.

## [1.10.6] - 2026-12-01
### Added
- **SAT KPI Card & `SAT Only` Menu**: Added `today_sat` stat in `db_get_wa_stats()`, `sat` domain/group-tag filtering across `whatsapp_classifier.py`, `database.py`, and `app.py` (`/whatsapp/sat`), clickable **SAT** KPI card & top menu/toolbar chip in `static/whatsapp/index.html`, header **SAT Only** button in `static/index.html`, Desktop `SAT` chip + counter (`ngnc_desktop.py`), and Android `SAT` tab chip (`ApiClient.kt`, `MainActivity.kt`, `versionCode = 11006`).

## [1.10.5] - 2026-12-01
### Changed & Added
- **Strict 3-Group NGNC Whitelist (`database.py`, `app.py`)**: Pruned all unrelated WhatsApp groups so only `SAT & NGNC`, `NGNC(B2B,Infra)Installation`, and `NGNC(B2B,Infra)Troubleshooting` remain (`3 of 3 groups`), stopped Baileys sync/ingest from auto-adding the other 172 groups, and added `POST /api/whatsapp/groups/prune` + **Keep Only Tagged** UI action.
- **Separate `Troubleshoot Only` Menu (`static/index.html`, `static/script.js`, `static/whatsapp/index.html`, `desktop_app/ngnc_desktop.py`, `app.py`)**: Added dedicated **Troubleshoot Only** header/nav buttons linking straight to `/whatsapp/?domain=troubleshoot` (`/whatsapp/troubleshoot`), plus topbar **All WA Ops / Installation Only / Troubleshoot Only** switcher tabs.

## [1.10.4] - 2026-12-01
### Fixed
- **Service Worker & Cache Busting**: Bumped `static/sw.js` to `ngnc-tasks-pwa-v8` with Network-First handling for HTML navigations and `/whatsapp/`, plus `Cache-Control: no-store` in `app.py` so updated WhatsApp UI takes effect immediately.
- **QR Freshness & Scan Quality**: Increased QR `margin: 4` / `scale: 8`, shortened UI poll interval to `1s`, and auto-restarts QR generation when opening **Connect / QR** if the cached QR is older than `12s`.

## [1.10.3] - 2026-12-01
### Added & Fixed
- **Specific-Number Pairing Code Mode**: Added `POST /api/whatsapp/pairing-code` (`/pairing-code` in `whatsapp-bridge/server.js`) and UI **Link via Code** flow (`static/whatsapp/index.html`) calling `sock.requestPairingCode(digits)` for pairing a specific WhatsApp number without needing QR camera scanning, plus optional `target_phone` lock on QR linking.
- **QR Validity & Post-Scan Handshake Fix**: Switched bridge fingerprint to `Browsers.ubuntu('Chrome')`, cleared stale QR images immediately on socket `close`, enlarged QR quiet-zone (`margin: 3`, `scale: 7`), gated `pollQr()` strictly to `connecting` sockets, and handled `515 restartRequired` with an immediate `250ms` reconnect.

## [1.10.2] - 2026-12-01
### Fixed
- **WhatsApp Bridge (`whatsapp-bridge/server.js`)**: Resolved live WhatsApp Web protocol version via `fetchLatestWaWebVersion()` (with fallback and `WA_VERSION` override) plus Baileys connection timeouts (`60s` connect / `120s` query / `25s` keepalive), eliminating the `405 Connection Failure` that prevented QR code generation.
- **QR Pairing Modal (`static/whatsapp/index.html`)**: Auto-initiates pairing when opening **Connect / QR** while disconnected, surfaces `lastError` / HTTP auth errors cleanly, and bumps companion APK/EXE builds (`v1.10.2`, `versionCode = 11002`).

## [1.10.1] - 2026-12-01
### Added
- Pre-seeded Link3 NGNC WhatsApp groups from `WhatsApp Autopilot` (`isp_automation_prod.dump`) in `database.py`:
  - `120363047149123050@g.us` (`SAT & NGNC`, tag `both`)
  - `120363211529202689@g.us` (`NGNC(B2B,Infra)Troubleshooting`, tag `troubleshoot`)
  - `120363227435886041@g.us` (`NGNC(B2B,Infra)Installation`, tag `installation`)
- Added **Staff & Teams (NGNC-Engineer 16)** directory & WhatsApp activity reporting under `/whatsapp/`:
  - `wa_staff_teams` & `wa_staff` tables in `whatsapp_ops.db` with canonical BD WhatsApp phone normalization (`880...` digits & JID) and pre-seeded 16 NGNC Engineers (`Alamgir Hossen` through `Shahid Sarwar Sajeeb`).
  - `/api/whatsapp/staff`, `/api/whatsapp/staff/<id>` (`PATCH`/`DELETE`), and `/api/whatsapp/staff/report` REST APIs + automatic inbox sender attribution.
  - Web modal (`Staff & Teams`) with **Directory** (Add/Edit/Deactivate/Delete grouped by team) and **Activity Report** tab.
- Added `POST /api/whatsapp/groups/add`, `DELETE /api/whatsapp/groups/<path:jid>`, and `tagged_only` filtering on `GET /api/whatsapp/messages` (`app.py`, `database.py`).
- Upgraded Web UI **WhatsApp Groups** modal (`static/whatsapp/index.html`), Desktop `WhatsApp` tab (`NGNC Only` / `All Groups`), and Android `ApiClient.kt` (`versionCode = 11001`).
- Hardened concurrent Gunicorn worker seeding (`INSERT OR IGNORE`) in `database.py` and added pre-flight syntax/DB checks in `deploy.py`.

## [1.10.0] - 2026-12-01
### Added
- **Integrated NGNC WhatsApp Operations Module** (derived from `D:\AI-Projects\WhatsApp Autopilot`):
  - Node.js `@whiskeysockets/baileys` sidecar bridge (`whatsapp-bridge/server.js`, port `3050`) with QR pairing, `@lid` phone resolution, group sync cache, outbound reply, and `.ngnc_secret` SHA-256 bridge auth (`X-WA-Bridge-Secret`).
  - Bangla / Banglish / English NGNC Installation & Troubleshoot classifier (`whatsapp_classifier.py`) with CR#/TKI#/Client ID, VLAN, OLT/PON, and optical dBm extraction.
  - Dedicated `whatsapp_ops.db` SQLite WAL store (`wa_groups`, `wa_messages`, `wa_settings`) and Flask endpoints (`/whatsapp/`, `/api/whatsapp/*`, including 1-click task creation `/api/whatsapp/messages/<id>/create-task`).
  - Web UI hub (`static/whatsapp/index.html` + `WhatsApp Ops` header button), Desktop `WhatsApp` tab & `Full Web` shortcut (`ngnc_desktop.py`), and Android `WA Ops` tab (`ApiClient.kt`, `MainActivity.kt`, `versionCode = 11000`).
  - Remote pod Node 22 LTS auto-provisioning and daemon startup in `deploy.py` (`start.sh`) plus local launcher updates in `start-local.bat` / `stop-local.bat`.

## [1.9.0] - 2026-12-01
### Added
- **NCSS Task Management Module** (`app.py`, `database.py`, `static/index.html`, `static/script.js`, `static/style.css`):
  - Dedicated `/api/ncss-tasks` (`GET`, `POST`), `/api/ncss-tasks/<task_id>` (`PUT`, `DELETE`), and `/api/ncss-tasks/export` (`GET`) endpoints, plus live `ncss_summary` payload in `/api/dashboard`.
  - Categories (`Installation`, `Troubleshooting / Support`, `Shifting / Migration`, `Configuration / CR`, `Other`), 2-way sync between `ncss_tasks.db` and main `tasks.db`, Admin-restricted unassignment guard, live active timers, assignment/transfer/pending/update/history modals, Portal Quick Links NCSS widget (`Unassigned`, `Pending`, `Today Total`), and Excel `NCSS_Tasks` export sheet.
- **Modular SQLite Database Architecture** (`database.py`):
  - Separated module tables into dedicated WAL-mode SQLite databases (`ncss_tasks.db`, `projects.db`, `duty_roster.db`, `engineer_breaks.db`) alongside `tasks.db`, with automatic one-time safe migration (`_migrate_legacy_tables_to_separate_dbs()`).
- **Progressive Web App (PWA) Support** (`static/manifest.json`, `static/sw.js`, `static/favicon.ico`, `static/icons/*`, `static/index.html`, `static/script.js`):
  - Added web app manifest (`NGNC Tasks`), service worker (`ngnc-tasks-pwa-v7`) with network-first `/api/` handling and stale-while-revalidate static shell caching, app shortcuts, and maskable/standard icons.
- **Build & Packaging**:
  - Updated `VERSION` to `1.9.0`, `strings.xml` to `v1.9.0`, and `.gitignore` / `.git/info/exclude` / `deploy.py` to protect all new modular `.db` files; built `v1.9.0` Desktop EXE & Android APK (`versionCode = 10900`).

## [1.8.2] - 2026-11-30
### Changed
- Unified Desktop (`build_desktop.bat`) and Android (`build_android.bat`) build outputs into a single `builds/` directory (`builds/NGNC-Dashboard-Desktop-vX.Y.Z.exe` and `builds/NGNC-Dashboard-Android-vX.Y.Z.apk`) instead of separate nested dist/release folders.
- Added root `build_all.bat` unified one-click builder for both platforms (`versionCode = 10802`).

## [1.8.1] - 2026-11-30
### Changed
- Switched primary `Live HTTPS` server URL across Desktop (`ngnc_desktop.py`) and Android (`MainActivity.kt`) from `:9443` to reachable external NodePort `https://203.76.96.218:30443` with automatic migration from legacy `:9000`/`:9443` saved URLs.
- Prioritized direct `https://203.76.96.218:30443` auto-detection on fresh launches so all team members connect directly with pinned SAN SSL + Bearer auth and zero SSH tunnel setup.
- Built separate `v1.8.1` Desktop EXE and Android APK artifacts (`versionCode = 10801`).

## [1.8.0] - 2026-11-29
### Added
- Centralized SemVer source in `VERSION` (`1.8.0`), dynamic build output naming for Desktop (`NGNC-Dashboard-Desktop-v1.8.0.exe`) and Android (`NGNC-Dashboard-Android-v1.8.0.apk`), and archived per-version outputs under `releases/v1.8.0/`.
- Layer 1 SAN SSL (`9443`) + certificate/SPKI pinning across Desktop (`server.crt` & WebView2), Android (`R.raw.server_cert`), and dual HTTP/HTTPS server runner (`deploy.py` / `app.py`).
- Layer 2 `scrypt` password hashing, SQLite login attempt rate limiting (`login_attempts`), and HMAC-SHA256 Bearer token authentication across all `/api/*` endpoints (`database.py`, `app.py`, web `fetch` interceptor).
- Compact right-docked Desktop Supervisor & Engineer Widget (`460px`) with `DWMWA_EXTENDED_FRAME_BOUNDS` zero-gap taskbar alignment (`BOTTOM_GAP: 0`).
- Transparency preset button (`Solid 100%` / `Trans XX%`) plus inline live `35%–100%` Transparency slider bar synced to parent + embedded WebView2.
- Win32 foreground-overlap Auto-Hide to `28x136` right-edge pill (`Hide:ON/OFF`) and `Pin:ON/OFF` always-on-top toggle.
- Supervisor tab (`Duty`, `Avail`, `Busy`, `Break` KPIs, filters, search, engineer drill-down panel) and Breaks analytics tab.
- Embedded Edge WebView2 `Full Web` mode (`WS_CHILD` `SetParent` strictly inside `web_host_frame`, auto-injected Bearer `localStorage` session, in-frame navigation for `/`, `/customer-tracker`, `/olt-t-shoot`, `/vlan-search`, and `window.open`/`target="_blank"` capture).
- Dedicated `Init` / `Init Size` button in header Row 1 and `Full Web` toolbar to un-maximize (`zoomed` -> `normal`) and snap back to initial `460px` docked bounds.
- Android `v1.8.0` Compose UI version synchronization (`BuildConfig.APP_VERSION`, `strings.xml`, `build_android.bat`).

### Fixed
- Fixed dim disabled font contrast on `BACK (Go Online)` by enforcing `text_color="#ffffff"` and `text_color_disabled="#ffffff"` across all states.
- Fixed Windows 125% DPI scaling geometry offset that clipped right-side controls and extended behind the taskbar.
- Fixed WebView2 WinForms cross-thread `Opacity`/`TopMost` blocking and stdin `readline()` buffering in `--webview-host` subprocess IPC.

## [1.7.0] - 2026-11-29
### Added
- Quick Task Entry presets, `1-Tap Start`, Break Mode controls, Duty & Break Status analytics (`/api/duty-status`, `/api/breaks/*`), initial Desktop and Android (`v1.7.0`) clients (`b4cb121`).
