import json

import httpx
import pytest

from idealista_viz import app as viz_app
from idealista_viz.precios import SIN_MUNICIPIO, anuncios, condiciones, filtros

BASE = "https://demo.supabase.co"
KEY = "clave-de-prueba"


def _client(handler):
    from idealista_viz.db import Supabase

    return Supabase(url=BASE, key=KEY, transport=httpx.MockTransport(handler))


def _paginado(rows, seen=None):
    """Handler falso de PostgREST: responde al count y a las paginas de select_all."""

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        if "count=exact" in request.headers.get("prefer", ""):
            return httpx.Response(206, json=[{"id": 1}], headers={"Content-Range": f"0-0/{len(rows)}"})
        return httpx.Response(200, json=rows)

    return handler


def _fila(**extra):
    base = {
        "id": 1, "title": "Piso", "price_amount": 1200.0, "rooms": 3, "size_m2": 70.0,
        "province": "Madrid", "city": "Madrid", "neighborhood": "Sol", "postal_code": "28001",
    }
    base.update(extra)
    return base


# --------------------------------------------------------------------------- #
# condiciones() y anuncios()
# --------------------------------------------------------------------------- #
def test_condiciones_solo_precio():
    assert condiciones() == {"price_amount": "lt.10000"}
    assert condiciones(3000) == {"price_amount": "lt.3000"}


def test_condiciones_provincia_ciudad_y_habitaciones():
    assert condiciones(10000, province=" Balears (Illes) ") == {
        "price_amount": "lt.10000", "province": "eq.Balears (Illes)",
    }
    assert condiciones(10000, city="Sevilla")["city"] == "eq.Sevilla"
    assert condiciones(10000, city=SIN_MUNICIPIO)["city"] == "is.null"
    assert condiciones(10000, rooms="2")["rooms"] == "eq.2"
    assert condiciones(10000, rooms=4)["rooms"] == "gte.4"
    assert condiciones(10000, rooms="") == {"price_amount": "lt.10000"}
    assert condiciones(10000, province="", city="") == {"price_amount": "lt.10000"}


def test_anuncios_manda_filtros_a_supabase():
    seen: list[httpx.Request] = []
    rows = [_fila(id=1, city="Sevilla", province="Sevilla"), _fila(id=2, city="Sevilla", province="Sevilla", price_amount=5000.0)]
    client = _client(_paginado(rows, seen))
    result = anuncios(3000, province="Sevilla", city="Sevilla", rooms="3", client=client)

    paginas = [r for r in seen if "count=exact" not in r.headers.get("prefer", "")]
    params = paginas[0].url.params
    assert params["price_amount"] == "lt.3000"
    assert params["province"] == "eq.Sevilla"
    assert params["city"] == "eq.Sevilla"
    assert params["rooms"] == "eq.3"
    # descarta lo que no pasa el tope aunque el servidor lo devolviera
    assert [a["id"] for a in result] == [1]
    assert result[0] == {
        "id": 1, "title": "Piso", "price": 1200.0, "rooms": 3, "size_m2": 70.0,
        "province": "Sevilla", "city": "Sevilla", "neighborhood": "Sol", "postal_code": "28001",
    }


def test_anuncios_sin_filtros_pide_todo_por_debajo_del_tope():
    seen: list[httpx.Request] = []
    client = _client(_paginado([_fila()], seen))
    anuncios(client=client)
    params = [r for r in seen if "count=exact" not in r.headers.get("prefer", "")][0].url.params
    assert params["price_amount"] == "lt.10000"
    assert "province" not in params and "city" not in params and "rooms" not in params


# --------------------------------------------------------------------------- #
# filtros() (selectores de provincia y municipio)
# --------------------------------------------------------------------------- #
def test_filtros_agrupa_y_ordena_por_numero_de_anuncios():
    rows = [
        {"province": "Madrid", "city": "Madrid"},
        {"province": "Madrid", "city": "Madrid"},
        {"province": "Madrid", "city": "Alcalá de Henares"},
        {"province": "Sevilla", "city": "Sevilla"},
        {"province": "Sevilla", "city": "Sevilla"},
        {"province": "Sevilla", "city": None},
        {"province": None, "city": None},
    ]
    seen: list[httpx.Request] = []
    data = filtros(client=_client(_paginado(rows, seen)))

    assert data["total"] == 7
    assert data["provinces"][0] == {"name": "Madrid", "n": 3}
    assert {"name": "Sevilla", "n": 3} in data["provinces"]
    assert {"name": "(sin provincia)", "n": 1} in data["provinces"]
    assert data["cities"][0] == {"name": "Madrid", "province": "Madrid", "n": 2}
    assert {"name": SIN_MUNICIPIO, "province": "Sevilla", "n": 1} in data["cities"]
    assert {"name": SIN_MUNICIPIO, "province": "(sin provincia)", "n": 1} in data["cities"]
    assert len(data["cities"]) == 5
    params = [r for r in seen if "count=exact" not in r.headers.get("prefer", "")][0].url.params
    assert params["select"] == "province,city"
    assert params["price_amount"] == "lt.10000"


# --------------------------------------------------------------------------- #
# Endpoints y pagina
# --------------------------------------------------------------------------- #
def test_api_filtros_devuelve_provincias_y_municipios(monkeypatch):
    monkeypatch.setattr(viz_app, "filtros", lambda: {
        "total": 2,
        "provinces": [{"name": "Madrid", "n": 2}],
        "cities": [{"name": "Madrid", "province": "Madrid", "n": 2}],
    })
    resp = viz_app.create_app().test_client().get("/api/filtros")
    assert resp.status_code == 200
    assert resp.get_json() == {
        "total": 2,
        "provinces": [{"name": "Madrid", "n": 2}],
        "cities": [{"name": "Madrid", "province": "Madrid", "n": 2}],
        "max": 10000,
        "default_max": 3000,
    }


