import frappe
from frappe.model.document import Document


class QRScanLockLog(Document):
	pass


def on_doctype_update():
	"""Create composite index on (locked_user, status) for fast active-lock lookups."""
	frappe.db.add_index("QR Scan Lock Log", ["locked_user", "status"])
