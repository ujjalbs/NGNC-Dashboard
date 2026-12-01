# Changelog

All notable changes to **NGNC-Dashboard** are documented in this file.
Format follows Semantic Versioning (`MAJOR.MINOR.PATCH`), synchronized with `VERSION`, `RELEASE_NOTES.md`, and `C:\Users\ujjal.biswas\.gemini\config\skills\ngnc-dashboard\SKILL.md`.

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
