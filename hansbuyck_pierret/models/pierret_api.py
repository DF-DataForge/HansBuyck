"""Thin HTTP client for the Pierret Customer Services API (no Odoo imports)."""
import requests


class PierretError(Exception):
    pass


class PierretClient:
    def __init__(self, base_url, username, password, timeout=60):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.timeout = timeout
        self.session = requests.Session()
        self.token = None

    def _auth(self):
        try:
            r = self.session.post(
                self.base_url + "/AUTH",
                json={"UserName": self.username, "Password": self.password},
                timeout=self.timeout,
            )
        except requests.RequestException as e:
            raise PierretError("AUTH failed: %s" % e) from e
        if not r.ok:
            raise PierretError("AUTH failed: HTTP %s" % r.status_code)
        # Response format is not documented: accept {"Token": ...} (any case) or a bare string.
        token = None
        try:
            data = r.json()
        except ValueError:
            data = r.text
        if isinstance(data, dict):
            for key, value in data.items():
                if key.lower() == "token" and value:
                    token = str(value)
        elif isinstance(data, str):
            token = data.strip().strip('"')
        if not token:
            raise PierretError("AUTH succeeded but no token found in the response")
        self.token = token

    def _request(self, method, path, retry=True, **kwargs):
        if not self.token:
            self._auth()
        try:
            r = self.session.request(
                method, self.base_url + path, headers={"TOKEN": self.token},
                timeout=self.timeout, **kwargs
            )
        except requests.RequestException as e:
            raise PierretError("%s %s failed: %s" % (method, path, e)) from e
        if r.status_code in (401, 403) and retry:
            self.token = None
            return self._request(method, path, retry=False, **kwargs)
        if not r.ok:
            raise PierretError("%s %s: HTTP %s %s" % (method, path, r.status_code, r.text[:200]))
        return r

    @staticmethod
    def _as_list(data):
        # ORDERS_LIST is documented both as an array and as a single object.
        if isinstance(data, dict):
            return [data]
        return data or []

    def orders(self, **params):
        params = {k: v for k, v in params.items() if v}
        return self._as_list(self._request("GET", "/ORDERS_LIST", params=params).json())

    def order_file(self, order_id, doc_type):
        """Return PDF bytes, or None when the document is not (yet) available."""
        try:
            r = self._request("GET", "/ORDER_FILE", params={"ORDER": order_id, "TYPE": doc_type})
        except PierretError:
            return None
        return r.content if r.content[:4] == b"%PDF" else None

    def contacts(self, update_after=None):
        params = {"UpdateAfter": update_after} if update_after else {}
        return self._as_list(self._request("GET", "/CONTACT_LIST", params=params).json())

    def contact_upsert(self, payload):
        return self._request("POST", "/CONTACT_ADD", json=payload).json()
