import httpx
import pytest

from idealista_viz import db
from idealista_viz.db import TABLE, DbError, Supabase, settings

BASE = "https://demo.supabase.co"
KEY = "clave-de-prueba"


def _client(handler):
    return Supabase(url=BASE, key=KEY, transport=httpx.MockTransport(handler))


# --------------------------------------------------------------------------- #
# Configuracion
# --------------------------------------------------------------------------- #
def _limpiar_entorno(monkeypatch):
    monkeypatch.setattr(db, "_dotenv_loaded", True)
    for var in ("SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_TABLE", "SUPABASE_SERVICE_KEY",
                "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_ANON_KEY", "NEXT_PUBLIC_SUPABASE_URL"):
        monkeypatch.delenv(var, raising=False)


def test_settings_sin_entorno_falla(monkeypatch):
    _limpiar_entorno(monkeypatch)
    with pytest.raises(DbError) as exc:
        settings()
    assert "SUPABASE_URL" in str(exc.value) and ".env" in str(exc.value)


def test_settings_prefiere_la_clave_anon(monkeypatch):
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("SUPABASE_URL", BASE + "/")
    monkeypatch.setenv("SUPABASE_KEY", "service-role")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    assert settings() == (BASE, "anon", TABLE)


def test_settings_usa_supabase_key_si_no_hay_anon(monkeypatch):
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("SUPABASE_URL", BASE)
    monkeypatch.setenv("SUPABASE_KEY", KEY)
    assert settings() == (BASE, KEY, TABLE)


def test_settings_tabla_personalizada(monkeypatch):
    _limpiar_entorno(monkeypatch)
    monkeypatch.setenv("SUPABASE_TABLE", "pisos")
    assert settings(url=BASE, key=KEY)[2] == "pisos"


def test_load_dotenv_parsea_sin_pisar_entorno(tmp_path, monkeypatch):
    import os

    env = tmp_path / ".env"
    env.write_text(
        "\ufeff# comentario\nSUPABASE_URL=https://x.supabase.co\n"
        "SUPABASE_ANON_KEY=\"clave entre comillas\"\nexport SUPABASE_TABLE='pisos'\n"
        "VACIA=\nLINEA_RARA\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(db, "_dotenv_loaded", False)
    monkeypatch.setenv("SUPABASE_URL", "https://ya-existe.supabase.co")
    for var in ("SUPABASE_ANON_KEY", "SUPABASE_TABLE", "VACIA"):
        monkeypatch.delenv(var, raising=False)
    db.load_dotenv(env)
    assert os.environ["SUPABASE_URL"] == "https://ya-existe.supabase.co"  # no se pisa
    assert os.environ["SUPABASE_ANON_KEY"] == "clave entre comillas"
    assert os.environ["SUPABASE_TABLE"] == "pisos"
    # load_dotenv escribe directo en os.environ (monkeypatch no lo revierte): limpiar a mano
    for var in ("SUPABASE_ANON_KEY", "SUPABASE_TABLE", "VACIA"):
        os.environ.pop(var, None)


# --------------------------------------------------------------------------- #
# Errores de la API
# --------------------------------------------------------------------------- #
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


def test_cliente_solo_lee():
    """El visualizador no expone ninguna operacion de escritura."""
    assert not any(hasattr(Supabase, name) for name in ("upsert", "delete", "insert"))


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

    rows = _client(handler).select("id", page_size=2)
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
