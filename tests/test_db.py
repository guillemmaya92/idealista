import json

import httpx
import pytest

from idealista_scraper import db
from idealista_scraper.db import (
    TABLE,
    DbError,
    Supabase,
    listing_row,
    load_dotenv,
    save_listings,
    settings,
)
from idealista_scraper.parser import Listing

BASE = "https://demo.supabase.co"
KEY = "clave-de-prueba"


def _client(handler):
    return Supabase(url=BASE, key=KEY, transport=httpx.MockTransport(handler))


def _listing(**kw):
    data = dict(
        id="109124462", title="Piso en Calle del Corral, La Bordeta, Barcelona",
        price_amount=1650.0, price_previous="1.950 €", rooms=2, size_m2=81.0, tenants=3,
        floor="4ª planta exterior con ascensor", published="1 hora", description="desc",
        tags=["Alquiler de temporada"], province="Barcelona", city="Barcelona",
        neighborhood="La Bordeta", postal_code="08014",
    )
    data.update(kw)
    return Listing(**data)


# --------------------------------------------------------------------------- #
# Configuracion
# --------------------------------------------------------------------------- #
def test_settings_sin_entorno_falla(monkeypatch):
    monkeypatch.setattr(db, "_dotenv_loaded", True)
    for var in ("SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_TABLE", "SUPABASE_SERVICE_KEY",
                "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_ANON_KEY", "NEXT_PUBLIC_SUPABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(DbError) as exc:
        settings()
    assert "SUPABASE_URL" in str(exc.value) and ".env" in str(exc.value)


def test_settings_lee_entorno(monkeypatch):
    monkeypatch.setattr(db, "_dotenv_loaded", True)
    monkeypatch.setenv("SUPABASE_URL", BASE + "/")
    monkeypatch.setenv("SUPABASE_KEY", KEY)
    monkeypatch.delenv("SUPABASE_TABLE", raising=False)
    assert settings() == (BASE, KEY, TABLE)


def test_settings_tabla_personalizada(monkeypatch):
    monkeypatch.setattr(db, "_dotenv_loaded", True)
    monkeypatch.setenv("SUPABASE_TABLE", "pisos")
    assert settings(url=BASE, key=KEY)[2] == "pisos"


def test_load_dotenv_parsea_sin_pisar_entorno(tmp_path, monkeypatch):
    import os

    env = tmp_path / ".env"
    env.write_text(
        "\ufeff# comentario\nSUPABASE_URL=https://x.supabase.co\n"
        "SUPABASE_KEY=\"clave entre comillas\"\nexport SUPABASE_TABLE='pisos'\n"
        "VACIA=\nLINEA_RARA\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(db, "_dotenv_loaded", False)
    monkeypatch.setenv("SUPABASE_URL", "https://ya-existe.supabase.co")
    for var in ("SUPABASE_KEY", "SUPABASE_TABLE", "VACIA"):
        monkeypatch.delenv(var, raising=False)
    load_dotenv(env)
    assert os.environ["SUPABASE_URL"] == "https://ya-existe.supabase.co"  # no se pisa
    assert os.environ["SUPABASE_KEY"] == "clave entre comillas"
    assert os.environ["SUPABASE_TABLE"] == "pisos"
    # load_dotenv escribe directo en os.environ (monkeypatch no lo revierte): limpiar a mano
    for var in ("SUPABASE_KEY", "SUPABASE_TABLE", "VACIA"):
        os.environ.pop(var, None)


# --------------------------------------------------------------------------- #
# Filas
# --------------------------------------------------------------------------- #
def test_listing_row_columnas_y_tipos():
    row = listing_row(_listing(), updated_at="2026-12-22T10:00:00Z")
    assert set(row) == set(db.COLUMNS) | {"updated_at"}
    assert row["id"] == 109124462 and isinstance(row["id"], int)
    assert row["price_amount"] == 1650.0 and row["rooms"] == 2 and row["size_m2"] == 81.0
    assert row["tenants"] == 3 and row["tags"] == "Alquiler de temporada"
    assert row["neighborhood"] == "La Bordeta" and row["postal_code"] == "08014"
    assert row["updated_at"] == "2026-12-22T10:00:00Z"


def test_listing_row_descarta_id_no_numerico():
    assert listing_row(Listing(id="abc", title="x")) is None
    assert listing_row(Listing(id="", title="x")) is None
    assert listing_row(Listing(id=" 12 ", title="x"))["id"] == 12


def test_listing_row_vacios_a_null():
    row = listing_row(Listing(id="1", title="", tags=[], postal_code="", floor=""))
    assert row["title"] == ""
    assert row["tags"] is None and row["postal_code"] is None and row["floor"] is None
    assert row["updated_at"]  # se rellena siempre


def test_listing_row_no_trunca_titulo_largo():
    row = listing_row(_listing(title="T" * 800))
    assert len(row["title"]) == 800  # columna text en Supabase


# --------------------------------------------------------------------------- #
# Upsert
# --------------------------------------------------------------------------- #
def test_save_listings_upsert_y_recuento():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=[{"id": 2}])
        return httpx.Response(201, text="")

    listings = [
        _listing(id="1"),
        _listing(id="2", title="Ya estaba"),
        _listing(id="3"),
        Listing(id="no-num", title="descartado"),
    ]
    stats = save_listings(listings, client=_client(handler))

    assert stats == {"total": 3, "nuevos": 2, "actualizados": 1, "descartados": 1}
    gets = [c for c in calls if c.method == "GET"]
    posts = [c for c in calls if c.method == "POST"]
    assert len(gets) == 1 and len(posts) == 1

    get, post = gets[0], posts[0]
    assert get.url.path == f"/rest/v1/{TABLE}"
    assert get.url.params["select"] == "id"
    assert get.url.params["id"] == "in.(1,2,3)"

    assert post.url.params["on_conflict"] == "id"
    assert "resolution=merge-duplicates" in post.headers["prefer"]
    assert post.headers["apikey"] == KEY
    assert post.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(post.content)
    assert [row["id"] for row in body] == [1, 2, 3]
    assert [row["title"] for row in body][1] == "Ya estaba"
    assert len({row["updated_at"] for row in body}) == 1  # misma marca para el lote


def test_upsert_trocea_en_lotes():
    posts: list[list] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posts.append(json.loads(request.content))
            return httpx.Response(201, text="")
        return httpx.Response(200, json=[])

    client = _client(handler)
    rows = [{"id": i, "title": "x", "updated_at": "2026-01-01T00:00:00Z"} for i in range(5)]
    assert client.upsert(rows, batch_size=2) == 5
    assert [len(p) for p in posts] == [2, 2, 1]


def test_save_listings_vacio_no_hace_peticiones():
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("no deberia llamar a la API")

    stats = save_listings([], client=_client(handler))
    assert stats == {"total": 0, "nuevos": 0, "actualizados": 0, "descartados": 0}


def test_delete_filtra_por_ids():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(204)

    _client(handler).delete([7, 8])
    assert calls[0].method == "DELETE"
    assert calls[0].url.params["id"] == "in.(7,8)"


# --------------------------------------------------------------------------- #
# Errores de la API
# --------------------------------------------------------------------------- #
def test_error_rls_sugiere_service_role():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": 'new row violates row-level security policy'})

    with pytest.raises(DbError) as exc:
        _client(handler).count()
    assert "401" in str(exc.value) and "service_role" in str(exc.value)


def test_error_tabla_inexistente_sugiere_schema_sql():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"code": "42P01", "message": 'relation "public.listings" does not exist'})

    with pytest.raises(DbError) as exc:
        _client(handler).count()
    assert "schema.sql" in str(exc.value)


