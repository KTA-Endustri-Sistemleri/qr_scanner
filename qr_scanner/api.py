# qr_scanner/api.py
import json
from typing import Any

import frappe
from frappe import _
from frappe.realtime import get_doctype_room
from frappe.utils import get_datetime, now_datetime

SCANNER_ROLES = {"QR Scanner User", "QR Scanner Manager", "System Manager"}
MANAGER_ROLES = {"QR Scanner Manager", "System Manager"}

_DEFAULT_CLIENT_SETTINGS = {
	"success_toast_ms": 1500,
	"beep_enabled": 1,
	"vibrate_enabled": 1,
	"debounce_ms": 800,
	"autofocus_back": 1,
	"silence_ms": 120,
	"lock_on_duplicate": 1,
	"consecutive_window_sec": 60,
	# UI Loading / Cooldown
	"loading_enabled": 1,
	"ui_cooldown_ms": 1000,
}


def _has_any_role(roles: set[str] | list[str] | tuple[str, ...], user: str | None = None) -> bool:
	"""Return True if user (default current session user) holds any role in `roles`."""
	user_roles = set(frappe.get_roles(user or frappe.session.user))
	return bool(user_roles & set(roles))


def _get_settings() -> dict:
	"""Load QR Scan Settings via cache with safe defaults fallback."""
	settings = dict(_DEFAULT_CLIENT_SETTINGS)
	try:
		from qr_scanner.qr_scanner.doctype.qr_scan_settings.qr_scan_settings import (
			get_cached_settings,
		)

		data = get_cached_settings() or {}
		if isinstance(data, dict):
			for key in settings:
				if key in data and data.get(key) is not None:
					settings[key] = data.get(key)
	except Exception:
		pass
	return settings


def _serialize_lock_info(row) -> dict | None:
	"""Serialize a QR Scan Lock Log row or Document into the client lock_info payload."""
	if not row:
		return None
	orig_user = row.get("original_scanned_by")
	full_name = row.get("original_scanned_by_full_name")
	if full_name is None and orig_user:
		full_name = frappe.db.get_value("User", orig_user, "full_name") or orig_user
	locked_at = row.get("locked_at")
	orig_time = row.get("original_scan_time")
	return {
		"name": row.get("name"),
		"locked_user": row.get("locked_user"),
		"locked_at": str(locked_at) if locked_at else None,
		"duplicate_type": row.get("duplicate_type"),
		"duplicate_qr_code": row.get("duplicate_qr_code"),
		"original_scan_time": str(orig_time) if orig_time else None,
		"original_scanned_by": orig_user,
		"original_scanned_by_full_name": full_name,
	}


def _get_active_lock(user: str) -> dict | None:
	"""Return the latest active (status='Locked') QR Scan Lock Log entry for `user`, or None."""
	if not user:
		return None
	rows = frappe.get_all(
		"QR Scan Lock Log",
		filters={"locked_user": user, "status": "Locked"},
		fields=[
			"name",
			"locked_user",
			"locked_at",
			"duplicate_type",
			"duplicate_qr_code",
			"original_scan_time",
			"original_scanned_by",
		],
		order_by="locked_at desc, creation desc",
		limit=1,
	)
	if not rows:
		return None
	return _serialize_lock_info(rows[0])


def _classify_duplicate(qr_code: str, current_user: str, window_sec: int) -> dict:
	"""Classify a duplicate QR scan as 'Consecutive' or 'Historical' per spec 5.3."""
	orig = frappe.db.get_value(
		"QR Scan Record",
		{"qr_code": qr_code},
		["name", "scanned_by", "scan_time", "creation"],
		as_dict=True,
	)
	if not orig:
		return {
			"duplicate_type": "Historical",
			"duplicate_qr_code": None,
			"original_scan_time": None,
			"original_scanned_by": None,
		}

	original_scanned_by = orig.get("scanned_by")
	raw_orig_time = orig.get("scan_time") or orig.get("creation")
	original_scan_time = get_datetime(raw_orig_time) if raw_orig_time else None

	latest_rows = frappe.get_all(
		"QR Scan Record",
		filters={"scanned_by": current_user},
		fields=["name", "creation", "scan_time"],
		order_by="creation desc",
		limit=1,
	)
	latest_name = latest_rows[0]["name"] if latest_rows else None

	is_consecutive = False
	if original_scanned_by == current_user and latest_name == orig.get("name"):
		if window_sec <= 0:
			is_consecutive = True
		elif original_scan_time is not None:
			elapsed = (now_datetime() - original_scan_time).total_seconds()
			if 0 <= elapsed <= window_sec:
				is_consecutive = True

	return {
		"duplicate_type": "Consecutive" if is_consecutive else "Historical",
		"duplicate_qr_code": orig.get("name"),
		"original_scan_time": original_scan_time,
		"original_scanned_by": original_scanned_by,
	}


