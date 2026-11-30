# NGNC-Dashboard Release Notes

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
