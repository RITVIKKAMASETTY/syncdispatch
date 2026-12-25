"""Company setup (stores, store formats, catalogue) and the decision API running on it."""
import importlib

import pytest
from fastapi.testclient import TestClient

client: TestClient


@pytest.fixture(autouse=True)
def _api(tmp_path, monkeypatch):
    """A throwaway database, so tests never add workspaces or runs to the real one."""
    global client
    monkeypatch.setenv("HS_DB", str(tmp_path / "t.db"))
    import hs.db
    importlib.reload(hs.db)
    import hs.workspace_api
    hs.workspace_api._hits.clear()
    import hs.api
    importlib.reload(hs.api)
    client = TestClient(hs.api.app)


CATALOG = ([{"sku": f"MLK{i}", "name": f"Milk {i}", "category": "Dairy", "price": 30 + i, "popularity": 10 - i} for i in range(6)]
           + [{"sku": f"CHP{i}", "name": f"Chips {i}", "category": "Snacks", "price": 20, "popularity": 2} for i in range(4)]
           + [{"sku": f"SOP{i}", "name": f"Soap {i}", "category": "Home care", "price": 45, "popularity": 1} for i in range(3)])
COMPACT = {"id": "compact", "name": "Compact", "aisles": 4, "bays": 10, "aisle_gap": 2.5, "bay_gap": 1.5, "pack": "centre"}
STORES = [{"name": "Koramangala 5th Block", "lat": 12.9352, "lng": 77.6245, "pickers": 2, "riders": 6, "layout": "compact"},
          {"name": "Indiranagar 100ft", "lat": 12.9719, "lng": 77.6380, "pickers": 3, "riders": 0}]


def make(template="blank"):
    r = client.post("/api/v1/workspaces", json={"name": "Acme Quick", "template": template})
    assert r.status_code == 201, r.text
    d = r.json()
    return d["id"], {"Authorization": f"Bearer {d['key']}"}, d


def setup(ws_id, auth, **over):
    body = {"name": "Acme Quick", "stores": STORES, "catalog": CATALOG,
            "layouts": [COMPACT, {"id": "big", "name": "Big", "aisles": 8, "bays": 12}], **over}
    return client.put(f"/api/v1/workspaces/{ws_id}", json=body, headers=auth)


def test_key_is_required_and_only_its_hash_is_stored():
    ws_id, auth, d = make()
    assert d["key"].startswith(f"hsk_{ws_id}_")
    assert client.get(f"/api/v1/workspaces/{ws_id}").status_code == 401
    assert client.get(f"/api/v1/workspaces/{ws_id}", headers={"X-Workspace-Key": d["key"] + "x"}).status_code == 403
    assert client.get(f"/api/v1/workspaces/{ws_id}", headers=auth).status_code == 200
    assert client.get("/api/v1/workspaces/ws_nope", headers=auth).status_code == 404
    from hs import db
    row = db.load_workspace(ws_id)
    assert d["key"] not in str(row) and len(row["keyHash"]) == 64
    new = client.post(f"/api/v1/workspaces/{ws_id}/key", headers=auth).json()["key"]
    assert client.get(f"/api/v1/workspaces/{ws_id}", headers=auth).status_code == 403
    assert client.get(f"/api/v1/workspaces/{ws_id}", headers={"Authorization": f"Bearer {new}"}).status_code == 200


def test_blank_setup_is_not_ready_until_stores_are_added():
    ws_id, auth, d = make()
    ok = {c["id"]: c["ok"] for c in d["checks"]}
    assert not ok["stores"] and ok["catalog"]
    r = client.post("/api/v1/decide", headers=auth, json={"items": [{"sku": "FV01", "qty": 1}], "lat": 12.97, "lng": 77.6})
    assert r.status_code == 409 and "store" in r.json()["detail"].lower()


