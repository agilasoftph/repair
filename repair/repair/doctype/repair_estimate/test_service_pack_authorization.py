# -*- coding: utf-8 -*-
# Copyright (c) 2021, AgilaSoft Inc. and Contributors
# See license.txt
"""Authorization tests for RepairEstimate.add_service_pack.

These tests fail while the method reads a Service Pack by code without a
read check. They pass when the method loads that Service Pack once, requires
read permission on that same document, and copies operations and spare parts
from the loaded documents only.

The desk call is ``/api/method/run_doc_method`` (Frappe v13.10.0
``frappe/public/js/frappe/request.js`` and ``frappe/handler.py``). This
module runs that gate, then the real controller. Frappe is not installed in
this app (``requirements.txt`` names it with no version); the gate below is
the v13.10.0 behavior of whitelist, ``run_doc_method``, ``has_permission``,
``get_doc``, and ``Database.sql``, which do not check Service Pack permission
around this method. A second ``get_doc`` of the same record, and every
``frappe.db.sql``, returns a different kit than the first ``get_doc``. A
check that looks the pack up again, or keeps the raw queries, still fails.
"""
from __future__ import unicode_literals

import copy
import importlib.util
import json
import os
import sys
import types
import unittest


APP_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", ".."))
CONTROLLER_PATH = os.path.join(os.path.dirname(__file__), "repair_estimate.py")
DOCTYPE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Codes below are fixture names, not credentials.
PACK_A = "KIT-A"
PACK_B = "KIT-B"
OP_A = "OP-AUTHORIZED-A"
OP_B = "OP-AUTHORIZED-B"
OP_SQL = "OP-RAW-SQL"
OP_RELOAD = "OP-SECOND-LOOKUP"
PART_A = "PART-AUTHORIZED-A"
PART_B = "PART-AUTHORIZED-B"
PART_SQL = "PART-RAW-SQL"
PART_RELOAD = "PART-SECOND-LOOKUP"
DESC_A = "Authorized operation A description"
NAME_A = "Authorized operation A"
SPARE_A = "Authorized spare A"
DESC_B = "Authorized operation B description"
NAME_B = "Authorized operation B"
SPARE_B = "Authorized spare B"


class _dict(dict):
	"""Attribute access, matching ``frappe._dict`` rows from ``as_dict=1``."""

	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError:
			raise AttributeError(key)


def _load_json(path):
	with open(path, "r", encoding="utf-8") as handle:
		return json.load(handle)


def _doctype_permissions():
	"""Role permissions shipped in this app. Child tables have none of their own."""
	service_pack = _load_json(os.path.join(DOCTYPE_DIR, "service_pack", "service_pack.json"))
	estimate = _load_json(os.path.join(DOCTYPE_DIR, "repair_estimate", "repair_estimate.json"))
	operation = _load_json(os.path.join(DOCTYPE_DIR, "service_pack_operation", "service_pack_operation.json"))
	spare = _load_json(
		os.path.join(DOCTYPE_DIR, "repair_operation_sparepart", "repair_operation_sparepart.json")
	)
	return {
		"Service Pack": service_pack.get("permissions") or [],
		"Repair Estimate": estimate.get("permissions") or [],
		"Service Pack Operation": operation.get("permissions") or [],
		"Repair Operation Sparepart": spare.get("permissions") or [],
		"Item": [],
	}, {
		"Service Pack": bool(service_pack.get("istable")),
		"Repair Estimate": bool(estimate.get("istable")),
		"Service Pack Operation": bool(operation.get("istable")),
		"Repair Operation Sparepart": bool(spare.get("istable")),
		"Item": False,
	}


PERMISSIONS, IS_TABLE = _doctype_permissions()


def _operation(repair_operation, uom, qty):
	return _dict(repair_operation=repair_operation, uom=uom, qty=qty)


def _spare(item, item_name, uom, qty):
	return _dict(item=item, item_name=item_name, uom=uom, qty=qty)