def _create_lock_log(qr_code: str, user: str, client_meta: dict, ip_addr: str | None) -> dict:
	"""Classify duplicate scan, insert a Locked QR Scan Lock Log, commit, and publish realtime update."""
	settings = _get_settings()
	raw_window = settings.get("consecutive_window_sec")
	window_sec = int(raw_window) if raw_window is not None else 60

	classification = _classify_duplicate(qr_code, user, window_sec)
	lock_doc = frappe.get_doc(
		{
			"doctype": "QR Scan Lock Log",
			"locked_user": user,
			"status": "Locked",
			"locked_at": now_datetime(),
			"duplicate_type": classification["duplicate_type"],
			"duplicate_qr_code": classification["duplicate_qr_code"],
			"original_scan_time": classification["original_scan_time"],
			"original_scanned_by": classification["original_scanned_by"],
			"device_label": (client_meta or {}).get("device_label"),
			"ip_address": ip_addr,
		}
	)
	lock_doc.insert(ignore_permissions=True)
	frappe.db.commit()

	lock_info = _serialize_lock_info(lock_doc)
	_publish_realtime_safe(
		"qr_lock_updated",
		{"user": user, "status": "locked"},
		room=get_doctype_room("QR Scan Lock Log"),
	)
	return lock_info


_ACTIVE_LOCK_LOG_FIELDS = (
	"name",
	"locked_user",
	"status",
	"locked_at",
	"duplicate_type",
	"duplicate_qr_code",
	"original_scan_time",
	"original_scanned_by",
	"device_label",
	"ip_address",
)

_LOCK_LOG_FIELDS = (
	*_ACTIVE_LOCK_LOG_FIELDS,
	"unlocked_by",
	"unlocked_at",
)


def _publish_realtime_safe(
	event: str,
	message: dict,
	user: str | None = None,
	room: str | None = None,
) -> None:
	"""Publish a realtime event safely so transport errors never break committed writes."""
	try:
		kwargs: dict[str, Any] = {"event": event, "message": message}
		if user is not None:
			kwargs["user"] = user
		if room is not None:
			kwargs["room"] = room
		frappe.publish_realtime(**kwargs)
	except Exception:
		frappe.log_error(frappe.get_traceback(), f"QR Scanner: realtime publish failed ({event})")


def _enrich_user_names(rows: list[dict], user_fields: list[str] | tuple[str, ...]) -> list[dict]:
	"""Batch-fetch User.full_name for user reference fields in a single query."""
	if not rows:
		return rows

	user_ids = {row.get(field) for row in rows for field in user_fields if row.get(field)}
	name_map: dict[str, str] = {}
	if user_ids:
		users = frappe.get_all(
			"User",
			filters={"name": ["in", list(user_ids)]},
			fields=["name", "full_name"],
		)
		name_map = {u["name"]: (u.get("full_name") or u["name"]) for u in users}

	for row in rows:
		for field in user_fields:
			uid = row.get(field)
			row[f"{field}_full_name"] = name_map.get(uid, uid) if uid else None

	return rows


def _handle_duplicate(
	qr_code: str,
	user: str,
	client_meta: dict,
	ip_addr: str | None,
	msg: str | None = None,
) -> dict:
	"""Enforce lock_on_duplicate setting and return standardized duplicate response."""
	settings = _get_settings()
	raw_lock = settings.get("lock_on_duplicate")
	lock_on_duplicate = int(raw_lock) if raw_lock is not None else 1

	if not lock_on_duplicate:
		res = {"ok": True, "created": False, "reason": "duplicate", "locked": False}
		if msg:
			res["msg"] = msg
		return res

	lock_info = _create_lock_log(qr_code, user, client_meta, ip_addr)
	res = {
		"ok": True,
		"created": False,
		"reason": "duplicate",
		"locked": True,
		"lock_info": lock_info,
	}
	if msg:
		res["msg"] = msg
	return res


@frappe.whitelist()
def get_client_settings():
	"""
	İstemciye güvenli ayarları döner (parola ASLA dönmez).
	QR Scan Settings'ten okumaya çalışır; import/okuma hatasında defaults verir.
	"""
	settings = _get_settings()
	try:
		active_lock = _get_active_lock(frappe.session.user)
	except Exception:
		active_lock = None
	settings["server_locked"] = bool(active_lock)
	settings["lock_info"] = active_lock
	return settings


