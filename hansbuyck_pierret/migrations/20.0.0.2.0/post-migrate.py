def migrate(cr, version):
    """Pierret's test server only listens on port 1443."""
    cr.execute(
        "UPDATE res_company SET pierret_base_url = %s WHERE pierret_base_url = %s",
        ("https://dev.pierret.net:1443/CustomerServices", "https://dev.pierret.net/CustomerServices"),
    )
