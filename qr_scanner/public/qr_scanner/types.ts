export type ClientMeta = {
  input_method?: 'manual' | 'usb_scanner' | 'USB Scanner';
  device_uuid?: string;
  device_label?: string;
  device_vendor?: string;
  device_model?: string;
  client_platform?: string;
  client_lang?: string;
  client_hw_threads?: number | null;
  client_screen?: string;
  client_user_agent?: string;
};

export type DuplicateType = 'Consecutive' | 'Historical' | 'Legacy';

export type LockInfo = {
  name: string;
  locked_user: string;
  locked_at: string | null;
  duplicate_type: DuplicateType;
  duplicate_qr_code: string | null;
  original_scan_time: string | null;
  original_scanned_by: string | null;
  original_scanned_by_full_name: string | null;
};

export type ClientSettings = {
  success_toast_ms?: number;
  beep_enabled?: number | boolean;
  vibrate_enabled?: number | boolean;
  debounce_ms?: number;
  autofocus_back?: number | boolean;
  silence_ms?: number;
  lock_on_duplicate?: number | boolean;
  consecutive_window_sec?: number;
  loading_enabled?: number | boolean;
  ui_cooldown_ms?: number;
  server_locked?: boolean;
  lock_info?: LockInfo | null;
};

export type CreateScanResponse = {
  ok: boolean;
  created?: boolean;
  name?: string;
  reason?: 'invalid_length' | 'duplicate' | 'already_locked' | 'error';
  msg?: string;
  locked?: boolean;
  lock_info?: LockInfo | null;
};

export type LockStatusResponse = {
  locked: boolean;
  lock_info: LockInfo | null;
};
