from odoo import fields, models


class SaleOrder(models.Model):
    _inherit = "sale.order"

    pierret_order_ids = fields.One2many("pierret.order", "sale_order_id", string="Pierret orders")
    pierret_order_count = fields.Integer(compute="_compute_pierret_order_count")

    def _compute_pierret_order_count(self):
        for order in self:
            order.pierret_order_count = len(order.pierret_order_ids)

    def action_view_pierret_orders(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id("hansbuyck_pierret.pierret_order_action")
        action["domain"] = [("sale_order_id", "=", self.id)]
        action["context"] = {}
        return action
