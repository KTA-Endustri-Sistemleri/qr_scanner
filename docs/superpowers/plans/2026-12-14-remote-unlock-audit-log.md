# Remote Unlock & Lock Audit Log Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Remove password-based unlocking completely, make `QR Scan Lock Log` the single source of truth for active lock state and audit history with Consecutive vs. Historical duplicate classification, and upgrade both the operator lock screen and manager locked-users dashboard.

**Architecture:** Introduce `QR Scan Lock Log` indexed on `(locked_user, status)` as the single lock state and audit log, migrating legacy `User.custom_qr_locked = 1` flags via a post-migrate patch. Backend `qr_scanner/api.py` removes `verify_unlock_password`, enforces role guards and `lock_on_duplicate`, classifies duplicates against the user's latest `QR Scan Record` within `consecutive_window_sec`, and exposes read-only `get_lock_status`, enriched `get_locked_users`, `get_lock_history`, and `remote_unlock`. Vue 3 frontends convert `LockDialog.vue` to a detailed read-only waiting screen (WebSocket + 5s polling + manual status check) and `qr_scanner_locked_users/App.vue` to a 2-tab manager dashboard with confirmation on Historical duplicates.

**Tech Stack:** Frappe Framework / ERPNext (Python 3.10+, MariaDB), Vue 3 + TypeScript + Pinia, Frappe esbuild asset bundler (`bench build --app qr_scanner`), `FrappeTestCase` (`bench --site old.kta-endustri.com.tr run-tests`).

**Spec:** `docs/superpowers/specs/2026-12-14-remote-unlock-audit-log-design.md`

## Global Constraints

- Python formatting follows `pyproject.toml` `ruff`: line-length `110`, double quotes, tab indentation.
- `QR Scan Record` keeps `autoname: "field:qr_code"`, DB `UNIQUE` index, and existing legacy fields (`is_duplicate`, `status`, `metadata`, `device_id`) untouched.
- Zero password unlock pathways: `verify_unlock_password`, `_get_settings_password`, `QR Scan Settings.unlock_password`, and `site_config.qr_scanner_unlock_password` must be completely removed.
- Single source of truth for lock state: `QR Scan Lock Log` (`status = "Locked"`), with composite DB index on `(locked_user, status)`.
- `QR Scan Lock Log` permissions: `QR Scanner Manager` (`read=1, write=0, create=0, delete=0`), `System Manager` (`read=1, write=0, create=0, delete=1`), `QR Scanner User` (no direct DocType access).
- Unit tests must NEVER run `DELETE FROM tabQR Scan Record`; tests must clean up only their own test QR codes, test users, and test `QR Scan Lock Log` rows.
- Local Frappe site: `old.kta-endustri.com.tr` (bench dir `/home/frappe/frappe-bench`).

## Review Focus

