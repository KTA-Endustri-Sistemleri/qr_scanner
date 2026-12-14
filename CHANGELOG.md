# Changelog

<!-- version list -->

## v1.4.0 (2026-12-14)

### Bug Fixes

- Scope qr_lock_updated realtime room and harden lock/ui edges
  ([`8bcab8c`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/8bcab8c847034613b52d13ca5d8aba4117eae8fc))

- Show explicit error and retry states in manager lock dashboard
  ([`30523c7`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/30523c7ce98e3eb64316febe11f29ce24cbe3b1d))

### Chores

- Remove obsolete memory-bank directory
  ([`f0abbf6`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/f0abbf6d4a4d880b13f5db1688c3ec2a84ed30a2))

### Continuous Integration

- Align GitHub Actions workflows with erpnextkta CI base image
  ([`3c931da`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/3c931da4a0cdf232f7518a9d009e91832b798376))

- Configure python-semantic-release for automated versioning and tags
  ([`77b2975`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/77b29751283a00dd7f3557b74f43f91334ff61e9))

### Documentation

- Add remote unlock and lock audit log spec and implementation plan
  ([`83f8de0`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/83f8de035ed35b2a5044e971c241d7f6f2d8d4f3))

### Features

- Add duplicate context, confirmation, and audit history tab to manager dashboard
  ([`39c0170`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/39c0170126a6dd3aff65b5ff62e71613720602df))

- Add legacy lock migration patch and update install hooks
  ([`6ef856d`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/6ef856d286b0934ead9ccb7db26afaaf60a169ab))

- Add lock status, history, and audit-logged remote_unlock endpoints
  ([`e68e83f`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/e68e83f3822b53739fea465a9c27ea8b192f9fdd))

- Add QR Scan Lock Log doctype and consecutive window setting
  ([`a16c55c`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/a16c55cbaea7babe4154b120142a56a7232f8977))

- Convert operator LockDialog to read-only waiting screen with polling fallback
  ([`bedaaba`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/bedaabaf4e57c202e164916e721f420deeebb798))

