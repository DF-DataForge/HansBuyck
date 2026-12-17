from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models.pierret_api import PierretClient

ORDER = {
    "OrderID": "PVC2026/01234", "StatusCode": "AS", "TypeCode": "STD",
    "OrderDate": "2026-09-14", "OrderRef": "S-TEST-1 Janssens", "OrderUserEmail": "user@example.com",
    "WinproUser": "", "DemandID": "26-032676", "DeliveryDateMin": "0000-00-00",
    "DeliveryDateMax": "0000-00-00", "DeliveryWeek": 0, "DeliveryPicture": "", "DeliveryReported": 0,
    "OrderAmount": 1250.5, "OrderOrigin": "", "ProjectNumber": "",
    "FinalClient": {"FinalClientID": 592232, "FinalClientName": "John DOE"},
    "FramesQty": 4, "FramesWeight": 180.0,
}
CONTACT = {
    "ID": "592232", "Source": "BAO", "Type": "CLI", "LastName": "DOE", "FirstName": "John",
    "Language": "nl-be", "TelPrefix": "+32", "TelNumber": "470000000", "Email": "john.doe@example.com",
    "Address": {"Street": "Voorbeeldstraat", "StreetNumber": "36", "PostalCode": "8000",
                "City": "Brugge", "Box": "", "Country": "BE"},
    "TVA": "6", "Money": "EUR", "WorksiteSame": 1, "LastUpdate": "2025-10-13 16:54:27",
}


class FakeClient:
    def __init__(self):
        self.order_rows = [dict(ORDER)]
        self.contact_rows = [dict(CONTACT)]
        self.order_params = []
        self.file_calls = []
        self.upserts = []

    def orders(self, **params):
        self.order_params.append(params)
        return self.order_rows

    def order_file(self, order_id, doc_type):
        self.file_calls.append((order_id, doc_type))
        return b"%PDF-1.4 test"

    def contacts(self, update_after=None):
        return self.contact_rows

    def contact_upsert(self, payload):
        self.upserts.append(payload)
        stored = dict(payload, ID=payload["ID"] or "700001", Remark=payload.get("Remark") or "Bel na 17u")
        self.contact_rows = [c for c in self.contact_rows if c["ID"] != stored["ID"]] + [stored]
        return {"Msg": "ok", "ContactUpdated": stored}