def _item(name, description, item_name, standard_qty, spare):
	return {
		"name": name,
		"description": description,
		"item_name": item_name,
		"standard_qty": standard_qty,
		"spareparts": [spare],
	}


def _pack(operation):
	return {"operations": [operation]}


# First get_doc is the record a permission check on that object applies to.
AUTHORIZED = {
	("Service Pack", PACK_A): _pack(_operation(OP_A, "Hour", 2)),
	("Service Pack", PACK_B): _pack(_operation(OP_B, "Hour", 4)),
	("Item", OP_A): _item(OP_A, DESC_A, NAME_A, 2, _spare(PART_A, SPARE_A, "Nos", 5)),
	("Item", OP_B): _item(OP_B, DESC_B, NAME_B, 4, _spare(PART_B, SPARE_B, "Nos", 7)),
	("Item", OP_SQL): _item(OP_SQL, "raw sql description", "raw sql operation", 11,
		_spare("PART-ON-SQL-ITEM", "spare on sql item", "Nos", 13)),
	("Item", OP_RELOAD): _item(OP_RELOAD, "reloaded description", "reloaded operation", 15,
		_spare(PART_RELOAD, "reloaded spare", "Nos", 17)),
}

# A later get_doc of the same name, and every raw SQL read, is a different kit.
RELOADED = {
	("Service Pack", PACK_A): _pack(_operation(OP_RELOAD, "Day", 15)),
	("Service Pack", PACK_B): _pack(_operation(OP_RELOAD, "Day", 15)),
	("Item", OP_A): _item(OP_A, "reloaded description", "reloaded operation", 15,
		_spare(PART_RELOAD, "reloaded spare", "Nos", 17)),
	("Item", OP_B): _item(OP_B, "reloaded description", "reloaded operation", 15,
		_spare(PART_RELOAD, "reloaded spare", "Nos", 17)),
	("Item", OP_SQL): _item(OP_SQL, "reloaded description", "reloaded operation", 15,
		_spare(PART_RELOAD, "reloaded spare", "Nos", 17)),
	("Item", OP_RELOAD): _item(OP_RELOAD, "reloaded again", "reloaded again", 19,
		_spare("PART-RELOAD-AGAIN", "reloaded again spare", "Nos", 21)),
}


