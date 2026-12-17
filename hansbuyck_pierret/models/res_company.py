from odoo import fields, models
from odoo.modules import module
from odoo.exceptions import UserError

from .pierret_api import PierretClient


class ResCompany(models.Model):
    _inherit = "res.company"

    pierret_base_url = fields.Char(
        default="https://dev.pierret.net:1443/CustomerServices", groups="base.group_system")
    pierret_username = fields.Char(groups="base.group_system")
    pierret_password = fields.Char(groups="base.group_system")
    pierret_import_contacts = fields.Boolean(
        help="Create/update Odoo contacts from the Pierret contact list.",
        groups="base.group_system")
    pierret_last_order_sync = fields.Datetime(readonly=True, groups="base.group_system")
    pierret_last_contact_sync = fields.Datetime(readonly=True, groups="base.group_system")

    def _pierret_client(self):
        self.ensure_one()
        company = self.sudo()
        if not (company.pierret_base_url and company.pierret_username and company.pierret_password):
            raise UserError(self.env._("Pierret credentials are not configured for %s.", self.name))
        return PierretClient(
            company.pierret_base_url, company.pierret_username, company.pierret_password)

    def _pierret_commit(self):
        """Keep what is already synced if a later API call fails (not during tests)."""
        if not module.current_test:
            self.env.cr.commit()


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pierret_base_url = fields.Char(related="company_id.pierret_base_url", readonly=False)
    pierret_username = fields.Char(related="company_id.pierret_username", readonly=False)
    pierret_password = fields.Char(related="company_id.pierret_password", readonly=False)
    pierret_import_contacts = fields.Boolean(
        related="company_id.pierret_import_contacts", readonly=False)
    pierret_last_order_sync = fields.Datetime(related="company_id.pierret_last_order_sync")
    pierret_last_contact_sync = fields.Datetime(related="company_id.pierret_last_contact_sync")

    def action_pierret_sync_now(self):
        self.env["pierret.order"].sudo()._sync_company(self.company_id, raise_errors=True)
        return {"type": "ir.actions.client", "tag": "reload"}