@tagged("post_install", "-at_install")
class TestPierret(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"pierret_username": "TEST", "pierret_password": "x"})
        cls.Order = cls.env["pierret.order"]
        cls.fake = FakeClient()
        patcher = patch.object(type(cls.env["res.company"]), "_pierret_client", lambda self: cls.fake)
        patcher.start()
        cls.addClassCleanup(patcher.stop)

    def setUp(self):
        super().setUp()
        self.fake.__init__()

    def _sync(self):
        self.Order._sync_company(self.company, raise_errors=True)
        return self.Order.search([("name", "=", ORDER["OrderID"])])

    def test_order_created_and_mapped(self):
        order = self._sync()
        self.assertEqual(len(order), 1)
        self.assertEqual(order.status_code, "AS")
        self.assertEqual(order.product_line, "PVC")
        self.assertFalse(order.delivery_date_min, "0000-00-00 becomes empty")
        self.assertEqual(order.amount, 1250.5)
        self.assertEqual(order.final_client_name, "John DOE")
        self.assertEqual(self.fake.order_params[0], {}, "first run is a full load")
        self.assertFalse(self.fake.file_calls, "no documents before status PR")

    def test_incremental_update_and_documents(self):
        order = self._sync()
        self.fake.order_rows[0].update(StatusCode="PR", DeliveryDateMin="2026-12-14", DeliveryReported=1)
        self._sync()
        self.assertEqual(len(self.Order.search([("name", "=", ORDER["OrderID"])])), 1, "no duplicate")
        self.assertIn("UpdateAfter", self.fake.order_params[-1])
        self.assertEqual(order.status_code, "PR")
        self.assertTrue(order.delivery_reported)
        self.assertEqual(str(order.delivery_date_min), "2026-12-14")
        self.assertEqual(self.fake.file_calls, [(order.name, "PRODUCTION")])
        self.assertTrue(order.has_production_doc)
        self.assertFalse(order.has_delivery_doc)
        self.fake.order_rows[0]["StatusCode"] = "FA"
        self._sync()
        self.assertEqual(self.fake.file_calls[-1], (order.name, "LIVRAISON"))
        self.assertEqual(len(self.fake.file_calls), 2, "each PDF is fetched once")
        attachments = self.env["ir.attachment"].search(
            [("res_model", "=", "pierret.order"), ("res_id", "=", order.id)])
        self.assertEqual(len(attachments), 2)

    def test_non_billable_delivery_note_only_when_closed(self):
        self.fake.order_rows = [dict(ORDER, OrderID="SAV2026/00077", StatusCode="FA", OrderOrigin=ORDER["OrderID"])]
        self.Order._sync_company(self.company, raise_errors=True)
        self.assertEqual(self.fake.file_calls, [("SAV2026/00077", "PRODUCTION")])

    def test_links_sale_order_and_partner(self):
        partner = self.env["res.partner"].create({"name": "John Doe", "pierret_contact_id": "592232"})
        sale = self.env["sale.order"].create({"partner_id": partner.id, "name": "S-TEST-1"})
        self.fake.order_rows[0]["StatusCode"] = "PR"
        order = self._sync()
        self.assertEqual(order.partner_id, partner)
        self.assertEqual(order.sale_order_id, sale)
        self.assertEqual(sale.pierret_order_count, 1)
        self.assertTrue(self.env["ir.attachment"].search_count(
            [("res_model", "=", "sale.order"), ("res_id", "=", sale.id)]), "PDF also on the sales order")

    def test_contact_import_is_optional(self):
        Partner = self.env["res.partner"]
        self._sync()
        self.assertFalse(Partner.search([("pierret_contact_id", "=", "592232")]))
        existing = Partner.create({"name": "Mijn klant", "email": "JOHN.DOE@example.com"})
        self.company.pierret_import_contacts = True
        order = self._sync()
        self.assertEqual(existing.pierret_contact_id, "592232", "matched on e-mail, not duplicated")
        self.assertEqual(existing.name, "Mijn klant", "Odoo stays master")
        self.assertEqual(order.partner_id, existing)
        self.fake.contact_rows = [dict(CONTACT, ID="600001", Email="nieuw@example.com")]
        self._sync()
        new = Partner.search([("pierret_contact_id", "=", "600001")])
        self.assertEqual((new.name, new.street, new.zip, new.country_id.code, new.pierret_vat_rate),
                         ("John DOE", "Voorbeeldstraat 36", "8000", "BE", "6"))

    def test_push_contact(self):
        partner = self.env["res.partner"].create({
            "name": "Jan Peeters", "street": "Dorpsstraat 12", "zip": "8000", "city": "Brugge",
            "country_id": self.env.ref("base.be").id, "phone": "+32 470 11 22 33", "email": "jan@example.com",
        })
        partner.action_pierret_push()
        payload = self.fake.upserts[0]
        self.assertEqual((payload["ID"], payload["FirstName"], payload["LastName"]), ("", "Jan", "Peeters"))
        self.assertEqual(payload["Address"]["Street"], "Dorpsstraat")
        self.assertEqual(payload["Address"]["StreetNumber"], "12")
        self.assertEqual((payload["TelPrefix"], payload["TelNumber"]), ("+32", "470112233"))
        self.assertEqual(partner.pierret_contact_id, "700001")
        partner.action_pierret_push()
        update = self.fake.upserts[1]
        self.assertEqual(update["ID"], "700001", "second push updates, no duplicate")
        self.assertEqual(payload["Source"], "CP")
        self.assertEqual(update["Remark"], "Bel na 17u", "fields kept at Pierret are sent back, not erased")
        partner.phone = False
        partner.action_pierret_push()
        self.assertEqual(self.fake.upserts[2]["TelNumber"], "470112233", "an empty Odoo value does not erase")
        partner.pierret_contact_id = "999"
        with self.assertRaises(UserError, msg="unknown ID would silently create a duplicate"):
            partner.action_pierret_push()
        partner.write({"pierret_contact_id": False, "email": False})
        with self.assertRaises(UserError):
            partner.action_pierret_push()

    def test_client_parses_token_and_single_object(self):
        class Resp:
            ok, status_code, text, content = True, 200, "", b""
            def __init__(self, data): self._data = data
            def json(self): return self._data
        client = PierretClient("https://example.invalid/CustomerServices/", "u", "p")
        with patch.object(client.session, "post", return_value=Resp({"Token": "abc"})) as post, \
             patch.object(client.session, "request", return_value=Resp(dict(ORDER))) as request:
            self.assertEqual(len(client.orders(UpdateAfter=None)), 1)
            self.assertEqual(request.call_args.kwargs["headers"], {"TOKEN": "abc"})
            self.assertEqual(post.call_args.kwargs["json"], {"Username": "u", "Password": "p"})