@frappe.whitelist()
def get_lock_status() -> dict:
	"""Return the current session user's read-only active lock status."""
	if not _has_any_role(SCANNER_ROLES):
		frappe.throw(_("You do not have permission to check lock status."), frappe.PermissionError)

	lock_info = _get_active_lock(frappe.session.user)
	return {"locked": bool(lock_info), "lock_info": lock_info}


@frappe.whitelist()
def remote_unlock(target_user: str, lock_name: str | None = None) -> dict:
	"""
	Belirli bir hedefin (target_user) aktif kilit kayıtlarını uzaktan kaldırır.
	Sadece 'QR Scanner Manager' veya 'System Manager' rolüne sahip olanlar yapabilir.
	"""
	if not _has_any_role(MANAGER_ROLES):
		return {"ok": False, "msg": _("You do not have permission to unlock users.")}

	target_user = target_user.strip() if isinstance(target_user, str) else ""
	if not target_user:
		return {"ok": False, "msg": _("Target user is required.")}

	if not frappe.db.exists("User", target_user):
		return {"ok": False, "msg": _("Target user does not exist.")}

	if lock_name is not None:
		clean_lock_name = lock_name.strip() if isinstance(lock_name, str) else ""
		if clean_lock_name:
			lock_owner = frappe.db.get_value("QR Scan Lock Log", clean_lock_name, "locked_user")
			if lock_owner is None:
				return {"ok": False, "msg": _("Lock record not found.")}
			if lock_owner != target_user:
				return {"ok": False, "msg": _("Lock record does not belong to target user.")}

	open_locks = frappe.db.get_values(
		"QR Scan Lock Log",
		filters={"locked_user": target_user, "status": "Locked"},
		fieldname="name",
		order_by="name asc",
		pluck=True,
		for_update=True,
	)
	if not open_locks:
		return {"ok": False, "msg": _("No active lock found for this user.")}

	unlock_time = now_datetime()
	unlocked_by = frappe.session.user
	unlocked_count = 0
	for name in open_locks:
		lock_doc = frappe.get_doc("QR Scan Lock Log", name, for_update=True)
		if lock_doc.status != "Locked":
			continue
		lock_doc.status = "Unlocked"
		lock_doc.unlocked_by = unlocked_by
		lock_doc.unlocked_at = unlock_time
		lock_doc.save(ignore_permissions=True)
		unlocked_count += 1

	if not unlocked_count:
		return {"ok": False, "msg": _("No active lock found for this user.")}

	frappe.db.commit()

	_publish_realtime_safe(
		"qr_unlock_remote",
		{"user": target_user, "status": "unlocked"},
		user=target_user,
	)
	_publish_realtime_safe(
		"qr_lock_updated",
		{"user": target_user, "status": "unlocked"},
		room=get_doctype_room("QR Scan Lock Log"),
	)

	return {"ok": True, "msg": _("Unlock signal sent.")}


@frappe.whitelist()
def get_locked_users() -> list[dict]:
	"""
	Aktif kilidi (status='Locked') olan kullanıcı kayıtlarını kullanıcı adlarıyla zenginleştirip döndürür.
	"""
	if not _has_any_role(MANAGER_ROLES):
		return []

	rows = frappe.get_all(
		"QR Scan Lock Log",
		filters={"status": "Locked"},
		fields=_ACTIVE_LOCK_LOG_FIELDS,
		order_by="locked_at desc, creation desc",
	)
	return _enrich_user_names(rows, ["locked_user", "original_scanned_by"])


@frappe.whitelist()
def get_lock_history(limit: Any = 50) -> list[dict]:
	"""Return recent QR Scan Lock Log entries enriched with user full names."""
	if not _has_any_role(MANAGER_ROLES):
		return []

	try:
		if isinstance(limit, bool):
			safe_limit = 50
		else:
			safe_limit = max(1, min(int(limit), 200))
	except (TypeError, ValueError):
		safe_limit = 50

	rows = frappe.get_all(
		"QR Scan Lock Log",
		fields=_LOCK_LOG_FIELDS,
		order_by="locked_at desc, creation desc",
		limit_page_length=safe_limit,
	)
	return _enrich_user_names(rows, ["locked_user", "unlocked_by", "original_scanned_by"])


def _extract_client_ip():
	"""
	Proxy/CDN arkasında en isabetli IP yakalama.
	Öncelik:
	  1) frappe.local.request_ip
	  2) X-Forwarded-For (ilk değer)
	  3) CF-Connecting-IP / X-Real-IP
	  4) request.remote_addr (fallback)
	"""
	try:
		# 1) Doğrudan
		ip = getattr(frappe.local, "request_ip", None)
		if ip:
			return ip

		# 2-4) Header / fallback
		req = getattr(frappe.local, "request", None)
		headers = (req.headers if req and hasattr(req, "headers") else None) or {}

		xff = headers.get("X-Forwarded-For")
		if xff:
			# "client, proxy1, proxy2" -> ilk
			return xff.split(",")[0].strip()

		ip = headers.get("CF-Connecting-IP") or headers.get("X-Real-IP")
		if ip:
			return ip

		return getattr(req, "remote_addr", None)
	except Exception:
		return None


