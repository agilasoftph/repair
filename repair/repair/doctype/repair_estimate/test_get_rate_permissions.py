# Copyright (c) 2026, AgilaSoft Inc. and Contributors
# See license.txt
"""Permission tests for the whitelisted repair-estimate rate lookup.

These tests fail while get_rate returns selling rates without checking that
the caller can read the Repair Estimate. They pass once that check is enforced
on the same document the rate is taken from.

Run against a Frappe site (the repair app's DocTypes are created here if the
site does not already have them):

    FRAPPE_SITES_PATH=/path/to/sites FRAPPE_SITE=<site> \
        python -m unittest repair.repair.doctype.repair_estimate.test_get_rate_permissions
"""

from __future__ import unicode_literals

import json
import os
import unittest

import frappe
import frappe.handler

GET_RATE = "repair.repair.doctype.repair_estimate.repair_estimate.get_rate"

WORKSHOP_USER = "workshop-rate@example.com"
REPAIR_USER = "repair-rate@example.com"
OWNER_USER = "owner-rate@example.com"
OWNER_ROLE = "Estimate Owner"

ESTIMATE_A = "SAL-QTN-2026-00001"
ESTIMATE_B = "SAL-QTN-2026-00002"
ITEM = "PANEL-01"
ITEM_OFF_ESTIMATE = "PANEL-OFF"
ITEM_UNPRICED = "PANEL-NONE"

# Rates are distinct per estimate and bill-to so a lookup that ignores the
# authorized document, or reads a different price list, cannot pass.
RATES = {
	ESTIMATE_A: {"Customer": 111.11, "Insurance": 222.22, "Warranty": 333.33},
	ESTIMATE_B: {"Customer": 444.44, "Insurance": 555.55, "Warranty": 666.66},
}
OFF_ESTIMATE_RATE = 777.77
PRICE_LISTS = {
	ESTIMATE_A: {"Customer": "PL-CUST-A", "Insurance": "PL-INS-A", "Warranty": "PL-WAR-A"},
	ESTIMATE_B: {"Customer": "PL-CUST-B", "Insurance": "PL-INS-B", "Warranty": "PL-WAR-B"},
}
BILL_TO_FIELD = {"Customer": "customer_pl", "Insurance": "insurance_pl", "Warranty": "warranty_pl"}

_CREATED_DOCTYPES = []
_CREATED_CUSTOM_PERMS = False


def _app_json(*parts):
	return os.path.join(os.path.dirname(__file__), *parts)


def _load_permissions():
	with open(_app_json("repair_estimate.json"), encoding="utf-8") as handle:
		return json.load(handle)["permissions"]


def _workshop_role_is_defined():
	path = os.path.join(
		os.path.dirname(__file__),
		"..",
		"repair_job_assignment",
		"repair_job_assignment.json",
	)
	with open(path, encoding="utf-8") as handle:
		permissions = json.load(handle)["permissions"]
	return any(perm.get("role") == "Workshop User" for perm in permissions)


def _connect():
	if getattr(frappe.local, "initialised", None) and getattr(frappe.local, "db", None):
		return
	sites_path = os.environ.get("FRAPPE_SITES_PATH")
	site = os.environ.get("FRAPPE_SITE")
	if not sites_path or not site:
		raise unittest.SkipTest(
			"Set FRAPPE_SITES_PATH and FRAPPE_SITE to a Frappe site before running these tests."
		)
	frappe.init(site=site, sites_path=sites_path)
	frappe.connect()
	frappe.flags.in_test = True


def _ensure_role(role_name):
	if frappe.db.exists("Role", role_name):
		return
	role = frappe.new_doc("Role")
	role.role_name = role_name
	role.desk_access = 1
	role.flags.ignore_permissions = True
	role.insert(ignore_permissions=True)


def _permission_fieldnames():
	return {df.fieldname for df in frappe.get_meta("DocPerm").fields}


def _doctype_permissions():
	allowed = _permission_fieldnames()
	rows = []
	for perm in _load_permissions():
		rows.append({key: value for key, value in perm.items() if key in allowed})
	rows.append({"role": OWNER_ROLE, "permlevel": 0, "read": 1, "if_owner": 1})
	return rows


def _ensure_doctype(name, fields, permissions):
	if frappe.db.exists("DocType", name):
		return False
	doc = frappe.get_doc(
		{
			"doctype": "DocType",
			"name": name,
			"module": "Custom",
			"custom": 1,
			"autoname": "prompt",
			"engine": "InnoDB",
			"is_submittable": 1 if name == "Repair Estimate" else 0,
			"fields": fields,
			"permissions": permissions,
		}
	)
	doc.insert(ignore_permissions=True)
	_CREATED_DOCTYPES.append(name)
	return True


def _ensure_user(email, roles):
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": email.split("@", 1)[0],
			"send_welcome_email": 0,
			"user_type": "System User",
			"roles": [{"role": role} for role in roles],
		}
	)
	user.flags.ignore_permissions = True
	user.insert(ignore_permissions=True)