- Concurrent identical scans triggering `frappe.UniqueValidationError` must roll back cleanly, classify the duplicate, commit a `QR Scan Lock Log` row (when `lock_on_duplicate=1`), and return `reason="duplicate", locked=True, lock_info=...` (pinned in Task 3).
- Classification boundary cases: `consecutive_window_sec = 0` (no time limit for user's latest scan), elapsed time > `consecutive_window_sec` -> `"Historical"`, intervening scan `A -> B -> A` by same user within window -> `"Historical"`, and another user scanning `A` within window -> `"Historical"` (pinned in Task 3).
- Authorization & anti-bypass boundaries: user without `QR Scanner User`/`QR Scanner Manager`/`System Manager` calling `create_scan` raises `frappe.PermissionError`; non-manager calling `remote_unlock` gets `ok=False`, calling `get_locked_users`/`get_lock_history` gets `[]`; `get_lock_status` only reads `frappe.session.user` and never mutates DB; `verify_unlock_password` is absent from `qr_scanner.api` (pinned in Tasks 3 & 4).
- Unlock idempotency, multi-row lock closure & history limit clamping: `remote_unlock` on unlocked user returns `ok=False`; `remote_unlock` closes all open `Locked` rows for `target_user`; `get_lock_history` clamps invalid/out-of-range limits (`0`, `9999`, `"abc"`) to `1..200` without error (pinned in Task 4).
- Legacy lock migration resilience: `migrate_user_locks_to_lock_log.execute()` is idempotent on repeated runs, skips users who already have an open `QR Scan Lock Log`, and is a no-op if `custom_qr_locked` column does not exist on `tabUser` (pinned in Task 2).

## File Structure

- **Create:**
  - `qr_scanner/qr_scanner/doctype/qr_scan_lock_log/__init__.py` — package marker.
  - `qr_scanner/qr_scanner/doctype/qr_scan_lock_log/qr_scan_lock_log.json` — `QR Scan Lock Log` DocType schema & permissions.
  - `qr_scanner/qr_scanner/doctype/qr_scan_lock_log/qr_scan_lock_log.py` — `QRScanLockLog(Document)` and `on_doctype_update()` composite index.
  - `qr_scanner/patches/migrate_user_locks_to_lock_log.py` — one-time post-migrate patch moving `User.custom_qr_locked=1` to `QR Scan Lock Log`.
- **Modify:**
  - `qr_scanner/qr_scanner/doctype/qr_scan_settings/qr_scan_settings.json` — remove `unlock_password`, add `consecutive_window_sec`.
  - `qr_scanner/qr_scanner/doctype/qr_scan_settings/qr_scan_settings.py` — cache `consecutive_window_sec`.
  - `qr_scanner/patches.txt` — register `qr_scanner.patches.migrate_user_locks_to_lock_log`.
  - `qr_scanner/install.py` — reload new DocType/Page, drop `custom_qr_locked` creation, add `consecutive_window_sec` default, fix workspace path.
  - `qr_scanner/api.py` — remove password unlock, enforce roles & `lock_on_duplicate`, classify duplicates, add lock log & read-only/history endpoints.
  - `qr_scanner/tests/test_api.py` — replace legacy tests with migration, scan/lock, classification, unlock/audit, and boundary tests.
  - `qr_scanner/public/qr_scanner/types.ts` — `DuplicateType`, `LockInfo`, `ClientSettings`, `CreateScanResponse`, `LockStatusResponse`.
  - `qr_scanner/public/qr_scanner/stores/qrScanner.ts` — read-only lock state, polling fallback, `checkLockStatus`, realtime cleanup.
  - `qr_scanner/public/qr_scanner/components/LockDialog.vue` — detailed read-only waiting screen (no password form).
  - `qr_scanner/public/qr_scanner/App.vue` — wire `LockDialog` props/events to `checkLockStatus`.
  - `qr_scanner/public/qr_scanner_locked_users/App.vue` — 2-tab manager dashboard (`Aktif Kilitliler` + `Kilit Geçmişi`) and `Historical` confirmation modal.
  - `qr_scanner/qr_scanner/workspace/qr_scanner/qr_scanner.json` — add `QR Scan Lock Log` link under `"Kısa Yollar"`.
- **Delete:**
  - `qr_scanner/public/qr_scanner/api.ts` — unused stale wrapper referencing `verify_unlock_password`.

---

### Task 1: `QR Scan Lock Log` DocType & `QR Scan Settings` Schema

**Files:**
- Create: `qr_scanner/qr_scanner/doctype/qr_scan_lock_log/__init__.py`
- Create: `qr_scanner/qr_scanner/doctype/qr_scan_lock_log/qr_scan_lock_log.json`
- Create: `qr_scanner/qr_scanner/doctype/qr_scan_lock_log/qr_scan_lock_log.py`
- Modify: `qr_scanner/qr_scanner/doctype/qr_scan_settings/qr_scan_settings.json`
- Modify: `qr_scanner/qr_scanner/doctype/qr_scan_settings/qr_scan_settings.py`

**Interfaces:**
- Produces: DocType `QR Scan Lock Log` (`name` `format:QRLOCK-{YYYY}-{#####}`, fields `locked_user`, `status`, `locked_at`, `duplicate_type`, `duplicate_qr_code`, `original_scan_time`, `original_scanned_by`, `device_label`, `ip_address`, `unlocked_by`, `unlocked_at`); `get_cached_settings()` returning `consecutive_window_sec: int`.

- [ ] **Step 1: Create `QR Scan Lock Log` DocType files**
  Create `qr_scan_lock_log/__init__.py` (empty), `qr_scan_lock_log.json` matching spec section 5.1 (`autoname: "format:QRLOCK-{YYYY}-{#####}"`, `allow_rename: 0`, `track_changes: 0`, `sort_field: "locked_at"`, `sort_order: "DESC"`, all 11 fields, permissions: `QR Scanner Manager` `read=1` only; `System Manager` `read=1, delete=1` only), and `qr_scan_lock_log.py` with `class QRScanLockLog(Document): pass` and `on_doctype_update()` calling `frappe.db.add_index("QR Scan Lock Log", ["locked_user", "status"])`.

- [ ] **Step 2: Update `QR Scan Settings` schema and cache helper**
  In `qr_scan_settings.json`, remove `unlock_password` and add `consecutive_window_sec` (`Int`, default `"60"`, label `"Consecutive Scan Window (sec)"`). In `qr_scan_settings.py`, add `"consecutive_window_sec": int(doc.get("consecutive_window_sec") if doc.get("consecutive_window_sec") is not None else 60)` in `get_cached_settings()` (preserve `0`!).

- [ ] **Step 3: Migrate site and verify schema, composite index, and settings**
  Run from `/home/frappe/frappe-bench`:
  `bench --site old.kta-endustri.com.tr migrate`
  `bench --site old.kta-endustri.com.tr execute frappe.db.sql --args '["SHOW INDEX FROM `tabQR Scan Lock Log`"]'`
  Expected: `migrate` exits 0; `QR Scan Lock Log` table has index on `(locked_user, status)`; `get_cached_settings()` includes `consecutive_window_sec`.

- [ ] **Step 4: Commit**
```bash
git add qr_scanner/qr_scanner/doctype/qr_scan_lock_log qr_scanner/qr_scanner/doctype/qr_scan_settings
git commit -m "feat: add QR Scan Lock Log doctype and consecutive window setting"
```

---

### Task 2: Legacy Lock Migration Patch & `install.py` Updates

**Files:**
- Create: `qr_scanner/patches/migrate_user_locks_to_lock_log.py`
- Modify: `qr_scanner/patches.txt`
- Modify: `qr_scanner/install.py`
- Test: `qr_scanner/tests/test_api.py`

**Interfaces:**
- Consumes: `QR Scan Lock Log` DocType (Task 1).
- Produces: `qr_scanner.patches.migrate_user_locks_to_lock_log.execute()`, updated `install.py` (`_reload_all`, `_ensure_settings_defaults`, `_import_workspace_json` without `custom_qr_locked` creation).

- [ ] **Step 1: Write failing tests in `qr_scanner/tests/test_api.py`**
  Add `TestLegacyLockMigration(FrappeTestCase)` testing:
  - `test_migrates_locked_user_and_resets_flag`: ensures `custom_qr_locked` exists on test user (`1`), calls `execute()`, asserts 1 `QR Scan Lock Log` (`status="Locked"`, `duplicate_type="Legacy"`, `duplicate_qr_code=None`) and `custom_qr_locked == 0`.
  - `test_idempotent_and_skips_existing_open_lock`: calling `execute()` twice or when user already has `status="Locked"` log creates no duplicate open log.
  - `test_noop_when_column_missing`: mocks `frappe.db.has_column("User", "custom_qr_locked") -> False` and asserts `execute()` returns cleanly without error.

- [ ] **Step 2: Run test to verify it fails**
  Run: `bench --site old.kta-endustri.com.tr run-tests --app qr_scanner --module qr_scanner.tests.test_api --test TestLegacyLockMigration`
  Expected: FAIL (`ModuleNotFoundError: No module named 'qr_scanner.patches.migrate_user_locks_to_lock_log'`).

- [ ] **Step 3: Implement patch, register in `patches.txt`, and update `install.py`**
  - In `migrate_user_locks_to_lock_log.py`, `execute()` checks `frappe.db.has_column("User", "custom_qr_locked")`; queries `User` with `custom_qr_locked=1`; skips any user who already has `QR Scan Lock Log` with `status="Locked"`; inserts `QR Scan Lock Log` (`status="Locked"`, `duplicate_type="Legacy"`, `locked_at=now_datetime()`); resets `custom_qr_locked=0` (`update_modified=False`).
  - Append `qr_scanner.patches.migrate_user_locks_to_lock_log` under `[post_model_sync]` in `patches.txt`.
  - In `install.py`: reload `qr_scan_lock_log` DocType and `qr_scanner_locked_users` Page in `_reload_all()`; remove `_ensure_custom_fields()` and its calls in `after_install`/`after_migrate`; add `"consecutive_window_sec": 60` in `_ensure_settings_defaults()`; fix `_import_workspace_json()` path to `frappe.get_app_path("qr_scanner", "qr_scanner", "workspace", "qr_scanner", "qr_scanner.json")`.

- [ ] **Step 4: Run tests and migrate to verify pass**
  Run:
  `bench --site old.kta-endustri.com.tr migrate`
  `bench --site old.kta-endustri.com.tr run-tests --app qr_scanner --module qr_scanner.tests.test_api --test TestLegacyLockMigration`
  Expected: PASS.

- [ ] **Step 5: Commit**
```bash
git add qr_scanner/patches/migrate_user_locks_to_lock_log.py qr_scanner/patches.txt qr_scanner/install.py qr_scanner/tests/test_api.py
git commit -m "feat: add legacy lock migration patch and update install hooks"
```

---

### Task 3: Backend Core — Role Guard, Duplicate Classification & Lock Creation

**Files:**
- Modify: `qr_scanner/api.py`
- Test: `qr_scanner/tests/test_api.py`

**Interfaces:**
- Consumes: `QR Scan Lock Log`, `QR Scan Settings` (`get_cached_settings` with `consecutive_window_sec`).
- Produces: `_get_active_lock(user: str) -> dict | None`, `_classify_duplicate(qr_code: str, current_user: str, window_sec: int) -> dict`, `get_client_settings() -> dict` (`server_locked`, `lock_info`), `create_scan(...) -> dict` (`locked`, `lock_info`), and removes `verify_unlock_password` & `_get_settings_password`.

- [ ] **Step 1: Write failing tests in `qr_scanner/tests/test_api.py`**
  Add `TestQRScannerScanAndLock(FrappeTestCase)` using per-test unique 33-char QR codes and scoped cleanup in `tearDown` (no `DELETE FROM tabQR Scan Record`), asserting:
  - `test_verify_unlock_password_removed`: `not hasattr(qr_scanner.api, "verify_unlock_password")` and `not hasattr(qr_scanner.api, "_get_settings_password")`.
  - `test_create_scan_requires_scanner_role`: user without `QR Scanner User`/`QR Scanner Manager`/`System Manager` raises `frappe.PermissionError`.
  - `test_valid_scan_and_invalid_length`: 33-char valid scan inserts `QR Scan Record`; invalid length returns `ok=False, reason="invalid_length"`.
  - `test_consecutive_duplicate_same_user_within_window`: scanning `A` then `A` creates lock log with `duplicate_type="Consecutive"`, `original_scanned_by`, `original_scan_time`, and returns `reason="duplicate", locked=True, lock_info`.
  - `test_historical_duplicate_intervening_scan_and_other_user`: `A -> B -> A` by same user within window -> `"Historical"`; user1 scans `A`, user2 scans `A` within window -> `"Historical"`.
  - `test_consecutive_window_expired_and_zero_window`: `window_sec=1` with backdated `original_scan_time` -> `"Historical"`; `window_sec=0` (unlimited) -> `"Consecutive"`.
  - `test_lock_on_duplicate_disabled_does_not_lock`: with `lock_on_duplicate=0`, duplicate returns `ok=True, created=False, reason="duplicate", locked=False` and creates 0 lock logs.
  - `test_already_locked_blocks_scan_and_get_client_settings`: locked user calling `create_scan` gets `reason="already_locked"` + `lock_info`; `get_client_settings()` returns `server_locked=True` and `lock_info`.
  - `test_unique_validation_error_race_condition`: simulate `frappe.db.exists` returning `False` (patch) when `QR Scan Record` already exists so `doc.insert` raises `UniqueValidationError` -> rollback + lock log created + `reason="duplicate", locked=True, lock_info`.

- [ ] **Step 2: Run test to verify it fails**
  Run: `bench --site old.kta-endustri.com.tr run-tests --app qr_scanner --module qr_scanner.tests.test_api --test TestQRScannerScanAndLock`
  Expected: FAIL (`verify_unlock_password` still exists, `PermissionError` not raised, `lock_info` missing).

- [ ] **Step 3: Implement core helpers, `get_client_settings`, and `create_scan` in `qr_scanner/api.py`**
  - Delete `_get_settings_password` and `verify_unlock_password`.
  - Define `SCANNER_ROLES = {"QR Scanner User", "QR Scanner Manager", "System Manager"}` and `MANAGER_ROLES = {"QR Scanner Manager", "System Manager"}` plus `_has_any_role(roles)`.
  - Implement `_serialize_lock_info(row)` and `_get_active_lock(user: str) -> dict | None` querying `QR Scan Lock Log` (`status="Locked"`, `order_by="locked_at desc"`, `limit=1`) and enriching `original_scanned_by_full_name`.
  - Implement `_classify_duplicate(qr_code: str, current_user: str, window_sec: int) -> dict` per spec section 5.3 (`now_datetime()` vs `original_scan_time = scan_time or creation`; latest scan of `current_user`).
  - Implement `_create_lock_log(qr_code: str, user: str, client_meta: dict, ip_addr: str | None) -> dict`: reads `consecutive_window_sec`, classifies duplicate, inserts `QR Scan Lock Log` (`ignore_permissions=True`), calls `frappe.db.commit()`, publishes `qr_lock_updated`, returns serialized `lock_info`.
  - Update `get_client_settings()` to include `consecutive_window_sec`, `server_locked: bool(active_lock)`, `lock_info: active_lock`.
  - Update `create_scan()` to enforce `SCANNER_ROLES`, check `_get_active_lock`, read `lock_on_duplicate` from `get_cached_settings()`, and on duplicate or `UniqueValidationError` (after `frappe.db.rollback()`) either create lock log (`locked: True, lock_info`) or return `locked: False` when `lock_on_duplicate == 0`.

- [ ] **Step 4: Run tests to verify pass**
  Run: `bench --site old.kta-endustri.com.tr run-tests --app qr_scanner --module qr_scanner.tests.test_api --test TestQRScannerScanAndLock`
  Expected: PASS.

- [ ] **Step 5: Commit**
```bash
git add qr_scanner/api.py qr_scanner/tests/test_api.py
git commit -m "feat: replace password unlock with lock log classification in create_scan"
```

---

### Task 4: Backend Remote Unlock, Read-Only Status & Audit History APIs

**Files:**
- Modify: `qr_scanner/api.py`
- Test: `qr_scanner/tests/test_api.py`

**Interfaces:**
- Consumes: `_has_any_role`, `_get_active_lock`, `MANAGER_ROLES`, `SCANNER_ROLES` (Task 3).
- Produces: `get_lock_status() -> dict`, `get_locked_users() -> list[dict]`, `get_lock_history(limit: int = 50) -> list[dict]`, `remote_unlock(target_user: str, lock_name: str | None = None) -> dict`.

- [ ] **Step 1: Write failing tests in `qr_scanner/tests/test_api.py`**
  Add `TestQRScannerUnlockAndAudit(FrappeTestCase)` asserting:
  - `test_get_lock_status_readonly`: returns `{"locked": False, "lock_info": None}` when unlocked, `{"locked": True, "lock_info": {...}}` when locked, never modifies DB; unauthorized user raises `frappe.PermissionError`.
  - `test_get_locked_users_and_history_permissions_and_enrichment`: non-manager gets `[]` for both `get_locked_users()` and `get_lock_history()`; manager gets `locked_user_full_name`, `original_scanned_by_full_name`, `duplicate_type`, `duplicate_qr_code`, `locked_at` (and `unlocked_by_full_name`, `unlocked_at` in history).
  - `test_get_lock_history_limit_clamping`: invalid/out-of-range limits (`0`, `9999`, `"abc"`) clamp safely to `1..200` without exception.
  - `test_remote_unlock_closes_all_open_locks_and_permits_manager_self_unlock`: non-manager gets `ok=False`; manager unlocking another user or themselves closes all open `Locked` rows for `target_user`, sets `unlocked_by` + `unlocked_at`, publishes `qr_unlock_remote` and `qr_lock_updated` (mock/spy `frappe.publish_realtime`); unlocking already-unlocked user returns `ok=False`.

- [ ] **Step 2: Run test to verify it fails**
  Run: `bench --site old.kta-endustri.com.tr run-tests --app qr_scanner --module qr_scanner.tests.test_api --test TestQRScannerUnlockAndAudit`
  Expected: FAIL (`ImportError` for `get_lock_status`, `get_lock_history`).

- [ ] **Step 3: Implement `get_lock_status`, `get_locked_users`, `get_lock_history`, and `remote_unlock` in `qr_scanner/api.py`**
  - `get_lock_status()`: checks `SCANNER_ROLES`, calls `_get_active_lock(frappe.session.user)`, returns `{"locked": bool(lock_info), "lock_info": lock_info}`.
  - Helper `_enrich_user_names(rows, user_fields)`: batch-fetches `User.full_name` in one `frappe.get_all` query.
  - `get_locked_users()`: checks `MANAGER_ROLES` (returns `[]` otherwise), queries `QR Scan Lock Log` (`status="Locked"`, `order_by="locked_at desc"`), enriches `locked_user_full_name` and `original_scanned_by_full_name`.
  - `get_lock_history(limit: int = 50)`: checks `MANAGER_ROLES` (returns `[]` otherwise), clamps `limit` via `max(1, min(int(limit), 200))` with fallback `50`, queries `QR Scan Lock Log` (`order_by="locked_at desc"`, `limit_page_length=safe_limit`), enriches `locked_user_full_name`, `unlocked_by_full_name`, `original_scanned_by_full_name`.
  - `remote_unlock(target_user: str, lock_name: str | None = None)`: checks `MANAGER_ROLES`; queries all `Locked` rows for `target_user`; returns `{"ok": False, "msg": _("No active lock found for this user.")}` if none; updates each row (`status="Unlocked"`, `unlocked_by=frappe.session.user`, `unlocked_at=now_datetime()`) with `ignore_permissions=True`, commits, publishes `qr_unlock_remote` (`user=target_user`) and `qr_lock_updated`, returns `{"ok": True, "msg": _("Unlock signal sent.")}`.

- [ ] **Step 4: Run full API test suite and `ruff` check (if available)**
  Run: `bench --site old.kta-endustri.com.tr run-tests --app qr_scanner --module qr_scanner.tests.test_api`
  Expected: All tests in `test_api.py` PASS.

- [ ] **Step 5: Commit**
```bash
git add qr_scanner/api.py qr_scanner/tests/test_api.py
git commit -m "feat: add lock status, history, and audit-logged remote_unlock endpoints"
```

---

### Task 5: Operator Read-Only Lock Screen (`types.ts`, `stores/qrScanner.ts`, `LockDialog.vue`, `App.vue`)

**Files:**
- Delete: `qr_scanner/public/qr_scanner/api.ts`
- Modify: `qr_scanner/public/qr_scanner/types.ts`
- Modify: `qr_scanner/public/qr_scanner/stores/qrScanner.ts`
- Modify: `qr_scanner/public/qr_scanner/components/LockDialog.vue`
- Modify: `qr_scanner/public/qr_scanner/App.vue`

**Interfaces:**
- Consumes: `qr_scanner.api.get_client_settings` (`server_locked`, `lock_info`), `qr_scanner.api.create_scan` (`locked`, `lock_info`), `qr_scanner.api.get_lock_status` (`locked`, `lock_info`), realtime `qr_unlock_remote`.
- Produces: `LockInfo` type, store `checkLockStatus(manual?: boolean)`, read-only `LockDialog.vue` emitting `check-status`.

- [ ] **Step 1: Delete unused `api.ts` and update `types.ts`**
  Remove `qr_scanner/public/qr_scanner/api.ts` (`git rm`). Update `types.ts` with `DuplicateType = 'Consecutive' | 'Historical' | 'Legacy'`, `LockInfo`, `ClientSettings`, `CreateScanResponse`, and `LockStatusResponse`.

- [ ] **Step 2: Refactor `stores/qrScanner.ts` to read-only lock waiting state**
  - Remove `unlock()`, `lockBusy`, `lockError`, `unlockWatchdog`, `showLockError()`.
  - Add `lockInfo: LockInfo | null`, `lockCheckBusy: boolean`, `lockCheckNote: string | null`, `consecutive_window_sec: 60` in `CFG`, and 5s `lockPollTimer` active only while `state.isLocked`.
  - Add `checkLockStatus(manual = false)`: calls `qr_scanner.api.get_lock_status` (guarded by `lockCheckBusy` for manual clicks); if `!m.locked`, calls `releaseLock()`, plays beep/vibrate, and focuses input; if still locked and `manual`, sets `lockCheckNote` to `"Kilit hâlâ aktif — yönetici onayı bekleniyor."` (or error note on request failure).
  - Update `engageLock(info?: LockInfo | null, reason?: string)` to store `lockInfo`, start 5s polling, and handle `m.reason === 'duplicate'` using `m.locked ?? !!CFG.lock_on_duplicate`.
  - Register a named realtime handler `onRemoteUnlock` and remove it in `dispose()` via `frappe.realtime?.off?.('qr_unlock_remote', onRemoteUnlock)`.

- [ ] **Step 3: Update `LockDialog.vue` and `App.vue`**
  - Replace the password `<form>` in `LockDialog.vue` with the detailed read-only waiting screen per spec section 5.6: duplicate type badge (`Arka Arkaya Okutma` / `Geçmiş Kayıt Tekrarı` / `Eski Kilit`), `duplicate_qr_code`, formatted `locked_at`, *"Kilidin kaldırılması için yetkilinize bildirin."* notice, read-only `"Durumu Kontrol Et"` button (`:disabled="checking"`, emitting `check-status`), and `checkNote` line.
  - Pass `:lockInfo`, `:checking`, `:checkNote` and `@check-status="onCheckLockStatus"` in `App.vue`.

- [ ] **Step 4: Build bundle and verify zero password references**
  Run from `/home/frappe/frappe-bench`:
  `bench build --app qr_scanner`
  `grep -rn "verify_unlock_password\|unlock_pwd\|unlock_password" /home/frappe/frappe-bench/apps/qr_scanner/qr_scanner/ --exclude-dir=dist`
  Expected: `bench build` exits 0; `grep` returns no matches.

- [ ] **Step 5: Commit**
```bash
git rm qr_scanner/public/qr_scanner/api.ts
git add qr_scanner/public/qr_scanner/types.ts qr_scanner/public/qr_scanner/stores/qrScanner.ts qr_scanner/public/qr_scanner/components/LockDialog.vue qr_scanner/public/qr_scanner/App.vue
git commit -m "feat: convert operator LockDialog to read-only waiting screen with polling fallback"
```

---

### Task 6: Manager 2-Tab Dashboard (`qr_scanner_locked_users/App.vue`) & Workspace Shortcut

**Files:**
- Modify: `qr_scanner/public/qr_scanner_locked_users/App.vue`
- Modify: `qr_scanner/qr_scanner/workspace/qr_scanner/qr_scanner.json`

**Interfaces:**
- Consumes: `qr_scanner.api.get_locked_users`, `qr_scanner.api.get_lock_history`, `qr_scanner.api.remote_unlock`, realtime `qr_lock_updated`.
- Produces: 2-tab manager UI (`Aktif Kilitliler` + `Kilit Geçmişi`), `Historical` confirmation dialog, and Workspace shortcut to `QR Scan Lock Log`.

- [ ] **Step 1: Upgrade `qr_scanner_locked_users/App.vue`**
  - Add tab switcher (`Aktif Kilitliler (N)` and `Kilit Geçmişi`) plus top-right `<a href="/app/qr-scan-lock-log">Tüm Kayıtlar ↗</a>` link.
  - Active tab: cards showing `locked_user_full_name` (`locked_user`), duplicate type badge (amber `Arka Arkaya Okutma`, red `Geçmiş Kayıt Tekrarı`, gray `Eski Kilit`), `duplicate_qr_code`, `locked_at`, `original_scan_time` + `original_scanned_by_full_name`, and `"Kilidi Kaldır"` button.
  - Unlock interaction: `Consecutive` / `Legacy` triggers `remote_unlock` in 1 click; `Historical` opens an in-page confirmation modal showing QR code, `original_scan_time`, and `original_scanned_by_full_name` before calling `remote_unlock` (`target_user`, `lock_name`).
  - History tab: fetches `qr_scanner.api.get_lock_history` (`limit: 50`) showing status badge (`Locked`/`Unlocked`), user, duplicate type, QR, `locked_at`, `unlocked_by_full_name`, and `unlocked_at`.
  - Keep 5s polling + subscribe to `frappe.realtime.on('qr_lock_updated', onLockUpdated)` and clean up both in `onUnmounted`.

- [ ] **Step 2: Add `QR Scan Lock Log` shortcut to `qr_scanner.json` Workspace**
  Add a `Link` entry (`"label": "Kilit Geçmişi (Lock Log)"`, `"link_to": "QR Scan Lock Log"`, `"link_type": "DocType"`) under `"Kısa Yollar"` (`link_count: 4`).

- [ ] **Step 3: Build assets, migrate workspace, and run full test suite**
  Run from `/home/frappe/frappe-bench`:
  `bench build --app qr_scanner`
  `bench --site old.kta-endustri.com.tr migrate`
  `bench --site old.kta-endustri.com.tr run-tests --app qr_scanner`
  Expected: `bench build` exits 0, `migrate` exits 0, all `qr_scanner` tests PASS.

- [ ] **Step 4: Commit**
```bash
git add qr_scanner/public/qr_scanner_locked_users/App.vue qr_scanner/qr_scanner/workspace/qr_scanner/qr_scanner.json
git commit -m "feat: add duplicate context, confirmation, and audit history tab to manager dashboard"
```
