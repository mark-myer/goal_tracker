import ssl

from questlog.services.odoo_fetcher import _ssl_context


def test_verifies_certificates_by_default(monkeypatch):
    monkeypatch.delenv("ODOO_VERIFY_SSL", raising=False)
    assert _ssl_context() is None


def test_can_opt_out_explicitly(monkeypatch):
    monkeypatch.setenv("ODOO_VERIFY_SSL", "false")
    ctx = _ssl_context()
    assert ctx is not None and ctx.verify_mode == ssl.CERT_NONE