def _insert_named(doctype, name, values, owner):
	if frappe.db.exists(doctype, name):
		frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	doc = frappe.get_doc({"doctype": doctype, "__newname": name, **values})
	doc.owner = owner
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.flags.ignore_links = True
	doc.insert(ignore_permissions=True, ignore_mandatory=True, ignore_links=True)
	if doc.owner != owner:
		frappe.db.set_value(doctype, doc.name, "owner", owner, update_modified=False)
	return doc.name


def _table_counts():
	counts = {}
	for doctype in ("Repair Estimate", "Item Price"):
		counts[doctype] = frappe.db.sql(f"select count(*) from `tab{doctype}`")[0][0]
	return counts


def call_get_rate(user, doc, item, billto):
	"""Invoke get_rate the way /api/method does: whitelist check, then the function."""
	frappe.set_user(user)
	frappe.local.form_dict = frappe._dict(cmd=GET_RATE, doc=doc, item=item, billto=billto)
	frappe.local.request = frappe._dict(method="POST")
	return frappe.handler.execute_cmd(GET_RATE)


def setUpModule():
	global _CREATED_CUSTOM_PERMS
	_connect()
	frappe.set_user("Administrator")
	frappe.flags.mute_emails = True
	# /api/method resolves the dotted path only when the app is installed.
	installed = frappe.get_installed_apps()
	if "repair" not in installed:
		installed.append("repair")
		frappe.db.set_global("installed_apps", json.dumps(installed))

	if not _workshop_role_is_defined():
		raise AssertionError("Workshop User is not a role in Repair Job Assignment permissions.")

	for role in ("Workshop User", "Repair User", "Repair Manager", "Estimate Owner"):
		_ensure_role(role)

	_ensure_doctype(
		"Item Price",
		[
			{"fieldname": "item_code", "fieldtype": "Data", "label": "Item Code"},
			{"fieldname": "price_list", "fieldtype": "Data", "label": "Price List"},
			{"fieldname": "price_list_rate", "fieldtype": "Float", "label": "Rate"},
		],
		[{"role": "System Manager", "permlevel": 0, "read": 1, "write": 1, "create": 1}],
	)
	created_estimate = _ensure_doctype(
		"Repair Estimate",
		[
			{"fieldname": "customer_pl", "fieldtype": "Data", "label": "Customer Price List"},
			{"fieldname": "insurance_pl", "fieldtype": "Data", "label": "Insurance Price List"},
			{"fieldname": "warranty_pl", "fieldtype": "Data", "label": "Warranty Price List"},
		],
		_doctype_permissions(),
	)
	if not created_estimate:
		_install_owner_perm_on_existing_doctype()

	_ensure_user(WORKSHOP_USER, ["Workshop User"])
	_ensure_user(REPAIR_USER, ["Repair User"])
	_ensure_user(OWNER_USER, [OWNER_ROLE])

	for estimate, lists in PRICE_LISTS.items():
		owner = OWNER_USER if estimate == ESTIMATE_A else REPAIR_USER
		_insert_named(
			"Repair Estimate",
			estimate,
			{BILL_TO_FIELD[billto]: price_list for billto, price_list in lists.items()},
			owner,
		)

	for estimate, lists in PRICE_LISTS.items():
		for billto, price_list in lists.items():
			_insert_named(
				"Item Price",
				f"IP-{estimate}-{billto}",
				{
					"item_code": ITEM,
					"price_list": price_list,
					"price_list_rate": RATES[estimate][billto],
				},
				"Administrator",
			)
	_insert_named(
		"Item Price",
		"IP-OFF-ESTIMATE",
		{
			"item_code": ITEM_OFF_ESTIMATE,
			"price_list": PRICE_LISTS[ESTIMATE_A]["Customer"],
			"price_list_rate": OFF_ESTIMATE_RATE,
		},
		"Administrator",
	)

	frappe.clear_cache()
	frappe.db.commit()


def _install_owner_perm_on_existing_doctype():
	global _CREATED_CUSTOM_PERMS
	if frappe.db.exists("Custom DocPerm", {"parent": "Repair Estimate", "role": OWNER_ROLE}):
		return
	existed = frappe.db.exists("Custom DocPerm", {"parent": "Repair Estimate"})
	from frappe.permissions import setup_custom_perms

	setup_custom_perms("Repair Estimate")
	if not existed:
		_CREATED_CUSTOM_PERMS = True
	perm = frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"parent": "Repair Estimate",
			"parenttype": "DocType",
			"parentfield": "permissions",
			"role": OWNER_ROLE,
			"permlevel": 0,
			"read": 1,
			"if_owner": 1,
		}
	)
	perm.flags.ignore_permissions = True
	perm.insert(ignore_permissions=True)