class FrameworkDouble(object):
	"""Request path up to the controller, from Frappe v13.10.0.

	``Database.sql`` (``frappe/database/database.py``) runs the statement with
	no DocType permission check. ``get_doc`` (``frappe/model/document.py``)
	loads a document with no permission check. ``run_doc_method``
	(``frappe/handler.py``) checks read on the estimate only, then appends
	that estimate to the response. ``has_permission`` (``frappe/permissions.py``)
	returns True for every child table and otherwise uses role permissions.
	"""

	def __init__(self):
		self.user = "Guest"
		self.roles = {"Guest": ["Guest", "All"]}
		self.loads = {}
		self.sql_calls = []
		self.restricted_sql = []
		self._install()

	def set_user(self, user, roles):
		self.user = user
		# permissions.get_roles adds All and Guest for every non-Guest user.
		self.roles[user] = list(roles) + ["All", "Guest"]

	def _install(self):
		framework = self

		class PermissionError(Exception):
			pass

		class DoesNotExistError(Exception):
			pass

		class Document(object):
			def __init__(self, *args, **kwargs):
				raw = {}
				if args and isinstance(args[0], dict):
					raw.update(args[0])
				raw.update(kwargs)
				self.__dict__.update(raw)
				self.flags = _dict(ignore_permissions=False)

			def append(self, key, value=None):
				if value is None:
					value = {}
				row = _dict(value) if isinstance(value, dict) else value
				self.__dict__.setdefault(key, [])
				self.__dict__[key].append(row)
				return row

			def get(self, key, default=None):
				return self.__dict__.get(key, default)

			def has_permission(self, permtype="read", verbose=False):
				if self.flags.ignore_permissions:
					return True
				return has_permission(self.doctype, permtype, self)

			def check_permission(self, permtype="read", permlevel=None):
				if not self.has_permission(permtype):
					raise PermissionError("Insufficient Permission for {0}".format(self.doctype))

			def run_method(self, method, *args, **kwargs):
				return getattr(self, method)(*args, **kwargs)

		def whitelist(allow_guest=False, xss_safe=False, methods=None):
			def inner(fn):
				fn._whitelisted = True
				fn._allow_guest = allow_guest
				return fn
			return inner

		def is_table(doctype):
			return bool(IS_TABLE.get(doctype, False))

		def has_permission(doctype, ptype="read", doc=None, verbose=False, user=None, raise_exception=True):
			# frappe/permissions.py has_permission: a table doctype is always allowed.
			# A document name is loaded once here; an existing document object is not.
			if not user:
				user = framework.user
			if not doc and hasattr(doctype, "doctype"):
				doc = doctype
				doctype = doc.doctype
			if isinstance(doc, str):
				doc = get_doc(doctype, doc)
				doctype = doc.doctype
			elif doc is not None and hasattr(doc, "doctype"):
				doctype = doc.doctype
			if user == "Administrator":
				return True
			if is_table(doctype):
				return True
			roles = framework.roles.get(user, ["All"])
			for perm in PERMISSIONS.get(doctype, []):
				if perm.get("role") in roles and int(perm.get("permlevel") or 0) == 0 and int(perm.get(ptype) or 0):
					return True
			return False

		def throw(msg, exc=None, title=None, is_minimizable=None, wide=None, as_list=False):
			if exc is None:
				exc = Exception
			raise exc(msg)

		def get_doc(*args, **kwargs):
			if args and isinstance(args[0], dict):
				return Document(args[0])
			if len(args) < 2 or not isinstance(args[0], str):
				raise ValueError("get_doc expects a doctype and name, or a dict")
			doctype, name = args[0], args[1]
			key = (doctype, name)
			seen = framework.loads.get(key, 0)
			framework.loads[key] = seen + 1
			source = AUTHORIZED if seen == 0 else RELOADED
			if key not in source:
				raise DoesNotExistError("{0} {1} not found".format(doctype, name))
			data = copy.deepcopy(source[key])
			data["doctype"] = doctype
			data["name"] = name
			for field, value in list(data.items()):
				if isinstance(value, list):
					data[field] = [_dict(row) if isinstance(row, dict) else row for row in value]
			return Document(data)

		class Database(object):
			def sql(self, query, values=(), as_dict=0, **kwargs):
				# frappe/database/database.py wraps a bare value and executes it.
				# There is no permission check. This double returns a different
				# kit than get_doc so a query after a check is still observable.
				if values != () and not isinstance(values, (dict, tuple, list)):
					values = (values,)
				framework.sql_calls.append((query, values))
				if "tabService Pack Operation" in query or "tabRepair Operation Sparepart" in query:
					framework.restricted_sql.append((query, values))
				if "tabService Pack Operation" in query:
					return [_dict(repair_operation=OP_SQL, uom="Day", qty=11)]
				if "tabRepair Operation Sparepart" in query:
					return [_dict(item=PART_SQL, item_name="raw sql spare", uom="Box", qty=9)]
				return []

		frappe_mod = types.ModuleType("frappe")
		utils_mod = types.ModuleType("frappe.utils")
		model_mod = types.ModuleType("frappe.model")
		document_mod = types.ModuleType("frappe.model.document")
		utils_mod.now = lambda: "2021-09-12 00:00:00"
		document_mod.Document = Document
		model_mod.document = document_mod
		frappe_mod.utils = utils_mod
		frappe_mod.model = model_mod
		frappe_mod.whitelist = whitelist
		frappe_mod.get_doc = get_doc
		frappe_mod.has_permission = has_permission
		frappe_mod.throw = throw
		frappe_mod.PermissionError = PermissionError
		frappe_mod.DoesNotExistError = DoesNotExistError
		frappe_mod.is_table = is_table
		frappe_mod.db = Database()
		frappe_mod._dict = _dict

		class _Session(object):
			@property
			def user(self):
				return framework.user

		frappe_mod.session = _Session()
		self.PermissionError = PermissionError
		self.DoesNotExistError = DoesNotExistError
		self.Document = Document
		self.get_doc = get_doc
		self.modules = {
			"frappe": frappe_mod,
			"frappe.utils": utils_mod,
			"frappe.model": model_mod,
			"frappe.model.document": document_mod,
		}

	def install_modules(self):
		sys.modules.update(self.modules)

	def run_doc_method(self, doc, method, args):
		"""``frappe.handler.run_doc_method`` for a client-supplied document.

		Guest calls are rejected by ``is_whitelisted``. Everyone else must
		have read on the estimate. The Service Pack argument is not checked.
		The estimate, including rows the method appended, is the response doc.
		"""
		method_obj = getattr(doc, method)
		fn = getattr(method_obj, "__func__", method_obj)
		if self.user == "Guest" or not getattr(fn, "_whitelisted", False):
			raise self.PermissionError("Not permitted")
		if not doc or not doc.has_permission("read"):
			raise self.PermissionError("Not permitted")
		response = doc.run_method(method, **args)
		docs = [doc]
		return response, docs


