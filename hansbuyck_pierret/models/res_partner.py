import re

from odoo import api, fields, models
from odoo.exceptions import UserError

from .pierret_api import PierretError

READONLY_FIELDS = ("Company", "CreationDate", "LastUpdate")
LANG_MAP = {"fr-be": "fr_BE", "nl-be": "nl_BE", "fr-fr": "fr_FR"}


class ResPartner(models.Model):
    _inherit = "res.partner"

    pierret_contact_id = fields.Char("Pierret contact ID", copy=False, index=True)
    pierret_type = fields.Selection(
        [("CTC", "Contact"), ("PRO", "Prospect"), ("CLI", "Customer")],
        string="Pierret type", default="CLI")
    pierret_vat_rate = fields.Selection(
        [(v, v) for v in ("3", "5.5", "6", "10", "16", "17", "19.6", "20", "21", "ECEE", "C")],
        string="Pierret VAT rate", default="21")
    pierret_last_update = fields.Datetime("Pierret last update", readonly=True, copy=False)
    pierret_order_ids = fields.One2many("pierret.order", "partner_id", string="Pierret orders")

    # ---------- Odoo -> Pierret ----------
    def _pierret_payload(self):
        self.ensure_one()
        first, _sep, last = (self.name or "").strip().partition(" ")
        if not last:
            first, last = "", first
        street, number = self.street or "", ""
        m = re.match(r"^(.*?)[\s,]+(\d+\s?[A-Za-z]?)$", street)
        if m:
            street, number = m.group(1), m.group(2)
        prefix, tel = "", (self.phone or "").replace(" ", "")
        m = re.match(r"^(\+(?:32|31|33|352|49|44))(\d+)$", tel)
        if m:
            prefix, tel = m.group(1), m.group(2)
        lang = {v: k for k, v in LANG_MAP.items()}.get(self.lang, "fr-be")
        user = self.user_id
        return {
            "ID": self.pierret_contact_id or "",
            "Source": "CP",  # "Customer Platform", the value Pierret asked us to use
            "Type": self.pierret_type or "CLI",
            "LastName": last,
            "FirstName": first,
            "Language": lang,
            "TelPrefix": prefix,
            "TelNumber": tel,
            "Email": self.email or "",
            "Address": {
                "Street": street,
                "StreetNumber": number,
                "PostalCode": self.zip or "",
                "City": self.city or "",
                "Box": self.street2 or "",
                "Country": self.country_id.code or "",
            },
            "TVA": self.pierret_vat_rate or "21",
            "Money": "EUR",
            "Responsible": {"Name": user.name or "", "Email": user.email or ""},
        }

    @api.model
    def _pierret_merge(self, existing, payload):
        """CONTACT_ADD erases every field that is empty or missing, so an update
        must send the complete contact: what Pierret has, with Odoo's non-empty
        values on top."""
        merged = {k: v for k, v in existing.items() if k not in READONLY_FIELDS}
        for key, value in payload.items():
            if isinstance(value, dict):
                sub = dict(merged.get(key) or {})
                sub.update({k: v for k, v in value.items() if v not in ("", None)})
                merged[key] = sub
            elif value not in ("", None):
                merged[key] = value
        return merged

    def action_pierret_push(self):
        """Create or update the contact at Pierret. Manual on purpose: CONTACT_ADD
        silently creates a duplicate when the ID does not match."""
        for partner in self:
            if not partner.email:
                raise UserError(self.env._("%s has no e-mail address; Pierret requires one.", partner.display_name))
            client = partner.env.company._pierret_client()
            payload = partner._pierret_payload()
            try:
                if partner.pierret_contact_id:
                    existing = next((c for c in client.contacts()
                                     if str(c.get("ID")) == partner.pierret_contact_id), None)
                    if not existing:
                        raise UserError(self.env._(
                            "Pierret contact %s no longer exists. Clear the Pierret contact ID to create it again.",
                            partner.pierret_contact_id))
                    payload = self._pierret_merge(existing, payload)
                else:
                    payload["WorksiteSame"] = 1
                res = client.contact_upsert(payload)
            except PierretError as e:
                raise UserError(str(e)) from e
            new_id = ((res or {}).get("ContactUpdated") or {}).get("ID")
            if not new_id:
                raise UserError(self.env._("Pierret returned no contact ID: %s", res))
            partner.pierret_contact_id = str(new_id)
            # Persist the ID immediately so a later failure cannot cause a duplicate.
            partner.env.company._pierret_commit()
        return True

    # ---------- Pierret -> Odoo ----------
    def _pierret_vals(self, c):
        addr = c.get("Address") or {}
        vals = {
            "pierret_contact_id": str(c.get("ID") or ""),
            "name": " ".join(filter(None, [c.get("FirstName"), c.get("LastName")])) or "Pierret %s" % c.get("ID"),
            "email": c.get("Email") or False,
            "phone": " ".join(filter(None, [c.get("TelPrefix"), c.get("TelNumber")])) or False,
            "street": " ".join(filter(None, [addr.get("Street"), addr.get("StreetNumber")])) or False,
            "street2": addr.get("Box") or False,
            "zip": addr.get("PostalCode") or False,
            "city": addr.get("City") or False,
            "pierret_last_update": c.get("LastUpdate") or False,
        }
        if c.get("Type") in ("CTC", "PRO", "CLI"):
            vals["pierret_type"] = c["Type"]
        if c.get("TVA") in dict(self._fields["pierret_vat_rate"].selection):
            vals["pierret_vat_rate"] = c["TVA"]
        if addr.get("Country"):
            country = self.env["res.country"].search([("code", "=", addr["Country"].upper())], limit=1)
            if country:
                vals["country_id"] = country.id
        lang = LANG_MAP.get(c.get("Language"))
        if lang and self.env["res.lang"].search_count([("code", "=", lang)]):
            vals["lang"] = lang
        return vals

    def _pierret_import(self, contacts):
        for c in contacts:
            if not c.get("ID"):
                continue
            partner = self.search([("pierret_contact_id", "=", str(c["ID"]))], limit=1)
            if not partner and c.get("Email"):
                partner = self.search(
                    [("email", "=ilike", c["Email"]), ("pierret_contact_id", "=", False)], limit=1)
            vals = self._pierret_vals(c)
            if partner:
                # Odoo stays master for existing contacts: only link and stamp.
                partner.write({k: vals[k] for k in ("pierret_contact_id", "pierret_last_update")})
            else:
                self.create(vals)
