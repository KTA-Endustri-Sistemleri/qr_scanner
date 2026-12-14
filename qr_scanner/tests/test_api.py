import json
import uuid
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.model.document import Document
from frappe.tests.utils import FrappeTestCase
from frappe.utils import add_to_date, now_datetime

import qr_scanner.api as api_module
from qr_scanner.api import create_scan, get_client_settings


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
		self.assertEqual(lock_events[0].kwargs.get("message", {}).get("user"), self.scanner_user)
		self.assertEqual(lock_events[0].kwargs.get("message", {}).get("status"), "locked")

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