def test_api_anuncios_pasa_los_filtros_de_la_url(monkeypatch):
    capturado = {}

    def falso_anuncios(*, province=None, city=None, rooms=None):
        capturado.update(province=province, city=city, rooms=rooms)
        return [{"id": 1, "price": 900.0, "city": city}]

    monkeypatch.setattr(viz_app, "anuncios", falso_anuncios)
    resp = viz_app.create_app().test_client().get("/api/anuncios?province=Sevilla&city=Sevilla&rooms=4")
    assert resp.status_code == 200
    assert capturado == {"province": "Sevilla", "city": "Sevilla", "rooms": "4"}
    body = resp.get_json()
    assert body["total"] == 1 and body["listings"][0]["city"] == "Sevilla"
    assert body["max"] == 10000 and body["default_max"] == 3000


def test_pagina_grafico_tiene_selector_de_municipios_de_espana():
    client = viz_app.create_app().test_client()
    resp = client.get("/grafico")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert "/api/filtros" in html and "/api/anuncios" in html
    assert 'id="f-province"' in html and 'id="f-city"' in html
    assert "f-city-q" not in html  # sin buscador de texto: solo los desplegables
    assert "f-rooms" not in html   # sin filtro de habitaciones
    assert "f-max" not in html and "f-cheap" not in html  # controles en el propio grafico
    assert "cheap: 700" in html and "d3.drag" in html
    assert "Toda España" in html
    assert 'qs.set("province"' in html and 'qs.set("city"' in html  # filtrado en el servidor
    assert "data/filtros.json" in html and "SUPABASE_ANON" in html   # tambien vale para GitHub Pages
    assert "suavizar" in html and "MAX_BOLAS" in html
    assert "precios_cataluna" not in html


def _cargar_generador():
    import importlib.util
    import pathlib

    ruta = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "generar_web_estatica.py"
    spec = importlib.util.spec_from_file_location("generar_web_estatica", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _sin_supabase(monkeypatch):
    for var in ("SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_URL", "SUPABASE_ANON_KEY"):
        monkeypatch.delenv(var, raising=False)


def test_generar_web_estatica_modo_snapshot(monkeypatch, tmp_path):
    from idealista_viz import mapa_precios, precios

    mod = _cargar_generador()
    _sin_supabase(monkeypatch)
    monkeypatch.setattr(mod, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(precios, "filtros", lambda: {
        "total": 2,
        "provinces": [{"name": "Madrid", "n": 2}],
        "cities": [{"name": "Madrid", "province": "Madrid", "n": 2}],
    })
    monkeypatch.setattr(precios, "anuncios", lambda: [{"id": 1, "price": 900.0, "city": "Madrid"}])
    geo = tmp_path / "geo_origen"
    geo.mkdir()
    (geo / "ccaa.json").write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    monkeypatch.setattr(mapa_precios, "GEO_DIR", geo)
    monkeypatch.setattr(mapa_precios, "estadisticas", lambda **k: {
        "ccaa": [{"id": "13", "nombre": "Comunidad de Madrid", "n": 1}],
        "provincias": [], "municipios": [], "cp": [],
    })

    docs = tmp_path / "docs"
    resumen = mod.generar(docs)

    assert resumen["modo"] == "snapshot"
    assert resumen["provincias"] == 1 and resumen["municipios"] == 1 and resumen["anuncios"] == 1
    assert resumen["geo_ficheros"] == 1
    assert (docs / ".nojekyll").is_file()
    filtros = (docs / "data" / "filtros.json").read_text(encoding="utf-8")
    assert '"default_max":3000' in filtros and '"total":2' in filtros
    assert '"city":"Madrid"' in (docs / "data" / "anuncios.json").read_text(encoding="utf-8")
    mapa = json.loads((docs / "data" / "mapa_precios.json").read_text(encoding="utf-8"))
    assert mapa["ccaa"][0]["id"] == "13"
    assert (docs / "data" / "geo" / "ccaa.json").is_file()
    html = (docs / "index.html").read_text(encoding="utf-8")
    assert 'src="config.js"' not in html and "data/filtros.json" in html
    assert "mapa.html" in html  # enlace al mapa
    mapa_html = (docs / "mapa.html").read_text(encoding="utf-8")
    assert "data/mapa_precios.json" in mapa_html and "d3.geoMercator" in mapa_html
    assert not (docs / "config.js").exists()


def test_generar_web_estatica_modo_supabase(monkeypatch, tmp_path):
    from idealista_viz import mapa_precios, precios

    mod = _cargar_generador()
    monkeypatch.setattr(mod, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("SUPABASE_URL", "https://demo.supabase.co/")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon-de-prueba")
    monkeypatch.setattr(precios, "filtros", lambda: {"total": 0, "provinces": [], "cities": []})
    monkeypatch.setattr(precios, "anuncios", lambda: [])
    monkeypatch.setattr(mapa_precios, "estadisticas", lambda **k: {"ccaa": [], "provincias": [], "municipios": [], "cp": []})

    docs = tmp_path / "docs"
    resumen = mod.generar(docs)

    assert resumen["modo"] == "supabase"
    config = (docs / "config.js").read_text(encoding="utf-8")
    assert 'window.SUPABASE_ANON = {"url":"https://demo.supabase.co","key":"anon-de-prueba"}' in config
    html = (docs / "index.html").read_text(encoding="utf-8")
    assert '<script src="config.js"></script>' in html
    assert html.index('src="config.js"') < html.index("d3@7")  # se carga antes de D3/grafico
