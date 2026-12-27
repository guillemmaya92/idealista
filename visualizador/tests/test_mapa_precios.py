import json

import httpx
import pytest

from idealista_viz import app as viz_app
from idealista_viz import mapa_precios as mp

BASE = "https://demo.supabase.co"
KEY = "clave-de-prueba"


def _fila(province="Madrid", city="Madrid", cp="28001", price=1000.0, size=50.0):
    return {"province": province, "city": city, "postal_code": cp,
            "price_amount": price, "size_m2": size}


def test_agregar_por_niveles():
    mun_ids = {
        "Madrid|Madrid": {"id": "28079", "nombre": "Madrid"},
        "Madrid|Getafe": {"id": "28065", "nombre": "Getafe"},
    }
    filas = [
        _fila(price=1200.0, size=60.0),                 # 20 EUR/m2, Madrid capital
        _fila(price=900.0, size=60.0),                  # 15 EUR/m2
        _fila(city="Getafe", cp="28901", price=800.0, size=80.0),   # 10 EUR/m2
        _fila(city="Getafe", cp="28901", price=700.0, size=5.0),    # m2 < 10: sin EUR/m2
        _fila(city="Chapinería", cp="28694", price=600.0, size=50.0),  # no es municipio del mapa
        _fila(province="¿?", city="Nada", cp="00000", price=500.0, size=50.0),  # provincia desconocida
    ]
    datos = mp.agregar(filas, mun_ids)

    ccaa = {x["id"]: x for x in datos["ccaa"]}
    assert list(ccaa) == ["13"]
    assert ccaa["13"]["nombre"] == "Comunidad de Madrid"
    assert ccaa["13"]["n"] == 5 and ccaa["13"]["n_m2"] == 4
    assert ccaa["13"]["eur_m2"] == round((20 + 15 + 10 + 12) / 4, 2)  # 600/50 = 12
    assert ccaa["13"]["precio"] == round((1200 + 900 + 800 + 700 + 600) / 5, 0)

    prov = {x["id"]: x for x in datos["provincias"]}
    assert prov["28"]["ccaa"] == "13" and prov["28"]["nombre"] == "Madrid"
    assert prov["28"]["n"] == 5

    mun = {x["id"]: x for x in datos["municipios"]}
    assert set(mun) == {"28065", "28079"}  # Chapinería no casa con el atlas
    assert mun["28079"]["nombre"] == "Madrid" and mun["28079"]["n"] == 2
    assert mun["28079"]["eur_m2"] == 17.5
    assert mun["28065"]["n"] == 2 and mun["28065"]["n_m2"] == 1 and mun["28065"]["eur_m2"] == 10.0
    assert mun["28065"]["provincia"] == "28" and mun["28065"]["ccaa"] == "13"

    cp = {x["id"]: x for x in datos["cp"]}
    assert set(cp) == {"28001", "28901", "28694"}
    assert cp["28001"]["municipio"] == "28079" and cp["28001"]["n"] == 2
    assert cp["28901"]["municipio"] == "28065" and cp["28901"]["n_m2"] == 1
    assert cp["28694"]["municipio"] is None and cp["28694"]["n"] == 1  # sin municipio en el mapa


def test_agregar_ignora_precios_invalidos_y_cp_no_numerico():
    filas = [
        _fila(price=0), _fila(price=-5), {"province": "Madrid", "city": "Madrid", "postal_code": "2800",
                                          "price_amount": None, "size_m2": 50},
        {"province": "Madrid", "city": "Madrid", "postal_code": "2800A", "price_amount": "1200", "size_m2": None},
    ]
    datos = mp.agregar(filas, {})
    assert datos["ccaa"][0]["n"] == 1 and datos["ccaa"][0]["n_m2"] == 0
    assert datos["ccaa"][0]["eur_m2"] is None
    assert datos["cp"] == []


