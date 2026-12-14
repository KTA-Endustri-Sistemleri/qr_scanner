import json
import uuid
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.model.document import Document
from frappe.realtime import get_doctype_room
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

import qr_scanner.api as api_module
from qr_scanner.api import (
	create_scan,
	get_client_settings,
	get_lock_history,
	get_lock_status,
	get_locked_users,
	remote_unlock,
)


class TestQRScannerScanAndLock(FrappeTestCase):
	def _ensure_role(self, role_name: str):
		if not frappe.db.exists("Role", role_name):
			frappe.get_doc({"doctype": "Role", "role_name": role_name, "desk_access": 1}).insert(
				ignore_permissions=True
			)

	def _ensure_test_user(self, email: str, first_name: str, last_name: str, roles: list[str]):
		if frappe.db.exists("User", email):
			doc = frappe.get_doc("User", email)
		else:
			doc = frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": first_name,
					"last_name": last_name,
					"send_welcome_email": 0,
					"user_type": "System User",
				}
			)
			doc.insert(ignore_permissions=True)

		doc.set("roles", [{"role": r} for r in roles])
		doc.save(ignore_permissions=True)
		return email

	def _new_qr_code(self) -> str:
		code = f"T{uuid.uuid4().hex}".upper()
		self.assertEqual(len(code), 33)
		self.created_qr_codes.append(code)
		return code

	def _set_settings(self, **kwargs):
		doc = frappe.get_single("QR Scan Settings")
		for key, value in kwargs.items():
			doc.set(key, value)
		doc.save(ignore_permissions=True)
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		self._ensure_role("QR Scanner User")
		self._ensure_role("QR Scanner Manager")

		self.created_qr_codes: list[str] = []
		self.scanner_user = "test_qr_scanner_u1@example.com"
		self.scanner_user_2 = "test_qr_scanner_u2@example.com"
		self.manager_user = "test_qr_scanner_mgr@example.com"
		self.unprivileged_user = "test_qr_scanner_unpriv@example.com"
		self.test_users = [
			self.scanner_user,
			self.scanner_user_2,
			self.manager_user,
			self.unprivileged_user,
		]

		self._ensure_test_user(self.scanner_user, "Scanner", "One", ["QR Scanner User"])
		self._ensure_test_user(self.scanner_user_2, "Scanner", "Two", ["QR Scanner User"])
		self._ensure_test_user(self.manager_user, "Manager", "User", ["QR Scanner Manager"])
		self._ensure_test_user(self.unprivileged_user, "Unpriv", "User", [])

		if not frappe.db.exists("QR Scan Settings", "QR Scan Settings"):
			frappe.get_doc(
				{
					"doctype": "QR Scan Settings",
					"lock_on_duplicate": 1,
					"consecutive_window_sec": 60,
				}
			).insert(ignore_permissions=True)

		settings = frappe.get_single("QR Scan Settings")
		self._orig_lock_on_duplicate = settings.lock_on_duplicate
		self._orig_consecutive_window_sec = settings.consecutive_window_sec
		settings.lock_on_duplicate = 1
		settings.consecutive_window_sec = 60
		settings.save(ignore_permissions=True)

		for user in self.test_users:
			frappe.db.delete("QR Scan Lock Log", {"locked_user": user})
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")
		for user in self.test_users:
			frappe.db.delete("QR Scan Lock Log", {"locked_user": user})
		if self.created_qr_codes:
			frappe.db.delete("QR Scan Lock Log", {"duplicate_qr_code": ["in", self.created_qr_codes]})
			frappe.db.delete("QR Scan Record", {"qr_code": ["in", self.created_qr_codes]})

		if frappe.db.exists("QR Scan Settings", "QR Scan Settings"):
			settings = frappe.get_single("QR Scan Settings")
			settings.lock_on_duplicate = self._orig_lock_on_duplicate
			settings.consecutive_window_sec = self._orig_consecutive_window_sec
			settings.save(ignore_permissions=True)

		for user in self.test_users:
			if frappe.db.exists("User", user):
				frappe.delete_doc("User", user, force=True, ignore_permissions=True)
		frappe.db.commit()

	def test_verify_unlock_password_removed(self):
		self.assertFalse(hasattr(api_module, "verify_unlock_password"))
		self.assertFalse(hasattr(api_module, "_get_settings_password"))

	def test_create_scan_requires_scanner_role(self):
		frappe.set_user(self.unprivileged_user)
		with self.assertRaises(frappe.PermissionError):
			create_scan(self._new_qr_code())

		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			create_scan(self._new_qr_code())

		frappe.set_user(self.manager_user)
		code_mgr = self._new_qr_code()
		res_mgr = create_scan(code_mgr)
		self.assertTrue(res_mgr.get("ok"))
		self.assertTrue(res_mgr.get("created"))

	def test_valid_scan_and_invalid_length(self):
		frappe.set_user(self.scanner_user)

		res_short = create_scan("123")
		self.assertFalse(res_short.get("ok"))
		self.assertFalse(res_short.get("created"))
		self.assertEqual(res_short.get("reason"), "invalid_length")

		res_long = create_scan("X" * 34)
		self.assertFalse(res_long.get("ok"))
		self.assertEqual(res_long.get("reason"), "invalid_length")

		with self.assertRaises(frappe.ValidationError):
			create_scan("   ")

		code = self._new_qr_code()
		res_valid = create_scan(code)
		self.assertTrue(res_valid.get("ok"))
		self.assertTrue(res_valid.get("created"))
		self.assertEqual(res_valid.get("name"), code)
		self.assertEqual(frappe.db.get_value("QR Scan Record", code, "scanned_by"), self.scanner_user)

	def test_consecutive_duplicate_same_user_within_window(self):
		frappe.set_user(self.scanner_user)
		code = self._new_qr_code()

		res1 = create_scan(code)
		self.assertTrue(res1.get("created"))

		with patch("frappe.publish_realtime", wraps=frappe.publish_realtime) as mock_rt:
			res2 = create_scan(code, client_meta=json.dumps({"device_label": "Zebra-DS22"}))

		self.assertTrue(res2.get("ok"))
		self.assertFalse(res2.get("created"))
		self.assertEqual(res2.get("reason"), "duplicate")
		self.assertTrue(res2.get("locked"))

		lock_events = [c for c in mock_rt.call_args_list if c.kwargs.get("event") == "qr_lock_updated"]
		self.assertEqual(len(lock_events), 1)
		self.assertEqual(lock_events[0].kwargs.get("room"), get_doctype_room("QR Scan Lock Log"))
		self.assertIsNone(lock_events[0].kwargs.get("user"))
		self.assertEqual(
			lock_events[0].kwargs.get("message"), {"user": self.scanner_user, "status": "locked"}
		)
		self.assertNotIn("lock_info", lock_events[0].kwargs.get("message", {}))

		lock_info = res2.get("lock_info")
		self.assertIsInstance(lock_info, dict)
		self.assertEqual(lock_info.get("locked_user"), self.scanner_user)
		self.assertEqual(lock_info.get("duplicate_type"), "Consecutive")
		self.assertEqual(lock_info.get("duplicate_qr_code"), code)
		self.assertEqual(lock_info.get("original_scanned_by"), self.scanner_user)
		self.assertEqual(lock_info.get("original_scanned_by_full_name"), "Scanner One")
		self.assertTrue(bool(lock_info.get("original_scan_time")))
		self.assertTrue(bool(lock_info.get("locked_at")))
		self.assertTrue(bool(lock_info.get("name")))

		db_log = frappe.db.get_value(
			"QR Scan Lock Log",
			lock_info["name"],
			[
				"locked_user",
				"status",
				"duplicate_type",
				"duplicate_qr_code",
				"original_scanned_by",
				"original_scan_time",
				"device_label",
			],
			as_dict=True,
		)
		self.assertIsNotNone(db_log)
		self.assertEqual(db_log.status, "Locked")
		self.assertEqual(db_log.duplicate_type, "Consecutive")
		self.assertEqual(db_log.duplicate_qr_code, code)
		self.assertEqual(db_log.original_scanned_by, self.scanner_user)
		self.assertEqual(db_log.device_label, "Zebra-DS22")
		self.assertTrue(bool(db_log.original_scan_time))

	def test_historical_duplicate_intervening_scan_and_other_user(self):
		# A -> B -> A by same user within window => Historical
		frappe.set_user(self.scanner_user)
		code_a = self._new_qr_code()
		code_b = self._new_qr_code()

		self.assertTrue(create_scan(code_a).get("created"))
		self.assertTrue(create_scan(code_b).get("created"))
		res_hist_same = create_scan(code_a)

		self.assertEqual(res_hist_same.get("reason"), "duplicate")
		self.assertTrue(res_hist_same.get("locked"))
		self.assertEqual(res_hist_same.get("lock_info", {}).get("duplicate_type"), "Historical")
		self.assertEqual(res_hist_same.get("lock_info", {}).get("duplicate_qr_code"), code_a)
		self.assertEqual(res_hist_same.get("lock_info", {}).get("original_scanned_by"), self.scanner_user)

		# user1 scans C, user2 scans C within window => Historical
		code_c = self._new_qr_code()
		frappe.set_user(self.manager_user)
		self.assertTrue(create_scan(code_c).get("created"))

		frappe.set_user(self.scanner_user_2)
		res_hist_other = create_scan(code_c)
		self.assertEqual(res_hist_other.get("reason"), "duplicate")
		self.assertTrue(res_hist_other.get("locked"))
		lock_info = res_hist_other.get("lock_info") or {}
		self.assertEqual(lock_info.get("duplicate_type"), "Historical")
		self.assertEqual(lock_info.get("duplicate_qr_code"), code_c)
		self.assertEqual(lock_info.get("locked_user"), self.scanner_user_2)
		self.assertEqual(lock_info.get("original_scanned_by"), self.manager_user)
		self.assertEqual(lock_info.get("original_scanned_by_full_name"), "Manager User")

	def test_consecutive_window_expired_and_zero_window(self):
		self._set_settings(consecutive_window_sec=1)
		frappe.set_user(self.scanner_user)
		code = self._new_qr_code()
		self.assertTrue(create_scan(code).get("created"))

		frappe.db.set_value(
			"QR Scan Record",
			code,
			"scan_time",
			add_to_date(now_datetime(), seconds=-10),
			update_modified=False,
		)
		frappe.db.commit()

		res_expired = create_scan(code)
		self.assertEqual(res_expired.get("reason"), "duplicate")
		self.assertTrue(res_expired.get("locked"))
		self.assertEqual(res_expired.get("lock_info", {}).get("duplicate_type"), "Historical")

		# Clear lock and test window_sec=0 (unlimited)
		frappe.db.delete("QR Scan Lock Log", {"locked_user": self.scanner_user})
		frappe.db.commit()
		self._set_settings(consecutive_window_sec=0)

		res_unlimited = create_scan(code)
		self.assertEqual(res_unlimited.get("reason"), "duplicate")
		self.assertTrue(res_unlimited.get("locked"))
		self.assertEqual(res_unlimited.get("lock_info", {}).get("duplicate_type"), "Consecutive")

	def test_lock_on_duplicate_disabled_does_not_lock(self):
		self._set_settings(lock_on_duplicate=0)
		frappe.set_user(self.scanner_user)
		code_a = self._new_qr_code()
		code_b = self._new_qr_code()

		self.assertTrue(create_scan(code_a).get("created"))
		res_dup = create_scan(code_a)
		self.assertTrue(res_dup.get("ok"))
		self.assertFalse(res_dup.get("created"))
		self.assertEqual(res_dup.get("reason"), "duplicate")
		self.assertIs(res_dup.get("locked"), False)
		self.assertNotIn("lock_info", res_dup)

		logs = frappe.get_all("QR Scan Lock Log", filters={"locked_user": self.scanner_user})
		self.assertEqual(len(logs), 0)

		# User remains unlocked and can scan next barcode
		res_next = create_scan(code_b)
		self.assertTrue(res_next.get("ok"))
		self.assertTrue(res_next.get("created"))

	def test_already_locked_blocks_scan_and_get_client_settings(self):
		frappe.set_user(self.scanner_user)
		unlocked_settings = get_client_settings()
		self.assertFalse(unlocked_settings.get("server_locked"))
		self.assertIsNone(unlocked_settings.get("lock_info"))
		self.assertEqual(unlocked_settings.get("consecutive_window_sec"), 60)

		code_a = self._new_qr_code()
		code_b = self._new_qr_code()
		self.assertTrue(create_scan(code_a).get("created"))
		res_dup = create_scan(code_a)
		lock_info = res_dup.get("lock_info") or {}
		self.assertTrue(res_dup.get("locked"))

		res_blocked = create_scan(code_b)
		self.assertFalse(res_blocked.get("ok"))
		self.assertFalse(res_blocked.get("created"))
		self.assertEqual(res_blocked.get("reason"), "already_locked")
		self.assertEqual(res_blocked.get("lock_info", {}).get("name"), lock_info.get("name"))
		self.assertFalse(frappe.db.exists("QR Scan Record", code_b))

		locked_settings = get_client_settings()
		self.assertTrue(locked_settings.get("server_locked"))
		self.assertEqual(locked_settings.get("consecutive_window_sec"), 60)
		self.assertEqual(locked_settings.get("lock_info", {}).get("name"), lock_info.get("name"))
		self.assertEqual(locked_settings.get("lock_info", {}).get("duplicate_qr_code"), code_a)

	def test_unique_validation_error_race_condition(self):
		orig_exists = frappe.db.exists

		def make_fake_exists(target_code: str):
			def _fake_exists(doctype, dn=None, *args, **kwargs):
				if doctype == "QR Scan Record" and isinstance(dn, dict) and dn.get("qr_code") == target_code:
					return False
				return orig_exists(doctype, dn, *args, **kwargs)

			return _fake_exists

		# Real DB collision when pre-check frappe.db.exists returns False (DuplicateEntryError on PRIMARY)
		frappe.set_user(self.scanner_user)
		code_1 = self._new_qr_code()
		self.assertTrue(create_scan(code_1).get("created"))

		with patch.object(frappe.db, "exists", side_effect=make_fake_exists(code_1)):
			res_race_1 = create_scan(code_1)

		self.assertTrue(res_race_1.get("ok"))
		self.assertFalse(res_race_1.get("created"))
		self.assertEqual(res_race_1.get("reason"), "duplicate")
		self.assertTrue(res_race_1.get("locked"))
		lock_info_1 = res_race_1.get("lock_info") or {}
		self.assertEqual(lock_info_1.get("duplicate_qr_code"), code_1)
		self.assertEqual(lock_info_1.get("duplicate_type"), "Consecutive")
		self.assertTrue(
			frappe.db.exists("QR Scan Lock Log", {"name": lock_info_1.get("name"), "status": "Locked"})
		)

		# Explicit UniqueValidationError raised by Document.insert after exists returns False
		frappe.set_user(self.scanner_user_2)
		code_2 = self._new_qr_code()
		self.assertTrue(create_scan(code_2).get("created"))

		orig_insert = Document.insert

		def fake_insert(doc_self, *args, **kwargs):
			if doc_self.doctype == "QR Scan Record" and doc_self.qr_code == code_2:
				raise frappe.UniqueValidationError("QR Scan Record", code_2)
			return orig_insert(doc_self, *args, **kwargs)

		with (
			patch.object(frappe.db, "exists", side_effect=make_fake_exists(code_2)),
			patch.object(Document, "insert", autospec=True, side_effect=fake_insert),
		):
			res_race_2 = create_scan(code_2)

		self.assertTrue(res_race_2.get("ok"))
		self.assertFalse(res_race_2.get("created"))
		self.assertEqual(res_race_2.get("reason"), "duplicate")
		self.assertTrue(res_race_2.get("locked"))
		lock_info_2 = res_race_2.get("lock_info") or {}
		self.assertEqual(lock_info_2.get("duplicate_qr_code"), code_2)
		self.assertEqual(lock_info_2.get("duplicate_type"), "Consecutive")
		self.assertTrue(
			frappe.db.exists("QR Scan Lock Log", {"name": lock_info_2.get("name"), "status": "Locked"})
		)