def test_error_de_red_es_dberror():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("sin red", request=request)

    with pytest.raises(DbError) as exc:
        _client(handler).count()
    assert "conectar" in str(exc.value)


# --------------------------------------------------------------------------- #
# Lectura
# --------------------------------------------------------------------------- #
def test_count_usa_content_range():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "count=exact" in request.headers["prefer"]
        return httpx.Response(206, json=[{"id": 1}], headers={"Content-Range": "0-0/3398"})

    assert _client(handler).count() == 3398


def test_count_tabla_vacia():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[], headers={"Content-Range": "*/0"})

    assert _client(handler).count() == 0


def test_stats_resumen():
    totals = iter([3398, 3397, 3200])

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        if params.get("select") == "updated_at":
            return httpx.Response(200, json=[{"updated_at": "2026-12-22T11:47:00.123456+00:00"}])
        value = next(totals)
        assert "count=exact" in request.headers["prefer"]
        return httpx.Response(206, json=[{"id": 1}], headers={"Content-Range": f"0-0/{value}"})

    stats = _client(handler).stats()
    assert stats == {"total": 3398, "con_cp": 3397, "con_barrio": 3200, "actualizado": "2026-12-22 11:47"}


def test_top_cities_ordena_y_limita():
    rows = [{"city": c} for c in ["Barcelona"] * 3 + ["Badalona"] * 2 + ["Sitges"]] + [{"city": None}]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["select"] == "city"
        return httpx.Response(200, json=rows)

    assert _client(handler).top_cities(2) == [
        {"city": "Barcelona", "n": 3},
        {"city": "Badalona", "n": 2},
    ]