- Replace password unlock with lock log classification in create_scan
  ([`9e614f2`](https://github.com/KTA-Endustri-Sistemleri/qr_scanner/commit/9e614f2e44ce85249cc7511f3eb60f7b2585b0a5))


## [1.3.1] - 2026-03-06
### 🔒 Security / Database Hardening
- **Server-Side UI Locking**: Migrated the lock screen boolean tracking from client-side `localStorage` to Frappe's database (`custom_qr_locked` on the `User` DocType) completely neutralizing cache-clearing circumvention.
- **Race Condition Immunity**: Enforced a `UNIQUE` SQL index on the `qr_code` field inside the `QR Scan Record` table via `make_property_setter`. Backend now safely captures `frappe.UniqueValidationError` to trigger lock screens.

### ✨ Administrative Features
- **Remote Unlock Dashboard (WebSocket)**: Added a new `QR Scanner Manager` administrative panel (`/app/qr-scanner-locked-users`) powered by Vue 3.
- Managers can now observe actively locked factory terminals in real time and hit **"Unlock"** to drop the operator's red lock screen remotely via `frappe.publish_realtime('qr_unlock_remote')` websockets.

---

## [1.3.0] - 2025-11-17
### ♻️ Internal Refactor / Frontend
- Migrated desk page UI to **Vue 3 + TypeScript + Pinia** while preserving original behaviors:
  - In-card **opaque overlays** (loading/success/warning) with same timings (`ui_cooldown_ms`, `success_toast_ms`)
  - **Duplicate → fullscreen red lock** flow unchanged (persist + unlock watchdog)
  - **33-char validation** & debounce kept client-side; server `invalid_length` handled
  - **Haptics** (beep/vibrate) extracted into `haptics.ts`
  - **Device meta** collection split into composables (background model resolution + UA)
- Introduced a small **page loader** that `frappe.require`’dan sonra `window.qrScanner.mount(...)` çağırır.
- All overlays & lock are **scoped styles** inside components (no global leakage).

### 🔧 Build & Bundling
- Single entry bundle: `qr_scanner.bundle.js` (TS/ESM).
- `window.qrScanner = { mount }` exposed for `frappe.pages['qr_scanner']` boot.
- No server-side schema changes.

### ⚠️ Compatibility
- Backward compatible. If you previously hotlinked old JS, switch to `frappe.require(['qr_scanner/qr_scanner.bundle.js', 'qr_scanner.bundle.js'])`.

### 🚀 Upgrade
```bash
bench build && bench restart
# gerekirse cache:
bench clear-cache
```

---

## [1.2.0] - 2025-11-01
### ✨ UI/UX
- **In-card opaque overlays** replace floating toasts:
  - 🔄 **Processing** → blue overlay (duration from `ui_cooldown_ms`)
  - ✅ **Success** → green overlay (duration from `success_toast_ms`)
  - ⚠️ **Warning** → amber overlay (e.g., invalid QR length)
  - Overlays are fully opaque (no transparency) and **block input** during display.
  - Accessible ARIA roles/live regions added; overlays render **inside** the existing ERPNext card without altering default styling.
- **State machine helpers**: `setIdle()`, `setLoading()`, `setSuccess()`, `setWarning()` for predictable transitions.
- **Small-screen lock UX** (≤ 420×720): password + button stack vertically; Unlock button becomes 100% width.
- **Focus & feedback**: input auto-refocuses after flows; beep/vibrate maintained per settings.

### 📊 Record Details
- **Device/Client metadata** persisted on each scan (from `client_meta`):
  - `device_label`, `device_model`, `device_vendor`, `device_uuid`
  - `client_platform`, `client_lang`, `client_hw_threads`, `client_screen`, `client_user_agent`
- **Client-side validation**: QR code must be **exactly 33 characters** (warning overlay).  
  Server returns `invalid_length` for mismatches.

### 🧩 Internal / Refactor
- Desk page rebuilt as **class-based** (`QRScannerPage`) for clarity and testability.
- Non-critical tasks deferred (settings fetch, device model resolution) to keep first paint snappy.
- Moved jQuery-dependent DOM ops out of hot paths; plain JS for critical interactions.
- Timers and audio contexts are cleaned up reliably to avoid leaks.

### 🛠️ Migration
- **DocType change**: `QR Scan Record` updated with new device/client fields.
- **Index**: Ensure a **UNIQUE** index on `qr_code` (idempotent patch provided in `MIGRATION.md`).

### ⚙️ Version
- Bump: `1.1.1 → 1.2.0`
- Backward compatible after migration.

---

## [1.1.1] - 2025-10-25
### ✨ Improved UI & UX
- **Card Overlay System**  
  - Replaced old floating toasts with full-card **opaque overlays**.  
  - Blue overlay for **“Processing”**, green overlay for **“Success”**, fully blocking the input area.  
  - Overlays now use durations from:
    - `ui_cooldown_ms` → loading phase duration
    - `success_toast_ms` → success phase duration
  - Each overlay is opaque (no transparency) and includes accessible ARIA labels for better screen reader support.  
  - ERPNext’s default card design remains intact — overlays are drawn **inside** the existing card container.

- **State Machine Refactor**  
  - Added clean helper methods: `setIdle()`, `setLoading()`, and `setSuccess()` for UI transitions.  
  - Debounce, lock, and cooldown logic fully isolated for stability.

- **Enhanced Feedback Flow**  
  - Visual feedback no longer relies on toasts.  
  - Beep/vibrate still triggered as configured in `QR Scan Settings`.  
  - The user can configure overlay durations via settings without changing code.

### 🧩 Internal
- `qr_scanner/public/js/qr_scanner.js` fully refactored for clarity and performance.  
- Both cooldown and success overlay durations are now dynamically fetched from server settings.  
- Animations made smoother, with better cleanup of async timers.  
- UI is fully responsive — adapts to various container widths and dark mode.

### ⚙️ Version
- Bump: `1.1.0 → 1.1.1`
- Fully backward compatible; migration not required.

---

## [1.1.0] - 2025-10-24
### 🚀 Added
- **QR Scanner Workspace**  
  - New Workspace created (`QR Scanner`)  
  - Contents:
    - **QR Scanner Page** → Main scanning interface  
    - **QR Scanner Log** → Scan history  
    - **QR Scanner Settings** → Client-side configuration panel  
  - Workspace is automatically imported during install and migrate events via `install.py`.  
  - `MANIFEST.in` and `setup.py` updated to package workspace JSON with the app.

### 🧩 Internal
- `install.py` refactored:
  - `_import_workspace_json()` added  
  - Workspace JSON (`qr_scanner.json`) now imported automatically on install.  
  - Roles (`QR Scanner User`, `QR Scanner Manager`) and default settings are ensured at setup.  
- Minor version bump: `1.0.0 → 1.1.0`

### ⚙️ Compatibility
- Fully backward compatible.  
- Existing sites will auto-import Workspace after `bench migrate`.

---