class TestLegacyLockMigration(FrappeTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.test_user = "test_legacy_lock_mig@example.com"

		if not frappe.db.has_column("User", "custom_qr_locked"):
			create_custom_field(
				"User",
				{
					"fieldname": "custom_qr_locked",
					"label": "QR Locked",
					"fieldtype": "Check",
					"default": "0",
					"hidden": 1,
					"read_only": 1,
					"insert_after": "role_profile_name",
				},
			)

		if not frappe.db.exists("User", self.test_user):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": self.test_user,
					"first_name": "Test",
					"last_name": "Legacy Lock",
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)

		frappe.db.delete("QR Scan Lock Log", {"locked_user": self.test_user})
		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 0, update_modified=False)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("QR Scan Lock Log", {"locked_user": self.test_user})
		if frappe.db.exists("User", self.test_user):
			frappe.delete_doc("User", self.test_user, force=True, ignore_permissions=True)

	def test_migrates_locked_user_and_resets_flag(self):
		from qr_scanner.patches.migrate_user_locks_to_lock_log import execute

		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 1, update_modified=False)
		execute()

		logs = frappe.get_all(
			"QR Scan Lock Log",
			filters={"locked_user": self.test_user},
			fields=["name", "status", "duplicate_type", "duplicate_qr_code", "locked_at"],
		)
		self.assertEqual(len(logs), 1)
		self.assertEqual(logs[0]["status"], "Locked")
		self.assertEqual(logs[0]["duplicate_type"], "Legacy")
		self.assertIsNone(logs[0]["duplicate_qr_code"])
		self.assertTrue(bool(logs[0]["locked_at"]))
		self.assertEqual(frappe.db.get_value("User", self.test_user, "custom_qr_locked"), 0)

	def test_idempotent_and_skips_existing_open_lock(self):
		from qr_scanner.patches.migrate_user_locks_to_lock_log import execute

		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 1, update_modified=False)
		execute()
		execute()

		# Also verify when custom_qr_locked is 1 while an open Locked log already exists
		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 1, update_modified=False)
		execute()

		logs = frappe.get_all(
			"QR Scan Lock Log",
			filters={"locked_user": self.test_user, "status": "Locked"},
			fields=["name"],
		)
		self.assertEqual(len(logs), 1)
		self.assertEqual(frappe.db.get_value("User", self.test_user, "custom_qr_locked"), 0)

	def test_noop_when_column_missing(self):
		from qr_scanner.patches.migrate_user_locks_to_lock_log import execute

		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 1, update_modified=False)
		with patch.object(frappe.db, "has_column", return_value=False) as mock_has_column:
			execute()

		mock_has_column.assert_called_with("User", "custom_qr_locked")
		logs = frappe.get_all("QR Scan Lock Log", filters={"locked_user": self.test_user})
		self.assertEqual(len(logs), 0)


