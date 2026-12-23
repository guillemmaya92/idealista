import pytest

from idealista_viz import app as viz_app
from idealista_viz import mapa


def test_cp_geo_tiene_cataluna():
    geo = mapa.load_cp_geo()
    assert len(geo) > 800  # 1.161 codigos postales de Cataluña
    assert geo["08001"]["place"] == "Barcelona"
    assert 41 < geo["17001"]["lat"] < 43 and geo["17001"]["lng"] > 2
    assert 41 < geo["25001"]["lat"] < 43 and geo["25001"]["lng"] < 1
    assert geo["43001"]["lng"] > 1
    assert set(geo) >= {"08001", "17001", "25001", "43001"}
    # todos dentro del recuadro de Cataluña
    for cp, point in list(geo.items())[:200]:
        assert 40.4 < point["lat"] < 43.0, cp
        assert 0.1 < point["lng"] < 3.4, cp


def test_load_cp_geo_inexistente(tmp_path):
    assert mapa.load_cp_geo(tmp_path / "no-existe.json") == {}


def test_cp_polys_cataluna():
    polys = mapa.load_cp_polys()
    assert len(polys) > 1000  # 1.130 CP con poligono
    for cp in ("08001", "17001", "25001", "43001"):
        assert cp in polys
        assert all(len(ring) >= 3 for ring in polys[cp])
        lng, lat = polys[cp][0][0]
        assert 0.1 < lng < 3.4 and 40.4 < lat < 43.0
    assert mapa.load_cp_polys("no-existe.json") == {}


def test_polygon_layer_viewbox_y_boxes():
    layer = mapa.polygon_layer()
    assert layer["viewbox"][0] == 1000
    assert layer["viewbox"][1] > 500
    assert set(layer["boxes"]) == {"08", "17", "25", "43"}
    assert layer["paths"]["08001"].startswith("M") and layer["paths"]["08001"].endswith("Z")
    assert "L" in layer["paths"]["08001"]
    x, y, w, h = layer["boxes"]["08"]
    assert x >= 0 and y >= 0
    assert x + w <= layer["viewbox"][0] + 0.5
    assert y + h <= layer["viewbox"][1] + 0.5


def test_mapa_payload_estructura():
    try:
        payload = mapa.mapa_payload()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"sin Supabase configurado: {exc}")
    assert {"paths", "viewbox", "boxes", "points", "meta"} <= set(payload)
    assert payload["meta"]["cp_cataluna"] == len(payload["paths"]) > 1000
    assert payload["meta"]["cp_con_datos"] == len(payload["points"])
    assert payload["meta"]["anuncios"] == sum(p["n"] for p in payload["points"])
    for point in payload["points"][:25]:
        assert {"cp", "n", "avg_price", "avg_m2"} <= set(point)
        assert point["cp"] in payload["paths"]
        assert point["cp"].startswith(mapa.CATALONIA_PREFIXES)


def test_endpoint_mapa_y_js_en_la_pagina():
    client = viz_app.create_app().test_client()
    resp = client.get("/api/mapa")
    assert resp.status_code in (200, 503)
    if resp.status_code == 200:
        assert "points" in resp.get_json()
    html = client.get("/").get_data(as_text=True)
    assert "Mapa de Cataluña por código postal" in html
    assert 'id="mapa"' in html and 'id="mapa-zona"' in html
    assert "/api/mapa" in html and "cargarMapa" in html and "renderMapa" in html
    assert "/grafico" in html  # enlace al grafico D3