def tearDownModule():
	if not getattr(frappe.local, "db", None):
		return
	frappe.set_user("Administrator")
	for doctype, name in (
		("Item Price", "IP-OFF-ESTIMATE"),
		("Repair Estimate", ESTIMATE_A),
		("Repair Estimate", ESTIMATE_B),
	):
		if frappe.db.exists(doctype, name):
			frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)
	for estimate, lists in PRICE_LISTS.items():
		for billto in lists:
			name = f"IP-{estimate}-{billto}"
			if frappe.db.exists("Item Price", name):
				frappe.delete_doc("Item Price", name, force=True, ignore_permissions=True)
	for email in (WORKSHOP_USER, REPAIR_USER, OWNER_USER):
		if frappe.db.exists("User", email):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	if _CREATED_CUSTOM_PERMS:
		frappe.db.delete("Custom DocPerm", {"parent": "Repair Estimate"})
	for name in _CREATED_DOCTYPES:
		if frappe.db.exists("DocType", name):
			frappe.delete_doc("DocType", name, force=True, ignore_permissions=True)
	if frappe.db.exists("Role", OWNER_ROLE):
		frappe.delete_doc("Role", OWNER_ROLE, force=True, ignore_permissions=True)
	frappe.db.commit()


class TestGetRatePermissions(unittest.TestCase):
	def setUp(self):
		self.addCleanup(lambda: frappe.set_user("Administrator"))

	def test_shipped_permissions_hide_estimates_from_workshop_user(self):
		read_roles = {perm["role"] for perm in _load_permissions() if perm.get("read")}
		self.assertIn("Repair User", read_roles)
		self.assertNotIn("Workshop User", read_roles)
		self.assertTrue(_workshop_role_is_defined())
		frappe.set_user(WORKSHOP_USER)
		self.assertFalse(frappe.has_permission("Repair Estimate", "read", ESTIMATE_A))
		self.assertFalse(frappe.has_permission("Repair Estimate", "read", ESTIMATE_B))

	def test_workshop_user_cannot_read_rates_for_any_bill_to(self):
		for billto, rate in RATES[ESTIMATE_A].items():
			with self.subTest(billto=billto):
				self._assert_rate_hidden(WORKSHOP_USER, ESTIMATE_A, ITEM, billto, rate)
		for billto, rate in RATES[ESTIMATE_B].items():
			with self.subTest(estimate=ESTIMATE_B, billto=billto):
				self._assert_rate_hidden(WORKSHOP_USER, ESTIMATE_B, ITEM, billto, rate)

	def test_workshop_user_cannot_distinguish_unpriced_items_or_read_off_estimate_rates(self):
		# A missing price currently raises "No Pricelist found." A present price
		# returns the rate. Both must be the same permission denial.
		self._assert_rate_hidden(
			WORKSHOP_USER, ESTIMATE_A, ITEM_UNPRICED, "Customer", None
		)
		self._assert_rate_hidden(
			WORKSHOP_USER, ESTIMATE_A, ITEM_OFF_ESTIMATE, "Insurance", None
		)
		self._assert_rate_hidden(
			WORKSHOP_USER,
			ESTIMATE_A,
			ITEM_OFF_ESTIMATE,
			"Customer",
			OFF_ESTIMATE_RATE,
		)

	def test_reader_receives_only_the_price_list_on_that_estimate(self):
		for estimate, rates in RATES.items():
			for billto, rate in rates.items():
				with self.subTest(estimate=estimate, billto=billto):
					got = call_get_rate(REPAIR_USER, estimate, ITEM, billto)
					self.assertEqual(round(float(got), 2), rate)
					other = ESTIMATE_B if estimate == ESTIMATE_A else ESTIMATE_A
					self.assertNotEqual(round(float(got), 2), RATES[other][billto])

	def test_permission_is_bound_to_the_estimate_that_is_read(self):
		# Owner may read only ESTIMATE_A. A doctype-level check followed by the
		# original query would still return ESTIMATE_B's rate.
		frappe.set_user(OWNER_USER)
		self.assertTrue(frappe.has_permission("Repair Estimate", "read", ESTIMATE_A))
		self.assertFalse(frappe.has_permission("Repair Estimate", "read", ESTIMATE_B))
		got = call_get_rate(OWNER_USER, ESTIMATE_A, ITEM, "Customer")
		self.assertEqual(round(float(got), 2), RATES[ESTIMATE_A]["Customer"])
		self._assert_rate_hidden(
			OWNER_USER, ESTIMATE_B, ITEM, "Customer", RATES[ESTIMATE_B]["Customer"]
		)
		self._assert_rate_hidden(
			OWNER_USER, ESTIMATE_B, ITEM, "Warranty", RATES[ESTIMATE_B]["Warranty"]
		)

	def _assert_rate_hidden(self, user, doc, item, billto, secret_rate):
		before = _table_counts()
		try:
			returned = call_get_rate(user, doc, item, billto)
		except frappe.PermissionError:
			self.assertEqual(before, _table_counts())
			return
		except Exception as exc:
			self.assertEqual(before, _table_counts())
			self.fail(
				f"caller who cannot read {doc} reached the price lookup "
				f"({type(exc).__name__}: {exc})"
			)
		self.assertEqual(before, _table_counts())
		if secret_rate is not None:
			self.assertNotEqual(round(float(returned), 2), secret_rate)
		self.fail(f"caller who cannot read {doc} received rate {returned}")


if __name__ == "__main__":
	unittest.main()