class TestQRScannerUnlockAndAudit(FrappeTestCase):
	def _ensure_role(self, role_name: str):
		if not frappe.db.exists("Role", role_name):
			frappe.get_doc({"doctype": "Role", "role_name": role_name, "desk_access": 1}).insert(
				ignore_permissions=True
			)

	def _ensure_test_user(self, email: str, first_name: str, last_name: str, roles: list[str]):
		if frappe.db.exists("User", email):
			doc = frappe.get_doc("User", email)
		else:
			doc = frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": first_name,
					"last_name": last_name,
					"send_welcome_email": 0,
					"user_type": "System User",
				}
			)
			doc.insert(ignore_permissions=True)

		doc.set("roles", [{"role": r} for r in roles])
		doc.save(ignore_permissions=True)
		return email

	def _new_qr_code(self) -> str:
		code = f"U{uuid.uuid4().hex}".upper()
		self.assertEqual(len(code), 33)
		self.created_qr_codes.append(code)
		return code

	def _insert_lock_log(
		self,
		locked_user: str,
		status: str = "Locked",
		duplicate_type: str = "Consecutive",
		duplicate_qr_code: str | None = None,
		original_scanned_by: str | None = None,
		original_scan_time=None,
		locked_at=None,
		unlocked_by: str | None = None,
		unlocked_at=None,
		device_label: str | None = None,
	) -> str:
		doc = frappe.get_doc(
			{
				"doctype": "QR Scan Lock Log",
				"locked_user": locked_user,
				"status": status,
				"locked_at": locked_at or now_datetime(),
				"duplicate_type": duplicate_type,
				"duplicate_qr_code": duplicate_qr_code,
				"original_scan_time": original_scan_time,
				"original_scanned_by": original_scanned_by,
				"unlocked_by": unlocked_by,
				"unlocked_at": unlocked_at,
				"device_label": device_label,
			}
		)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()
		self.created_lock_logs.append(doc.name)
		return doc.name

	def setUp(self):
		frappe.set_user("Administrator")
		self._ensure_role("QR Scanner User")
		self._ensure_role("QR Scanner Manager")

		self.created_qr_codes: list[str] = []
		self.created_lock_logs: list[str] = []
		self.scanner_user = "test_qr_unlock_u1@example.com"
		self.scanner_user_2 = "test_qr_unlock_u2@example.com"
		self.manager_user = "test_qr_unlock_mgr@example.com"
		self.unprivileged_user = "test_qr_unlock_unpriv@example.com"
		self.test_users = [
			self.scanner_user,
			self.scanner_user_2,
			self.manager_user,
			self.unprivileged_user,
		]

		self._ensure_test_user(self.scanner_user, "Unlock", "One", ["QR Scanner User"])
		self._ensure_test_user(self.scanner_user_2, "Unlock", "Two", ["QR Scanner User"])
		self._ensure_test_user(self.manager_user, "Unlock", "Manager", ["QR Scanner Manager"])
		self._ensure_test_user(self.unprivileged_user, "Unlock", "Unpriv", [])

		if not frappe.db.exists("QR Scan Settings", "QR Scan Settings"):
			frappe.get_doc(
				{
					"doctype": "QR Scan Settings",
					"lock_on_duplicate": 1,
					"consecutive_window_sec": 60,
				}
			).insert(ignore_permissions=True)

		settings = frappe.get_single("QR Scan Settings")
		self._orig_lock_on_duplicate = settings.lock_on_duplicate
		self._orig_consecutive_window_sec = settings.consecutive_window_sec
		settings.lock_on_duplicate = 1
		settings.consecutive_window_sec = 60
		settings.save(ignore_permissions=True)

		for user in self.test_users:
			frappe.db.delete("QR Scan Lock Log", {"locked_user": user})
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")
		if self.created_lock_logs:
			frappe.db.delete("QR Scan Lock Log", {"name": ["in", self.created_lock_logs]})
		for user in self.test_users:
			frappe.db.delete("QR Scan Lock Log", {"locked_user": user})
		if self.created_qr_codes:
			frappe.db.delete("QR Scan Lock Log", {"duplicate_qr_code": ["in", self.created_qr_codes]})
			frappe.db.delete("QR Scan Record", {"qr_code": ["in", self.created_qr_codes]})

		if frappe.db.exists("QR Scan Settings", "QR Scan Settings"):
			settings = frappe.get_single("QR Scan Settings")
			settings.lock_on_duplicate = self._orig_lock_on_duplicate
			settings.consecutive_window_sec = self._orig_consecutive_window_sec
			settings.save(ignore_permissions=True)

		for user in self.test_users:
			if frappe.db.exists("User", user):
				frappe.delete_doc("User", user, force=True, ignore_permissions=True)
		frappe.db.commit()

	def test_get_lock_status_readonly(self):
		frappe.set_user(self.unprivileged_user)
		with self.assertRaises(frappe.PermissionError):
			get_lock_status()

		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			get_lock_status()

		frappe.set_user(self.scanner_user)
		res_unlocked = get_lock_status()
		self.assertEqual(res_unlocked, {"locked": False, "lock_info": None})

		# Locking another user must not report scanner_user as locked
		frappe.set_user(self.scanner_user_2)
		code_other = self._new_qr_code()
		self.assertTrue(create_scan(code_other).get("created"))
		self.assertTrue(create_scan(code_other).get("locked"))

		frappe.set_user(self.scanner_user)
		self.assertEqual(get_lock_status(), {"locked": False, "lock_info": None})

		# Lock scanner_user via duplicate scan and verify read-only status
		code = self._new_qr_code()
		self.assertTrue(create_scan(code).get("created"))
		dup_res = create_scan(code)
		self.assertTrue(dup_res.get("locked"))
		lock_name = dup_res["lock_info"]["name"]

		before_row = frappe.db.get_value(
			"QR Scan Lock Log",
			lock_name,
			["status", "modified", "unlocked_by", "unlocked_at"],
			as_dict=True,
		)
		before_count = frappe.db.count("QR Scan Lock Log", {"locked_user": self.scanner_user})

		res_locked = get_lock_status()
		res_locked_2 = get_lock_status()

		self.assertEqual(res_locked, res_locked_2)
		self.assertIs(res_locked.get("locked"), True)
		info = res_locked.get("lock_info") or {}
		self.assertEqual(info.get("name"), lock_name)
		self.assertEqual(info.get("locked_user"), self.scanner_user)
		self.assertEqual(info.get("duplicate_type"), "Consecutive")
		self.assertEqual(info.get("duplicate_qr_code"), code)
		self.assertEqual(info.get("original_scanned_by"), self.scanner_user)
		self.assertEqual(info.get("original_scanned_by_full_name"), "Unlock One")
		self.assertTrue(bool(info.get("locked_at")))
		self.assertTrue(bool(info.get("original_scan_time")))

		after_row = frappe.db.get_value(
			"QR Scan Lock Log",
			lock_name,
			["status", "modified", "unlocked_by", "unlocked_at"],
			as_dict=True,
		)
		after_count = frappe.db.count("QR Scan Lock Log", {"locked_user": self.scanner_user})
		self.assertEqual(before_count, after_count)
		self.assertEqual(before_row, after_row)

	def test_get_locked_users_and_history_permissions_and_enrichment(self):
		frappe.set_user(self.scanner_user)
		code_1 = self._new_qr_code()
		self.assertTrue(create_scan(code_1).get("created"))
		dup_1 = create_scan(code_1, client_meta=json.dumps({"device_label": "Bay-A"}))
		lock_1_name = dup_1["lock_info"]["name"]

		# Create an already-unlocked Historical entry and an active Legacy lock for scanner_user_2
		frappe.set_user("Administrator")
		code_hist = self._new_qr_code()
		frappe.set_user(self.manager_user)
		self.assertTrue(create_scan(code_hist).get("created"))
		frappe.set_user("Administrator")
		unlocked_name = self._insert_lock_log(
			locked_user=self.scanner_user_2,
			status="Unlocked",
			duplicate_type="Historical",
			duplicate_qr_code=code_hist,
			original_scanned_by=self.manager_user,
			original_scan_time=add_to_date(now_datetime(), minutes=-10),
			locked_at=add_to_date(now_datetime(), minutes=-5),
			unlocked_by=self.manager_user,
			unlocked_at=add_to_date(now_datetime(), minutes=-4),
		)
		legacy_name = self._insert_lock_log(
			locked_user=self.scanner_user_2,
			status="Locked",
			duplicate_type="Legacy",
			duplicate_qr_code=None,
			original_scanned_by=None,
			locked_at=add_to_date(now_datetime(), minutes=-2),
		)

		for non_mgr in (self.scanner_user, self.unprivileged_user, "Guest"):
			frappe.set_user(non_mgr)
			self.assertEqual(get_locked_users(), [])
			self.assertEqual(get_lock_history(), [])

		self.assertIsInstance(api_module._ACTIVE_LOCK_LOG_FIELDS, tuple)
		self.assertNotIn("unlocked_by", api_module._ACTIVE_LOCK_LOG_FIELDS)
		self.assertNotIn("unlocked_at", api_module._ACTIVE_LOCK_LOG_FIELDS)

		frappe.set_user(self.manager_user)
		locked_rows = get_locked_users()
		test_locked = {r["name"]: r for r in locked_rows if r.get("locked_user") in self.test_users}
		self.assertEqual(set(test_locked.keys()), {lock_1_name, legacy_name})

		row_1 = test_locked[lock_1_name]
		self.assertEqual(row_1.get("locked_user"), self.scanner_user)
		self.assertEqual(row_1.get("locked_user_full_name"), "Unlock One")
		self.assertEqual(row_1.get("original_scanned_by"), self.scanner_user)
		self.assertEqual(row_1.get("original_scanned_by_full_name"), "Unlock One")
		self.assertEqual(row_1.get("duplicate_type"), "Consecutive")
		self.assertEqual(row_1.get("duplicate_qr_code"), code_1)
		self.assertEqual(row_1.get("device_label"), "Bay-A")
		self.assertTrue(bool(row_1.get("locked_at")))
		self.assertNotIn("unlocked_by", row_1)
		self.assertNotIn("unlocked_at", row_1)

		row_legacy = test_locked[legacy_name]
		self.assertEqual(row_legacy.get("locked_user_full_name"), "Unlock Two")
		self.assertIsNone(row_legacy.get("original_scanned_by_full_name"))
		self.assertEqual(row_legacy.get("duplicate_type"), "Legacy")
		self.assertIsNone(row_legacy.get("duplicate_qr_code"))

		with patch("frappe.get_all", wraps=frappe.get_all) as mock_get_all:
			history_rows = get_lock_history()
		user_queries = [c for c in mock_get_all.call_args_list if c.args[0] == "User"]
		self.assertEqual(len(user_queries), 1)
		test_history = {r["name"]: r for r in history_rows if r.get("locked_user") in self.test_users}
		self.assertEqual(set(test_history.keys()), {lock_1_name, legacy_name, unlocked_name})

		hist_unlocked = test_history[unlocked_name]
		self.assertEqual(hist_unlocked.get("status"), "Unlocked")
		self.assertEqual(hist_unlocked.get("locked_user_full_name"), "Unlock Two")
		self.assertEqual(hist_unlocked.get("original_scanned_by_full_name"), "Unlock Manager")
		self.assertEqual(hist_unlocked.get("unlocked_by"), self.manager_user)
		self.assertEqual(hist_unlocked.get("unlocked_by_full_name"), "Unlock Manager")
		self.assertEqual(hist_unlocked.get("duplicate_type"), "Historical")
		self.assertEqual(hist_unlocked.get("duplicate_qr_code"), code_hist)
		self.assertTrue(bool(hist_unlocked.get("locked_at")))
		self.assertTrue(bool(hist_unlocked.get("unlocked_at")))

		hist_active = test_history[lock_1_name]
		self.assertEqual(hist_active.get("status"), "Locked")
		self.assertIsNone(hist_active.get("unlocked_by_full_name"))
		self.assertIsNone(hist_active.get("unlocked_at"))

	def test_get_lock_history_limit_clamping(self):
		frappe.set_user("Administrator")
		for idx in range(3):
			self._insert_lock_log(
				locked_user=self.scanner_user,
				status="Unlocked" if idx < 2 else "Locked",
				duplicate_type="Legacy",
				locked_at=add_to_date(now_datetime(), minutes=-(10 - idx)),
			)

		frappe.set_user(self.manager_user)
		self.assertEqual(len(get_lock_history(0)), 1)
		self.assertEqual(len(get_lock_history(-5)), 1)
		self.assertEqual(len(get_lock_history(2)), 2)

		with patch("frappe.get_all", wraps=frappe.get_all) as mock_get_all:
			res_huge = get_lock_history(9999)
			self.assertGreaterEqual(len(res_huge), 3)
			lock_log_calls = [c for c in mock_get_all.call_args_list if c.args[0] == "QR Scan Lock Log"]
			self.assertEqual(len(lock_log_calls), 1)
			self.assertEqual(lock_log_calls[0].kwargs.get("limit_page_length"), 200)

			mock_get_all.reset_mock()
			res_bad = get_lock_history("abc")
			self.assertGreaterEqual(len(res_bad), 3)
			lock_log_calls = [c for c in mock_get_all.call_args_list if c.args[0] == "QR Scan Lock Log"]
			self.assertEqual(lock_log_calls[0].kwargs.get("limit_page_length"), 50)

			mock_get_all.reset_mock()
			res_none = get_lock_history(None)
			self.assertGreaterEqual(len(res_none), 3)
			lock_log_calls = [c for c in mock_get_all.call_args_list if c.args[0] == "QR Scan Lock Log"]
			self.assertEqual(lock_log_calls[0].kwargs.get("limit_page_length"), 50)

	def test_remote_unlock_closes_all_open_locks_and_permits_manager_self_unlock(self):
		frappe.set_user(self.scanner_user)
		code_1 = self._new_qr_code()
		self.assertTrue(create_scan(code_1).get("created"))
		dup_res = create_scan(code_1)
		open_lock_1 = dup_res["lock_info"]["name"]

		# Create a second open lock row + an already-unlocked historical row for the same user
		frappe.set_user("Administrator")
		open_lock_2 = self._insert_lock_log(
			locked_user=self.scanner_user,
			status="Locked",
			duplicate_type="Legacy",
			locked_at=add_to_date(now_datetime(), seconds=-5),
		)
		old_unlocked_at = add_to_date(now_datetime(), hours=-1)
		old_unlocked = self._insert_lock_log(
			locked_user=self.scanner_user,
			status="Unlocked",
			duplicate_type="Legacy",
			locked_at=add_to_date(now_datetime(), hours=-2),
			unlocked_by="Administrator",
			unlocked_at=old_unlocked_at,
		)

		for non_mgr in (self.scanner_user, self.unprivileged_user, "Guest"):
			frappe.set_user(non_mgr)
			res_denied = remote_unlock(self.scanner_user)
			self.assertFalse(res_denied.get("ok"))

		# Both open locks must still be Locked
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", open_lock_1, "status"), "Locked")
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", open_lock_2, "status"), "Locked")

		# Manager unlocks scanner_user (even with lock_name passed, all open locks for target_user close)
		frappe.set_user(self.manager_user)
		with patch("frappe.publish_realtime", wraps=frappe.publish_realtime) as mock_rt:
			res_ok = remote_unlock(self.scanner_user, lock_name=open_lock_1)

		self.assertTrue(res_ok.get("ok"))

		for lock_name in (open_lock_1, open_lock_2):
			row = frappe.db.get_value(
				"QR Scan Lock Log",
				lock_name,
				["status", "unlocked_by", "unlocked_at"],
				as_dict=True,
			)
			self.assertEqual(row.status, "Unlocked")
			self.assertEqual(row.unlocked_by, self.manager_user)
			self.assertTrue(bool(row.unlocked_at))

		# Already-unlocked historical row must remain untouched
		old_row = frappe.db.get_value(
			"QR Scan Lock Log",
			old_unlocked,
			["status", "unlocked_by"],
			as_dict=True,
		)
		self.assertEqual(old_row.status, "Unlocked")
		self.assertEqual(old_row.unlocked_by, "Administrator")

		remote_events = [c for c in mock_rt.call_args_list if c.kwargs.get("event") == "qr_unlock_remote"]
		updated_events = [c for c in mock_rt.call_args_list if c.kwargs.get("event") == "qr_lock_updated"]
		self.assertEqual(len(remote_events), 1)
		self.assertEqual(remote_events[0].kwargs.get("user"), self.scanner_user)
		self.assertIsNone(remote_events[0].kwargs.get("room"))
		self.assertEqual(
			remote_events[0].kwargs.get("message"), {"user": self.scanner_user, "status": "unlocked"}
		)
		self.assertEqual(len(updated_events), 1)
		self.assertEqual(updated_events[0].kwargs.get("room"), get_doctype_room("QR Scan Lock Log"))
		self.assertIsNone(updated_events[0].kwargs.get("user"))
		self.assertEqual(
			updated_events[0].kwargs.get("message"), {"user": self.scanner_user, "status": "unlocked"}
		)
		self.assertNotIn("lock_info", updated_events[0].kwargs.get("message", {}))

		# Scanner user is now unlocked and can scan again
		frappe.set_user(self.scanner_user)
		self.assertEqual(get_lock_status(), {"locked": False, "lock_info": None})
		self.assertTrue(create_scan(self._new_qr_code()).get("created"))

		# Manager can unlock themselves
		frappe.set_user(self.manager_user)
		mgr_code = self._new_qr_code()
		self.assertTrue(create_scan(mgr_code).get("created"))
		mgr_dup = create_scan(mgr_code)
		self.assertTrue(mgr_dup.get("locked"))
		mgr_lock_name = mgr_dup["lock_info"]["name"]

		res_self = remote_unlock(self.manager_user)
		self.assertTrue(res_self.get("ok"))
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", mgr_lock_name, "status"), "Unlocked")
		self.assertEqual(
			frappe.db.get_value("QR Scan Lock Log", mgr_lock_name, "unlocked_by"), self.manager_user
		)
		self.assertEqual(get_lock_status(), {"locked": False, "lock_info": None})

		# Unlocking an already-unlocked user returns ok=False
		res_already = remote_unlock(self.scanner_user)
		self.assertFalse(res_already.get("ok"))

	def test_remote_unlock_validates_inputs_and_survives_realtime_error(self):
		frappe.set_user(self.scanner_user)
		code_a = self._new_qr_code()
		self.assertTrue(create_scan(code_a).get("created"))
		lock_a = create_scan(code_a)["lock_info"]["name"]

		frappe.set_user(self.scanner_user_2)
		code_b = self._new_qr_code()
		self.assertTrue(create_scan(code_b).get("created"))
		lock_b = create_scan(code_b)["lock_info"]["name"]

		frappe.set_user(self.manager_user)
		self.assertFalse(remote_unlock("").get("ok"))
		self.assertFalse(remote_unlock("missing_qr_user@example.com").get("ok"))

		# Mismatched lock_name belonging to another user must fail without unlocking either user
		res_mismatch = remote_unlock(self.scanner_user, lock_name=lock_b)
		self.assertFalse(res_mismatch.get("ok"))
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_a, "status"), "Locked")
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_b, "status"), "Locked")

		# Post-commit realtime failure must not prevent second event or turn committed unlock into an error
		def fail_post_commit_realtime(*args, **kwargs):
			if not kwargs.get("after_commit"):
				raise RuntimeError("redis down")

		with patch("frappe.publish_realtime", side_effect=fail_post_commit_realtime) as mock_rt:
			res_rt_err = remote_unlock(self.scanner_user)

		self.assertTrue(res_rt_err.get("ok"))
		post_commit_events = [
			c.kwargs.get("event") for c in mock_rt.call_args_list if not c.kwargs.get("after_commit")
		]
		self.assertEqual(post_commit_events, ["qr_unlock_remote", "qr_lock_updated"])
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_a, "status"), "Unlocked")
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_a, "unlocked_by"), self.manager_user)

	def test_remote_unlock_uses_for_update_and_skips_already_unlocked_rows(self):
		frappe.set_user("Administrator")
		lock_1 = self._insert_lock_log(
			locked_user=self.scanner_user,
			status="Locked",
			duplicate_type="Legacy",
		)
		lock_2 = self._insert_lock_log(
			locked_user=self.scanner_user,
			status="Locked",
			duplicate_type="Legacy",
		)

		frappe.set_user(self.manager_user)
		orig_get_values = frappe.db.get_values
		orig_get_doc = frappe.get_doc
		get_doc_for_update_calls: list[tuple[str, bool | None]] = []

		def wrapped_get_doc(*args, **kwargs):
			doc = orig_get_doc(*args, **kwargs)
			if len(args) >= 2 and args[0] == "QR Scan Lock Log":
				get_doc_for_update_calls.append((args[1], kwargs.get("for_update")))
				if args[1] == lock_1:
					# Simulate concurrent transaction having already unlocked lock_1
					doc.status = "Unlocked"
					doc.unlocked_by = "Administrator"
			return doc

		with (
			patch.object(frappe.db, "get_values", wraps=orig_get_values) as mock_get_values,
			patch("frappe.get_doc", side_effect=wrapped_get_doc),
			patch("frappe.publish_realtime", wraps=frappe.publish_realtime) as mock_rt,
		):
			res_partial = remote_unlock(self.scanner_user)

		self.assertTrue(res_partial.get("ok"))
		lock_queries = [
			c
			for c in mock_get_values.call_args_list
			if ((c.args and c.args[0] == "QR Scan Lock Log") or c.kwargs.get("doctype") == "QR Scan Lock Log")
			and c.kwargs.get("filters") == {"locked_user": self.scanner_user, "status": "Locked"}
			and c.kwargs.get("pluck") is True
			and c.kwargs.get("for_update") is True
		]
		self.assertEqual(len(lock_queries), 1)
		self.assertIn((lock_1, True), get_doc_for_update_calls)
		self.assertIn((lock_2, True), get_doc_for_update_calls)
		self.assertTrue(all(fu is True for _, fu in get_doc_for_update_calls))
		self.assertEqual(
			{c.kwargs.get("event") for c in mock_rt.call_args_list if not c.kwargs.get("after_commit")},
			{"qr_unlock_remote", "qr_lock_updated"},
		)

		# lock_1 was skipped because its status was not Locked; lock_2 was unlocked
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_1, "status"), "Locked")
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_2, "status"), "Unlocked")
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_2, "unlocked_by"), self.manager_user)

		# Now if the remaining lock_1 row also flips status != Locked before save, remote_unlock returns ok=False
		# and emits no realtime events
		def wrapped_get_doc_all_unlocked(*args, **kwargs):
			doc = orig_get_doc(*args, **kwargs)
			if len(args) >= 2 and args[0] == "QR Scan Lock Log" and args[1] == lock_1:
				doc.status = "Unlocked"
			return doc

		with (
			patch("frappe.get_doc", side_effect=wrapped_get_doc_all_unlocked),
			patch("frappe.publish_realtime", wraps=frappe.publish_realtime) as mock_rt_none,
		):
			res_none = remote_unlock(self.scanner_user)

		self.assertFalse(res_none.get("ok"))
		self.assertEqual(frappe.db.get_value("QR Scan Lock Log", lock_1, "status"), "Locked")
		self.assertEqual(mock_rt_none.call_count, 0)
