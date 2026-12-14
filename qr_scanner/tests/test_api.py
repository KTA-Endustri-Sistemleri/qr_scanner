from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.tests.utils import FrappeTestCase

from qr_scanner.api import create_scan, get_locked_users, remote_unlock, verify_unlock_password


class TestQRScannerAPI(FrappeTestCase):
	def setUp(self):
		"""Prepare testing environment: User, Roles, Settings"""
		self.test_user = "test_qrscanner@example.com"

		if not frappe.db.exists("User", self.test_user):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": self.test_user,
					"first_name": "Test",
					"last_name": "QR Scanner",
					"send_welcome_email": 0,
				}
			).insert(ignore_permissions=True)

		frappe.set_user(self.test_user)

		# Ensure QR Scan Settings exists and is configured for locking
		if not frappe.db.exists("QR Scan Settings", "QR Scan Settings"):
			frappe.get_doc(
				{"doctype": "QR Scan Settings", "lock_on_duplicate": 1, "unlock_password": "admin"}
			).insert(ignore_permissions=True)

		doc = frappe.get_single("QR Scan Settings")
		doc.lock_on_duplicate = 1
		doc.unlock_password = "admin"
		doc.save(ignore_permissions=True)

		# Reset any existing records
		frappe.db.sql("DELETE FROM `tabQR Scan Record`")
		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 0)

	def tearDown(self):
		"""Clean up database after tests"""
		frappe.set_user("Administrator")
		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 0)
		frappe.db.sql("DELETE FROM `tabQR Scan Record`")

	def test_1_create_valid_scan(self):
		"""Test scanning a valid 33-character QR Code"""
		valid_code = "123456789012345678901234567890123"
		res = create_scan(valid_code)
		self.assertEqual(res.get("ok"), True)
		self.assertEqual(res.get("created"), True)

		# Ensure it exists in the database
		self.assertTrue(frappe.db.exists("QR Scan Record", {"qr_code": valid_code}))

	def test_2_invalid_length(self):
		"""Test scanning a code that is not 33 characters long"""
		res = create_scan("123")
		self.assertEqual(res.get("ok"), False)
		self.assertEqual(res.get("reason"), "invalid_length")

	def test_3_duplicate_locking(self):
		"""Test that scanning a duplicate locks the user (Server Side Lock requirement)"""
		valid_code = "DUPLICATETESTCODE1234567890123456"

		# First scan -> Success
		res1 = create_scan(valid_code)
		self.assertEqual(res1.get("ok"), True)
		self.assertEqual(res1.get("created"), True)

		# Second scan -> Duplicate Error
		res2 = create_scan(valid_code)
		self.assertEqual(res2.get("ok"), True)
		self.assertEqual(res2.get("reason"), "duplicate")

		# Verify Server-Side Lock was triggered on the User
		is_locked = frappe.db.get_value("User", self.test_user, "custom_qr_locked")
		self.assertEqual(is_locked, 1)

	def test_4_verify_unlock_password(self):
		"""Test that the correct password unlocks the user and the wrong one doesn't"""
		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 1)

		# Wrong password
		res_wrong = verify_unlock_password("wrongpassword")
		self.assertEqual(res_wrong.get("ok"), False)
		self.assertEqual(frappe.db.get_value("User", self.test_user, "custom_qr_locked"), 1)

		# Correct password
		res_correct = verify_unlock_password("admin")
		self.assertEqual(res_correct.get("ok"), True)
		self.assertEqual(frappe.db.get_value("User", self.test_user, "custom_qr_locked"), 0)

	def test_5_get_locked_users_and_remote_unlock(self):
		"""Test the manager remote unlocking features"""
		frappe.db.set_value("User", self.test_user, "custom_qr_locked", 1)

		# Switch to Administrator who has System Manager role to test getting locked users
		frappe.set_user("Administrator")
		locked_users = get_locked_users()

		# Assert at least our test user is returned in the list
		self.assertTrue(any(u.get("name") == self.test_user for u in locked_users))

		# Test Remote Unlock execution
		res = remote_unlock(self.test_user)
		self.assertEqual(res.get("ok"), True)

		# Ensure the target user is actively unlocked
		self.assertEqual(frappe.db.get_value("User", self.test_user, "custom_qr_locked"), 0)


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