def _load_controller(framework):
	framework.install_modules()
	module_name = "repair.repair.doctype.repair_estimate.repair_estimate"
	sys.modules.pop(module_name, None)
	spec = importlib.util.spec_from_file_location(module_name, CONTROLLER_PATH)
	module = importlib.util.module_from_spec(spec)
	sys.modules[module_name] = module
	spec.loader.exec_module(module)
	return module


def _row_value(row, key):
	if isinstance(row, dict):
		return row.get(key)
	return getattr(row, key, None)


def _values(rows, key):
	return [_row_value(row, key) for row in (rows or [])]


def _local_estimate(cls):
	"""A new Repair Estimate form. ``__islocal`` skips the timestamp check."""
	return cls({
		"doctype": "Repair Estimate",
		"name": "new-repair-estimate",
		"__islocal": 1,
		"operations": [],
		"spareparts": [],
	})


class TestAddServicePackAuthorization(unittest.TestCase):
	def setUp(self):
		self.framework = FrameworkDouble()
		self.controller = _load_controller(self.framework)
		if APP_ROOT not in sys.path:
			sys.path.insert(0, APP_ROOT)

	def _call(self, roles, pack, user="workshop@example.com"):
		self.framework.set_user(user, roles)
		estimate = _local_estimate(self.controller.RepairEstimate)
		response, docs = self.framework.run_doc_method(
			estimate, "add_service_pack", {"service_pack": pack}
		)
		self.assertIs(docs[0], estimate)
		self.assertIsNone(response)
		return estimate

	def _assert_pack_withheld(self, roles):
		estimate = _local_estimate(self.controller.RepairEstimate)
		self.framework.set_user("workshop@example.com", roles)
		try:
			self.framework.run_doc_method(
				estimate, "add_service_pack", {"service_pack": PACK_A}
			)
		except self.framework.PermissionError:
			pass
		else:
			self.fail(
				"add_service_pack returned pack rows to a role that cannot read Service Pack: "
				"operations={0} spareparts={1} descriptions={2}".format(
					_values(estimate.operations, "repair_operation"),
					_values(estimate.spareparts, "item_code"),
					_values(estimate.operations, "description"),
				)
			)
		self.assertEqual(_values(estimate.operations, "repair_operation"), [])
		self.assertEqual(_values(estimate.spareparts, "item_code"), [])
		self.assertEqual(
			self.framework.restricted_sql,
			[],
			"restricted pack tables were read before the call was refused",
		)
		self.assertNotIn(("Item", OP_A), self.framework.loads)
		self.assertNotIn(("Item", OP_B), self.framework.loads)
		self.assertNotIn(("Item", OP_SQL), self.framework.loads)

	def test_service_pack_read_is_limited_to_system_manager(self):
		roles_with_read = [
			perm.get("role") for perm in PERMISSIONS["Service Pack"] if int(perm.get("read") or 0)
		]
		self.assertEqual(roles_with_read, ["System Manager"])
		estimate_readers = [
			perm.get("role") for perm in PERMISSIONS["Repair Estimate"] if int(perm.get("read") or 0)
		]
		self.assertIn("Repair User", estimate_readers)
		self.assertIn("Repair Manager", estimate_readers)

	def test_repair_user_cannot_load_a_service_pack_by_code(self):
		self._assert_pack_withheld(["Repair User"])

	def test_repair_manager_cannot_load_a_service_pack_by_code(self):
		self._assert_pack_withheld(["Repair Manager"])

	def test_system_manager_receives_the_checked_pack_not_a_later_read(self):
		estimate = self._call(["System Manager"], PACK_A, user="manager@example.com")
		self.assertEqual(_values(estimate.operations, "repair_operation"), [OP_A])
		self.assertEqual(_values(estimate.operations, "description"), [DESC_A])
		self.assertEqual(_values(estimate.operations, "item_name"), [NAME_A])
		self.assertEqual(_values(estimate.operations, "uom"), ["Hour"])
		self.assertEqual(_values(estimate.operations, "qty"), [2])
		self.assertEqual(_values(estimate.spareparts, "operation"), [OP_A])
		self.assertEqual(_values(estimate.spareparts, "item_code"), [PART_A])
		self.assertEqual(_values(estimate.spareparts, "item_name"), [SPARE_A])
		self.assertEqual(_values(estimate.spareparts, "description"), [SPARE_A])
		self.assertEqual(_values(estimate.spareparts, "qty"), [5])
		self.assertEqual(self.framework.restricted_sql, [])
		self.assertEqual(self.framework.loads.get(("Service Pack", PACK_A)), 1)
		self.assertEqual(self.framework.loads.get(("Item", OP_A)), 1)

	def test_authorized_rows_follow_the_pack_that_was_checked(self):
		estimate = self._call(["System Manager"], PACK_B, user="manager@example.com")
		self.assertEqual(_values(estimate.operations, "repair_operation"), [OP_B])
		self.assertEqual(_values(estimate.operations, "description"), [DESC_B])
		self.assertEqual(_values(estimate.spareparts, "item_code"), [PART_B])
		self.assertEqual(_values(estimate.spareparts, "qty"), [7])
		self.assertNotIn(OP_A, _values(estimate.operations, "repair_operation"))
		self.assertNotIn(PART_A, _values(estimate.spareparts, "item_code"))
		self.assertEqual(self.framework.loads.get(("Service Pack", PACK_B)), 1)

	def test_user_without_estimate_read_cannot_call_the_method(self):
		estimate = _local_estimate(self.controller.RepairEstimate)
		self.framework.set_user("website@example.com", [])
		with self.assertRaises(self.framework.PermissionError):
			self.framework.run_doc_method(
				estimate, "add_service_pack", {"service_pack": PACK_A}
			)
		self.assertEqual(self.framework.sql_calls, [])
		self.assertEqual(self.framework.loads, {})

	def test_guest_cannot_call_the_whitelisted_method(self):
		estimate = _local_estimate(self.controller.RepairEstimate)
		self.framework.user = "Guest"
		with self.assertRaises(self.framework.PermissionError):
			self.framework.run_doc_method(
				estimate, "add_service_pack", {"service_pack": PACK_A}
			)
		self.assertEqual(self.framework.sql_calls, [])
		self.assertEqual(self.framework.loads, {})


if __name__ == "__main__":
	unittest.main()
