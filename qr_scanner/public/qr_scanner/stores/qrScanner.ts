/* global frappe */
declare const frappe: any;

import { defineStore } from 'pinia';
import { reactive } from 'vue';
import { beep as hwBeep, vibrate as hwVibrate } from '../haptics';
import { collectClientMeta, ensureBackgroundModel } from '../composables/useDeviceMeta';
import type { ClientSettings, CreateScanResponse, LockInfo, LockStatusResponse } from '../types';

type Mode = 'none' | 'loading' | 'success' | 'warning';

export const useQrScannerStore = defineStore('qrScanner', () => {
  // --- CFG (server override) ---
  const CFG = reactive<Record<string, any>>({
    success_toast_ms: 1500,
    beep_enabled: 1,
    vibrate_enabled: 1,
    debounce_ms: 800,
    autofocus_back: 1,
    silence_ms: 120,
    lock_on_duplicate: 1,
    consecutive_window_sec: 60,
    loading_enabled: 1,
    ui_cooldown_ms: 1000,
  });

  // --- UI State ---
  const state = reactive({
    inFlight: false,
    isLocked: false,
    mode: 'none' as Mode,
    successName: null as string | null,
    warnMsg: 'Code must be exactly 33 characters. Please rescan.',
    lockInfo: null as LockInfo | null,
    lockCheckBusy: false,
    lockCheckNote: null as string | null,
  });

  // --- Internal ---
  let lastCode = '';
  let lastTime = 0;
  let cooldownEndsAt = 0;
  let toSuccessTimer: ReturnType<typeof setTimeout> | null = null;
  let successHideTimer: ReturnType<typeof setTimeout> | null = null;
  let lockPollTimer: ReturnType<typeof setInterval> | null = null;
  let lockCheckInFlight = false;
  let cachedModel: string | null = null;

  // --- Helpers ---
  function hBeep(freq = 880, ms = 110) { if (CFG.beep_enabled) try { hwBeep(freq, ms); } catch { } }
  function hVibrate(ms = 60) { if (CFG.vibrate_enabled) try { hwVibrate(ms); } catch { } }
  function now() { return Date.now(); }

  function clearTimers() {
    if (toSuccessTimer) { clearTimeout(toSuccessTimer); toSuccessTimer = null; }
    if (successHideTimer) { clearTimeout(successHideTimer); successHideTimer = null; }
  }
  function stopLockPolling() {
    if (lockPollTimer) { clearInterval(lockPollTimer); lockPollTimer = null; }
  }
  function startLockPolling() {
    if (lockPollTimer) return;
    lockPollTimer = setInterval(() => {
      if (state.isLocked) {
        checkLockStatus(false);
      } else {
        stopLockPolling();
      }
    }, 5000);
  }
  function abortToIdle() {
    clearTimers();
    state.mode = 'none';
    state.inFlight = false;
  }
  function startCooldown(ms?: number) {
    if (!CFG.loading_enabled) return;
    const dur = Number(ms != null ? ms : (CFG.ui_cooldown_ms || 1000));
    if (dur <= 0) return;
    state.inFlight = true;
    state.mode = 'loading';
    cooldownEndsAt = now() + dur;
  }
  function scheduleWarningAfterCooldown(msg?: string, onDone?: () => void) {
    const remaining = Math.max(0, cooldownEndsAt - now());
    if (toSuccessTimer) clearTimeout(toSuccessTimer);
    toSuccessTimer = setTimeout(() => {
      state.warnMsg = msg || 'Code must be exactly 33 characters. Please rescan.';
      state.mode = 'warning';
      const dur = Number(CFG.success_toast_ms || 1500);
      if (successHideTimer) clearTimeout(successHideTimer);
      successHideTimer = setTimeout(() => {
        state.mode = 'none';
        state.inFlight = false;
        onDone?.();
      }, dur);
    }, remaining);
  }
  function scheduleSuccess(name?: string | null, onDone?: () => void) {
    const remaining = Math.max(0, cooldownEndsAt - now());
    if (toSuccessTimer) clearTimeout(toSuccessTimer);
    toSuccessTimer = setTimeout(() => {
      state.successName = name || null;
      state.mode = 'success';
      const successMs = Number(CFG.success_toast_ms || 1500);
      if (successHideTimer) clearTimeout(successHideTimer);
      successHideTimer = setTimeout(() => {
        state.mode = 'none';
        state.inFlight = false;
        onDone?.();
      }, successMs);
    }, remaining);
  }

  // --- Lock ---
  function engageLock(info?: LockInfo | null, _reason?: 'duplicate' | string) {
    abortToIdle();
    state.isLocked = true;
    state.lockInfo = info ?? null;
    state.lockCheckNote = null;
    startLockPolling();
  }

  function releaseLock() {
    stopLockPolling();
    state.isLocked = false;
    state.lockInfo = null;
    state.lockCheckBusy = false;
    state.lockCheckNote = null;
    lastCode = ''; lastTime = 0; state.inFlight = false; state.mode = 'none';
  }

  function onRemoteUnlock(data: any) {
    if (data && data.status === 'unlocked' && state.isLocked) {
      releaseLock();
      hBeep(880, 110); hVibrate(40);
      frappe.show_alert({ message: 'Kilit yönetici tarafından kaldırıldı.', indicator: 'green' });
    }
  }

  async function checkLockStatus(manual = false, afterReleaseFocus?: () => void) {
    if (!state.isLocked) {
      stopLockPolling();
      return;
    }
    if (manual && state.lockCheckBusy) return;
    if (!manual && (state.lockCheckBusy || lockCheckInFlight)) return;

    lockCheckInFlight = true;
    if (manual) state.lockCheckBusy = true;

    try {
      const r = await frappe.call({ method: 'qr_scanner.api.get_lock_status' });
      const m = (r?.message || {}) as Partial<LockStatusResponse>;
      if (m.locked === false) {
        releaseLock();
        hBeep(880, 110); hVibrate(40);
        afterReleaseFocus?.();
      } else if (m.locked === true) {
        if (m.lock_info) state.lockInfo = m.lock_info;
        if (manual) {
          state.lockCheckNote = 'Kilit hâlâ aktif — yönetici onayı bekleniyor.';
        }
      } else if (manual) {
        state.lockCheckNote = 'Sunucudan geçersiz yanıt alındı. Lütfen tekrar deneyin.';
      }
    } catch {
      if (manual) {
        state.lockCheckNote = 'Sunucuya ulaşılamadı. Lütfen tekrar deneyin.';
      }
    } finally {
      lockCheckInFlight = false;
      if (manual) state.lockCheckBusy = false;
    }
  }

  // --- Public Actions ---
  async function init() {
    // settings
    try {
      const r = await frappe.call({ method: 'qr_scanner.api.get_client_settings' });
      const msg = r?.message as ClientSettings | undefined;
      if (msg) {
        Object.assign(CFG, msg);
        if (msg.server_locked) {
          engageLock(msg.lock_info ?? null, 'duplicate');
        }
      }
    } catch { }

    // device model cache
    try {
      const saved = localStorage.getItem('qr_device_model_he');
      if (saved) cachedModel = saved;
    } catch { }
    ensureBackgroundModel().then(m => { if (m) cachedModel = m; }).catch(() => { });

    // WebSocket / Realtime dinleyicisi (Yönetici uzaktan kilidi açtığında tetiklenir)
    if (frappe.realtime) {
      frappe.realtime.off?.('qr_unlock_remote', onRemoteUnlock);
      frappe.realtime.on?.('qr_unlock_remote', onRemoteUnlock);
    }
  }

  function canSubmit() { return !state.isLocked && !state.inFlight; }

  async function submitCode(raw: string, afterIdleFocus?: () => void) {
    if (!canSubmit()) return;

    const trimmed = (raw ?? '').trim();
    const t = now();
    if (trimmed === lastCode && (t - lastTime) < (CFG.debounce_ms || 800)) return;
    lastCode = trimmed; lastTime = t;

    if (trimmed.length !== 33) {
      startCooldown(CFG.ui_cooldown_ms);
      hBeep(300, 140); hVibrate(90);
      scheduleWarningAfterCooldown('Code must be exactly 33 characters. Please rescan.', afterIdleFocus);
      return;
    }

    startCooldown(CFG.ui_cooldown_ms);

    const req = frappe.call({
      method: 'qr_scanner.api.create_scan',
      args: {
        qr_code: trimmed,
        scanned_via: 'USB Scanner',
        client_meta: collectClientMeta(cachedModel),
      }
    });

    req.then((r: any) => {
      const m = (r?.message || {}) as CreateScanResponse;
      if (m.created) {
        hBeep(900, 110); hVibrate(40);
        scheduleSuccess(m.name, afterIdleFocus);
      } else if (m.reason === 'invalid_length') {
        startCooldown(CFG.ui_cooldown_ms);
        hBeep(300, 140); hVibrate(90);
        scheduleWarningAfterCooldown('Code must be exactly 33 characters. Please rescan.', afterIdleFocus);
      } else if (m.reason === 'duplicate') {
        const shouldLock = m.locked ?? !!CFG.lock_on_duplicate;
        if (shouldLock) {
          engageLock(m.lock_info ?? null, 'duplicate');
        } else {
          frappe.show_alert({ message: 'Duplicate: already scanned.', indicator: 'red' });
          abortToIdle();
          afterIdleFocus?.();
        }
        hBeep(220, 160); hVibrate(90);
      } else if (m.reason === 'already_locked') {
        engageLock(m.lock_info ?? null, 'duplicate');
        hBeep(220, 160); hVibrate(90);
      } else {
        const serverMsg =
          m.msg ||
          (r && r._server_messages && (() => { try { return JSON.parse(r._server_messages).join(' '); } catch { return null; } })()) ||
          'Operation failed.';
        frappe.show_alert({ message: serverMsg, indicator: 'red' });
        abortToIdle(); afterIdleFocus?.();
        hBeep(220, 160); hVibrate(90);
      }
    }).catch(() => {
      frappe.show_alert({ message: 'Server unreachable.', indicator: 'red' });
      abortToIdle(); afterIdleFocus?.();
      hBeep(220, 160); hVibrate(90);
    });
  }

  function dispose() {
    clearTimers();
    stopLockPolling();
    if (typeof frappe !== 'undefined') {
      frappe.realtime?.off?.('qr_unlock_remote', onRemoteUnlock);
    }
  }

  return {
    CFG, state,
    init, dispose,
    submitCode,
    engageLock, releaseLock, checkLockStatus,
  };
});
