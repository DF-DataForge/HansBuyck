{
    "name": "Hans Buyck – Pierret-koppeling (proof of concept)",
    "summary": "Synchroniseert Pierret-orders, order-pdf's en contacten via de Pierret Customer Services API",
    "description": """
Proof of concept van de koppeling met de Pierret Customer Services API:

* Orders en offerteaanvragen van Pierret worden elke 30 minuten opgehaald
  (menu *Pierret*), met status, leverdata en uitstel in de chatter.
* De orderbevestiging (vanaf status *In productie*) en de leverbon (vanaf
  *Gefactureerd*/*Afgesloten*) worden als pdf bij de Pierret-order en de
  gekoppelde verkooporder bewaard.
* Een Pierret-order wordt gekoppeld aan de verkooporder waarvan het nummer in
  de klantreferentie staat.
* Contacten kunnen met een knop naar MyPierret gestuurd worden; importeren
  uit MyPierret is optioneel.
""",
    "version": "20.0.0.1.0",
    "category": "Sales/Sales",
    "author": "Data Forge",
    "license": "LGPL-3",
    "depends": ["sale"],
    "external_dependencies": {"python": ["requests"]},
    "data": [
        "security/ir.access.csv",
        "data/ir_cron.xml",
        "views/pierret_order_views.xml",
        "views/res_partner_views.xml",
        "views/sale_order_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "application": True,
}
