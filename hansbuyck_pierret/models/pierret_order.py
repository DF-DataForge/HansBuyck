import logging
import re
from datetime import timedelta
from zoneinfo import ZoneInfo

from odoo import api, fields, models
from odoo.exceptions import UserError

from .pierret_api import PierretError

_logger = logging.getLogger(__name__)

TZ = ZoneInfo("Europe/Brussels")  # API datetimes carry no timezone; assumed Belgian local time
OVERLAP = timedelta(hours=1)
STATUS = [
    ("DV", "Quote"), ("AF", "Pending financial approval"), ("TR", "Processing"),
    ("AS", "Awaiting signature"), ("PR", "In production"), ("FA", "Invoiced"), ("CL", "Closed"),
]
TYPES = [
    ("STD", "Standard delivery"), ("MSQ", "Insect screen"), ("CHA", "Site delivery"),
    ("ENL", "Customer pickup"), ("DJE", "Already picked up"), ("EXP", "Express"),
    ("TEC", "Technical intervention"),
]
NON_BILLABLE = ("SAV", "ENC")
MAX_DOCS_PER_RUN = 50


def _date(value):
    return value if value and not value.startswith("0000") else False


class PierretOrder(models.Model):
    _name = "pierret.order"
    _description = "Pierret order"
    _inherit = ["mail.thread"]
    _order = "order_date desc, name desc"

    name = fields.Char("Order ID", required=True, index=True, readonly=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda s: s.env.company)
    currency_id = fields.Many2one(related="company_id.currency_id")
    product_line = fields.Char(compute="_compute_product_line", store=True)
    status_code = fields.Selection(STATUS, string="Status", tracking=True, readonly=True)
    type_code = fields.Selection(TYPES, string="Delivery type", readonly=True)
    order_date = fields.Date(readonly=True)
    order_ref = fields.Char("Customer reference", readonly=True)
    order_user_email = fields.Char(readonly=True)
    winpro_user = fields.Char(readonly=True)
    demand_id = fields.Char("Demand", readonly=True)
    delivery_date_min = fields.Date(tracking=True, readonly=True)
    delivery_date_max = fields.Date(tracking=True, readonly=True)
    delivery_week = fields.Integer(readonly=True)
    delivery_picture = fields.Char(readonly=True)
    delivery_reported = fields.Boolean("Delivery postponed", tracking=True, readonly=True)
    amount = fields.Monetary(readonly=True)
    origin_ref = fields.Char("Originating order", readonly=True)
    origin_id = fields.Many2one("pierret.order", compute="_compute_origin_id", store=True)
    project_number = fields.Char(readonly=True)
    final_client_id = fields.Integer("End customer ID", readonly=True)
    final_client_name = fields.Char("End customer", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Contact")
    sale_order_id = fields.Many2one("sale.order", string="Sales order")
    frames_qty = fields.Integer(readonly=True)
    frames_weight = fields.Float("Frames weight (kg)", readonly=True)
    has_production_doc = fields.Boolean("Order confirmation", readonly=True)
    has_delivery_doc = fields.Boolean("Delivery note", readonly=True)

    _name_company_uniq = models.Constraint(
        "unique(name, company_id)", "This Pierret order already exists.")

    @api.depends("name")
    def _compute_product_line(self):
        for order in self:
            order.product_line = (order.name or "")[:3].upper()

    @api.depends("origin_ref")
    def _compute_origin_id(self):
        for order in self:
            order.origin_id = order.origin_ref and self.search(
                [("name", "=", order.origin_ref), ("company_id", "=", order.company_id.id)], limit=1)

    # ---------- mapping ----------
    def _vals_from_api(self, o):
        client = o.get("FinalClient") or {}
        return {
            "name": o["OrderID"],
            "status_code": o.get("StatusCode") if o.get("StatusCode") in dict(STATUS) else False,
            "type_code": o.get("TypeCode") if o.get("TypeCode") in dict(TYPES) else False,
            "order_date": _date(o.get("OrderDate")),
            "order_ref": o.get("OrderRef") or False,
            "order_user_email": o.get("OrderUserEmail") or False,
            "winpro_user": o.get("WinproUser") or False,
            "demand_id": o.get("DemandID") or False,
            "delivery_date_min": _date(o.get("DeliveryDateMin")),
            "delivery_date_max": _date(o.get("DeliveryDateMax")),
            "delivery_week": o.get("DeliveryWeek") or 0,
            "delivery_picture": o.get("DeliveryPicture") or False,
            "delivery_reported": bool(o.get("DeliveryReported")),
            "amount": o.get("OrderAmount") or 0.0,
            "origin_ref": o.get("OrderOrigin") or False,
            "project_number": o.get("ProjectNumber") or False,
            "final_client_id": client.get("FinalClientID") or 0,
            "final_client_name": client.get("FinalClientName") or False,
            "frames_qty": o.get("FramesQty") or 0,
            "frames_weight": o.get("FramesWeight") or 0.0,
        }

    def _auto_link(self):
        """Best-effort links; never overwrite a link set by a user."""
        for order in self:
            if not order.partner_id and order.final_client_id:
                # Assumption to confirm with Pierret: FinalClientID == Contact.ID
                order.partner_id = self.env["res.partner"].search(
                    [("pierret_contact_id", "=", str(order.final_client_id))], limit=1)
            if not order.sale_order_id and order.order_ref:
                # The customer reference entered in MyPierret should contain the
                # Odoo sales order number (e.g. "S00042 - Janssens").
                for token in re.findall(r"[A-Za-z0-9/_-]{4,}", order.order_ref):
                    sale = self.env["sale.order"].search(
                        [("company_id", "=", order.company_id.id), ("name", "=ilike", token)], limit=1)
                    if sale:
                        order.sale_order_id = sale
                        break

    # ---------- sync ----------
    @api.model
    def _cron_sync(self):
        companies = self.env["res.company"].sudo().search([("pierret_username", "!=", False)])
        for company in companies:
            self._sync_company(company)

    @api.model
    def _sync_company(self, company, raise_errors=False):
        company = company.sudo()
        try:
            client = company._pierret_client()
            self._sync_orders(company, client)
            company._pierret_commit()
            if company.pierret_import_contacts:
                self._sync_contacts(company, client)
                company._pierret_commit()
            self._sync_documents(company, client)
        except PierretError as e:
            _logger.error("Pierret sync failed for %s: %s", company.name, e)
            if raise_errors:
                raise UserError(str(e)) from e

    def _sync_orders(self, company, client):
        started = fields.Datetime.now()
        params = {}
        if company.pierret_last_order_sync:
            since = company.pierret_last_order_sync - OVERLAP
            params["UpdateAfter"] = since.replace(tzinfo=ZoneInfo("UTC")).astimezone(TZ).strftime(
                "%Y-%m-%dT%H:%M:%S")
        rows = [o for o in client.orders(**params) if o.get("OrderID")]
        existing = {o.name: o for o in self.search(
            [("company_id", "=", company.id), ("name", "in", [r["OrderID"] for r in rows])])}
        touched = self.browse()
        for row in rows:
            vals = self._vals_from_api(row)
            order = existing.get(vals["name"])
            if order:
                changed = {k: v for k, v in vals.items() if order[k] != v}
                if changed:
                    order.write(changed)
            else:
                order = self.create(dict(vals, company_id=company.id))
                existing[order.name] = order
            touched |= order
        touched._auto_link()
        company.pierret_last_order_sync = started
        _logger.info("Pierret: %s orders synced for %s", len(rows), company.name)

    def _sync_contacts(self, company, client):
        started = fields.Datetime.now()
        since = company.pierret_last_contact_sync
        # CONTACT_LIST only filters on a date: go back one day to be safe.
        update_after = since and (since - timedelta(days=1)).strftime("%Y-%m-%d")
        self.env["res.partner"]._pierret_import(client.contacts(update_after))
        company.pierret_last_contact_sync = started
        self.search([("company_id", "=", company.id), ("partner_id", "=", False)])._auto_link()

    def _sync_documents(self, company, client):
        """PRODUCTION from PR; LIVRAISON from FA (billable) or CL (SAV/ENC)."""
        todo = self.search([
            ("company_id", "=", company.id), "|",
            "&", ("has_production_doc", "=", False), ("status_code", "in", ("PR", "FA", "CL")),
            "&", ("has_delivery_doc", "=", False), ("status_code", "in", ("FA", "CL")),
        ], limit=MAX_DOCS_PER_RUN)
        for order in todo:
            if not order.has_production_doc:
                order._fetch_document(client, "PRODUCTION", "has_production_doc")
            delivery_from = ("CL",) if order.product_line in NON_BILLABLE else ("FA", "CL")
            if not order.has_delivery_doc and order.status_code in delivery_from:
                order._fetch_document(client, "LIVRAISON", "has_delivery_doc")
            company._pierret_commit()

    def _fetch_document(self, client, doc_type, flag):
        self.ensure_one()
        pdf = client.order_file(self.name, doc_type)
        if not pdf:
            return False
        targets = [self] + ([self.sale_order_id] if self.sale_order_id else [])
        for record in targets:
            self.env["ir.attachment"].create({
                "name": "%s_%s.pdf" % (self.name.replace("/", "-"), doc_type),
                "raw": pdf,
                "mimetype": "application/pdf",
                "res_model": record._name,
                "res_id": record.id,
            })
        self[flag] = True
        return True

    def action_fetch_documents(self):
        for order in self:
            client = order.company_id._pierret_client()
            order._fetch_document(client, "PRODUCTION", "has_production_doc")
            order._fetch_document(client, "LIVRAISON", "has_delivery_doc")
        return True
