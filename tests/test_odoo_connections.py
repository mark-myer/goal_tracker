from fastapi.testclient import TestClient

from questlog.database import Base, engine
from questlog.main import app

from conftest import login

client = login(TestClient(app))


def setup_function(test_function):
    del test_function
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)


def _connection():
    return client.post(
        "/odoo/connections",
        json={"name": "Prod", "url": "https://odoo.invalid", "db": "db", "user": "u", "api_key": "k"},
    ).json()["id"]


def test_delete_unused_connection():
    conn_id = _connection()
    assert client.delete(f"/odoo/connections/{conn_id}").json() == {"deleted": True}
    assert client.get("/odoo/connections").json() == []
    assert client.delete(f"/odoo/connections/{conn_id}").status_code == 404


def test_cannot_delete_connection_in_use():
    conn_id = _connection()
    quest = client.post(
        "/quests",
        json={
            "title": "Sales",
            "metrics": [
                {
                    "label": "Revenue",
                    "target_value": 1000,
                    "source_type": "odoo",
                    "source_odoo": {"connection_id": conn_id, "odoo_model": "sale.order", "odoo_field": "amount_total"},
                }
            ],
        },
    ).json()

    r = client.delete(f"/odoo/connections/{conn_id}")
    assert r.status_code == 409
    assert "Sales › Revenue" in r.json()["detail"]

    client.delete(f"/metrics/{quest['metrics'][0]['id']}")
    assert client.delete(f"/odoo/connections/{conn_id}").status_code == 200