@frappe.whitelist()
def create_scan(
	qr_code: str,
	scanned_via: str = "USB Scanner",
	device_id: str | None = None,
	client_meta: str | dict | None = None,
):
	"""
	QR Scan Record oluşturur ve istemci/cihaz metadatalarını doldurur.

	Args:
	  qr_code (str)          : Zorunlu
	  scanned_via (str)      : 'USB Scanner' | 'Mobile Camera' | 'Manual' | 'API'
	  device_id (str|None)   : Geriye dönük param (varsa yazılır)
	  client_meta (dict|json): {
	      "input_method": "USB Scanner" | "Manual" | "API" | "Mobile App",
	      "device_uuid": "...",
	      "device_label": "...",
	      "device_vendor": "...",
	      "device_model": "...",
	      "client_platform": "...",
	      "client_lang": "...",
	      "client_hw_threads": 8,
	      "client_screen": "1920x1080",
	      "client_user_agent": "Mozilla/5.0 ..."
	  }
	"""
	if not _has_any_role(SCANNER_ROLES):
		frappe.throw(_("You do not have permission to scan QR codes."), frappe.PermissionError)

	qr_code = (qr_code or "").strip()
	if not qr_code:
		frappe.throw(_("Empty QR code"))

	# HOTFIX#2: 33 karakter zorunluluğu (server-side guard)
	if len(qr_code) != 33:
		return {
			"ok": False,
			"created": False,
			"reason": "invalid_length",
			"msg": _("QR code must be exactly 33 characters."),
		}

	# client_meta JSON string geldiyse parse et
	if isinstance(client_meta, str):
		try:
			client_meta = json.loads(client_meta)
		except Exception:
			client_meta = None
	if not isinstance(client_meta, dict):
		client_meta = {}

	# Lock kısa devre: Sunucu zaten kilitliyse taramayı toptan reddet.
	active_lock = _get_active_lock(frappe.session.user)
	if active_lock:
		return {
			"ok": False,
			"created": False,
			"reason": "already_locked",
			"msg": _("A duplicate was previously scanned. Please unlock first."),
			"lock_info": active_lock,
		}

	# Sunucuda IP yakala
	ip_addr = _extract_client_ip()

	# Duplicate kısa devre
	if frappe.db.exists("QR Scan Record", {"qr_code": qr_code}):
		return _handle_duplicate(qr_code, frappe.session.user, client_meta, ip_addr)

	# tip güvenliği (int)
	def _ival(v):
		try:
			return int(v) if v is not None else None
		except Exception:
			return None

	try:
		doc = frappe.get_doc(
			{
				"doctype": "QR Scan Record",
				# core
				"qr_code": qr_code,
				"scanned_via": scanned_via,
				"device_id": device_id,
				"scanned_by": frappe.session.user,
				"status": "Validated",
				"is_duplicate": 0,
				# Device & Client (qr_scan_record.json ile birebir)
				"input_method": client_meta.get("input_method"),
				"device_uuid": client_meta.get("device_uuid"),
				"device_label": client_meta.get("device_label"),
				"device_vendor": client_meta.get("device_vendor"),
				"device_model": client_meta.get("device_model"),
				"client_platform": client_meta.get("client_platform"),
				"client_lang": client_meta.get("client_lang"),
				"client_hw_threads": _ival(client_meta.get("client_hw_threads")),
				"client_screen": client_meta.get("client_screen"),
				"client_user_agent": client_meta.get("client_user_agent"),
				"ip_address": ip_addr,
				# "metadata": json.dumps(client_meta, ensure_ascii=False)
			}
		)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		return {"ok": True, "created": True, "name": doc.name}

	# Eşzamanlı race condition (UNIQUE / PRIMARY ihlali) yakalama noktası
	except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
		frappe.db.rollback()
		frappe.clear_messages()
		return _handle_duplicate(
			qr_code,
			frappe.session.user,
			client_meta,
			ip_addr,
			msg="Race Condition Engellendi, Aynı kayıttı.",
		)

	except Exception as e:
		frappe.log_error(frappe.get_traceback(), "QR Scanner: create_scan failed")
		# >>> buradaki msg istemcide gösterilecek
		return {"ok": False, "created": False, "reason": "error", "msg": str(e)}