def test_recent_listings_mapea_y_filtra():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[{
            "id": 109124462, "title": "Piso", "price_amount": 1650.0, "province": "Barcelona",
            "city": "Barcelona", "neighborhood": "La Bordeta", "postal_code": "08014",
            "updated_at": "2026-12-22T11:47:00+00:00",
        }])

    rows = _client(handler).recent(40, q="Bordeta,(x)")
    params = seen[0].url.params
    assert params["order"] == "updated_at.desc,id.desc" and params["limit"] == "40"
    assert params["or"] == (
        "(title.ilike.*Bordetax*,city.ilike.*Bordetax*,neighborhood.ilike.*Bordetax*,postal_code.ilike.*Bordetax*)"
    )
    assert rows == [{
        "id": 109124462, "title": "Piso", "price_amount": 1650.0, "province": "Barcelona",
        "city": "Barcelona", "neighborhood": "La Bordeta", "postal_code": "08014",
        "updated_at": "2026-12-22 11:47",
    }]


def test_recent_sin_filtro_no_manda_or():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[])

    assert _client(handler).recent(10) == []
    assert "or" not in seen[0].url.params


def test_select_pagina_con_limit_y_offset():
    pages = [[{"id": 1}, {"id": 2}], [{"id": 3}, {"id": 4}], [{"id": 5}]]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=pages[len(seen) - 1])

    rows = _client(handler)._select("id", page_size=2)
    assert [row["id"] for row in rows] == [1, 2, 3, 4, 5]
    assert [r.url.params.get("offset") for r in seen] == ["0", "2", "4"]


def test_postcode_prices_agrega_por_cp():
    data = [
        {"postal_code": "08014", "price_amount": 1000.0, "size_m2": 50.0, "city": "Barcelona"},
        {"postal_code": "08014", "price_amount": 1500.0, "size_m2": 75.0, "city": "Barcelona"},
        {"postal_code": "17001", "price_amount": 800.0, "size_m2": 0.0, "city": "Girona"},
        {"postal_code": "28001", "price_amount": 2000.0, "size_m2": 60.0, "city": "Madrid"},
        {"postal_code": "08014", "price_amount": None, "size_m2": None, "city": None},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["postal_code"] == "not.is.null"
        return httpx.Response(200, json=data)

    result = _client(handler).postcode_prices(("08", "17"))
    assert result == [
        {"cp": "08014", "n": 3, "avg_price": 1250.0, "avg_m2": 20.0, "city": "Barcelona"},
        {"cp": "17001", "n": 1, "avg_price": 800.0, "avg_m2": None, "city": "Girona"},
    ]


# --------------------------------------------------------------------------- #
# Integracion real (solo si hay .env / variables de Supabase)
# --------------------------------------------------------------------------- #
def test_supabase_integracion():
    """Upsert real contra Supabase; borra la fila de prueba al terminar."""
    try:
        client = Supabase()
    except DbError as exc:
        pytest.skip(f"sin configuracion de Supabase: {exc}")
    try:
        try:
            before = client.count()
        except DbError as exc:
            pytest.skip(f"sin conexion a Supabase: {exc}")
        listing = Listing(id="999999999", title="PRUEBA integracion", price_amount=123.45)
        stats = save_listings([listing], client=client)
        assert stats["total"] == 1
        assert client.count() == before + 1
        row = client._request(
            "GET", params={"select": "title,price_amount", "id": "eq.999999999"}
        ).json()[0]
        assert row["title"] == "PRUEBA integracion" and float(row["price_amount"]) == 123.45
    finally:
        try:
            client.delete([999999999])
        except DbError:
            pass
        client.close()