def test_save_normalises_ids_formats_and_places_every_product():
    ws_id, auth, _ = make()
    r = setup(ws_id, auth)
    assert r.status_code == 200, r.text
    d = r.json()
    stores = d["workspace"]["stores"]
    assert [s["id"] for s in stores] == ["S1", "S2"]
    assert [s["layout"] for s in stores] == ["compact", "compact"]      # missing format -> the first one
    assert all(c["ok"] for c in d["checks"]), d["checks"]
    place = d["placement"]["compact"]
    assert set(place) == {p["sku"] for p in CATALOG}
    assert all(1 <= a <= 4 and 0 <= b < 10 for a, b in place.values())
    # duplicate skus are refused, nothing is saved
    bad = setup(ws_id, auth, catalog=CATALOG + [CATALOG[0]])
    assert bad.status_code == 422 and "duplicate" in bad.json()["detail"]


def test_store_outside_road_data_is_flagged_and_refused_by_decide():
    ws_id, auth, _ = make()
    d = setup(ws_id, auth, stores=STORES + [{"name": "Andheri", "lat": 19.12, "lng": 72.85}]).json()
    area = next(c for c in d["checks"] if c["id"] == "area")
    assert not area["ok"] and "Andheri" in area["detail"]
    r = client.post("/api/v1/decide", headers=auth, json={"items": [{"sku": "MLK0", "qty": 1}], "lat": 12.94, "lng": 77.62})
    assert r.status_code == 409


def test_layout_preview_walks_are_measured_on_that_floor():
    r = client.post("/api/v1/layouts/preview", json={"layout": COMPACT, "catalog": CATALOG,
                                                     "items": [{"sku": "SOP2", "qty": 1}, {"sku": "MLK0", "qty": 1},
                                                               {"sku": "CHP3", "qty": 2}, {"sku": "MLK5", "qty": 1}]})
    assert r.status_code == 200, r.text
    d = r.json()
    hs, lo = d["walks"]["hyperspeed"], d["walks"]["listOrder"]
    assert hs["walk_m"] <= lo["walk_m"]
    assert lo["sequence"] == ["SOP2", "MLK0", "CHP3", "MLK5"] and sorted(hs["sequence"]) == sorted(lo["sequence"])
    assert d["pack"] == [6.25, 0.0] and len(d["placement"]) == len(CATALOG)
    assert hs["path"][0] == [6.25, 0.0] and hs["path"][-1] == [6.25, 0.0]


def test_decide_runs_on_the_companys_stores_layout_and_catalogue():
    ws_id, auth, _ = make()
    assert setup(ws_id, auth).status_code == 200
    order = {"order_id": "ACME-1", "items": [{"sku": "MLK0", "qty": 1}, {"sku": "CHP1", "qty": 1}, {"sku": "SOP0", "qty": 1}],
             "lat": 12.9365, "lng": 77.6260, "city": "rush"}
    r = client.post("/api/v1/decide", headers=auth, json=order)
    assert r.status_code == 200, r.text
    d = r.json()
    dec = d["decisions"]
    assert d["workspace"]["id"] == ws_id
    assert dec["store"]["id"] in {"S1", "S2"} and dec["store"]["name"] in {s["name"] for s in STORES}
    assert dec["picking"]["storeFormat"] == "Compact"
    assert sorted(dec["picking"]["skus"]) == ["CHP1", "MLK0", "SOP0"]
    assert dec["rider"]["id"] and dec["eta"]["minutes"] > 0
    # an item the company does not sell
    r = client.post("/api/v1/decide", headers=auth, json={**order, "items": [{"sku": "FV01", "qty": 1}]})
    assert r.status_code == 422
    # the demo city is untouched afterwards
    demo = client.post("/api/v1/decide", json={"items": [{"sku": "FV01", "qty": 1}], "lat": 12.9756, "lng": 77.6066, "city": "quiet"})
    assert demo.status_code == 200 and demo.json()["workspace"] is None
    assert demo.json()["decisions"]["store"]["id"] in {"S1", "S2", "S3"}
    assert len(client.get("/api/catalog").json()["stores"]) == 3


def test_demo_template_matches_the_demo_city():
    ws_id, auth, d = make("demo")
    assert [s["id"] for s in d["workspace"]["stores"]] == ["S1", "S2", "S3"]
    assert all(c["ok"] for c in d["checks"]), d["checks"]
    from hs.world import PRODUCTS
    assert all(d["placement"]["standard"][p["sku"]] == [p["aisle"], p["slot"]] for p in PRODUCTS)