def test_estadisticas_consulta_supabase_con_tope_de_precio(monkeypatch):
    visto = {}

    class ClienteFalso:
        def select_all(self, campos, params, workers=16):
            visto.update(campos=campos, params=params)
            return [_fila(price=1000.0, size=50.0)]

        def close(self):
            visto["cerrado"] = True

    monkeypatch.setattr(mp, "load_mun_ids", lambda path=mp.MUN_IDS_PATH: {
        "Madrid|Madrid": {"id": "28079", "nombre": "Madrid"},
    })
    datos = mp.estadisticas(client=ClienteFalso())

    assert visto["params"] == {"price_amount": "lt.10000"}
    assert "size_m2" in visto["campos"] and "postal_code" in visto["campos"]
    assert datos["municipios"][0]["id"] == "28079" and datos["municipios"][0]["eur_m2"] == 20.0
    # con cliente inyectado no toca la cache
    assert mp._cache == {}


def _handler_filas(rows):
    def handler(request: httpx.Request) -> httpx.Response:
        if "count=exact" in request.headers.get("prefer", ""):
            return httpx.Response(206, json=[{"id": 1}], headers={"Content-Range": f"0-0/{len(rows)}"})
        return httpx.Response(200, json=rows)

    return handler


def test_estadisticas_con_cliente_http(monkeypatch):
    from idealista_viz.db import Supabase

    monkeypatch.setattr(mp, "load_mun_ids", lambda path=mp.MUN_IDS_PATH: {})
    client = Supabase(url=BASE, key=KEY, transport=httpx.MockTransport(_handler_filas([_fila()])))
    datos = mp.estadisticas(client=client)
    assert datos["ccaa"][0]["n"] == 1


# --------------------------------------------------------------------------- #
# Endpoints y pagina
# --------------------------------------------------------------------------- #
def test_pagina_mapa_y_geo():
    client = viz_app.create_app().test_client()
    resp = client.get("/mapa-precios")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "/api/mapa_precios" in html and "data/mapa_precios.json" in html
    assert "ccaa.json" in html and "provincias.json" in html and "Canarias" in html
    assert "mun-${id}.json" in html and "cp-${id}.json" in html
    assert "d3.zoom()" in html and "d3.geoMercator" in html and "fitExtent" in html
    assert "K_PROV" in html and "K_MUN" in html and "K_CP" in html  # capa de detalle global por zoom
    assert "escalaVisible" in html and "aplicarCapaNivel" in html  # escala de color dinamica por zona visible


def test_endpoint_mapa_precios_y_geo(monkeypatch):
    monkeypatch.setattr(viz_app.mapa_p, "estadisticas", lambda **k: {
        "ccaa": [{"id": "13", "nombre": "Comunidad de Madrid", "n": 1, "n_m2": 1, "eur_m2": 20.0, "precio": 1000.0}],
        "provincias": [], "municipios": [], "cp": [],
    })
    client = viz_app.create_app().test_client()
    resp = client.get("/api/mapa_precios")
    assert resp.status_code == 200
    assert resp.get_json()["ccaa"][0]["id"] == "13"

    geo = client.get("/geo/ccaa.json")
    assert geo.status_code == 200
    assert geo.mimetype == "application/json"
    datos = json.loads(geo.get_data(as_text=True))
    assert datos["type"] == "FeatureCollection" and len(datos["features"]) == 19

    for nombre in ("../app.py", "mun-99.json", "otro.json", "ccaa.js"):
        assert client.get(f"/geo/{nombre}").status_code == 404


def test_geometrias_generadas_presentes():
    geo = mp.GEO_DIR
    assert (geo / "ccaa.json").is_file() and (geo / "provincias.json").is_file()
    assert len(list(geo.glob("mun-*.json"))) == 52
    assert len(list(geo.glob("cp-*.json"))) == 52
    ccaa = json.loads((geo / "ccaa.json").read_text(encoding="utf-8"))
    assert len(ccaa["features"]) == 19
    provincias = json.loads((geo / "provincias.json").read_text(encoding="utf-8"))
    assert len(provincias["features"]) == 52
    cp08 = json.loads((geo / "cp-08.json").read_text(encoding="utf-8"))
    assert "08001" in cp08 and cp08["08001"][0][0][0] > 2
    mun08 = json.loads((geo / "mun-08.json").read_text(encoding="utf-8"))
    assert any(f["id"] == "08019" and f["properties"]["name"] == "Barcelona" for f in mun08["features"])
