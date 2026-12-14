import frappe
from frappe.utils import now_datetime


def execute():
	"""Migrate legacy User.custom_qr_locked=1 flags to QR Scan Lock Log entries."""
	if not frappe.db.has_column("User", "custom_qr_locked"):
		return

	locked_users = frappe.get_all("User", filters={"custom_qr_locked": 1}, pluck="name")
	for user in locked_users:
		if not frappe.db.exists("QR Scan Lock Log", {"locked_user": user, "status": "Locked"}):
			frappe.get_doc(
				{
					"doctype": "QR Scan Lock Log",
					"locked_user": user,
					"status": "Locked",
					"duplicate_type": "Legacy",
					"locked_at": now_datetime(),
				}
			).insert(ignore_permissions=True)
		frappe.db.set_value("User", user, "custom_qr_locked", 0, update_modified=False)
