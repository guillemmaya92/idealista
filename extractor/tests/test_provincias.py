import pytest

from idealista_scraper.cli import _resolve_url, build_parser
from idealista_scraper.provincias import (
    PROVINCIAS,
    find_provincia,
    listar,
    province_from_postcode,
    province_from_url,
    suggest_provincias,
    zona_url,
)


def test_hay_56_provincias_sin_slugs_repetidos():
    assert len(PROVINCIAS) == 56
    slugs = [slug for _, slug in PROVINCIAS]
    assert len(set(slugs)) == 56


@pytest.mark.parametrize(
    "query, esperado",
    [
        ("madrid", "madrid-provincia"),
        ("Madrid", "madrid-provincia"),
        ("MADRID", "madrid-provincia"),
        ("madrid-provincia", "madrid-provincia"),
        ("Madrid provincia", "madrid-provincia"),
        ("barcelona", "barcelona-provincia"),
        ("Barcelona", "barcelona-provincia"),
        ("a coruña", "a-coruna-provincia"),
        ("A CORUNA", "a-coruna-provincia"),
        ("la coruña", "a-coruna-provincia"),
        ("coruña", "a-coruna-provincia"),
        ("valencia", "valencia-provincia"),
        ("València", "valencia-provincia"),
        ("baleares", "balears-illes"),
        ("Illes Balears", "balears-illes"),
        ("bizkaia", "vizcaya"),
        ("gipuzkoa", "guipuzcoa"),
        ("lerida", "lleida-provincia"),
        ("lleida", "lleida-provincia"),
        ("ciudad real", "ciudad-real-provincia"),
        ("las palmas", "las-palmas"),
        ("santa cruz de tenerife", "santa-cruz-de-tenerife-provincia"),
    ],
)
def test_find_provincia(query, esperado):
    found = find_provincia(query)
    assert found is not None
    assert found[1] == esperado


def test_find_provincia_desconocida():
    assert find_provincia("narnia") is None
    assert find_provincia("") is None


def test_sugerencias():
    assert "Madrid" in suggest_provincias("madri")
    assert "Sevilla" in suggest_provincias("sevila")
    assert suggest_provincias("narnia") == []


def test_zona_url_provincias_y_venta():
    assert zona_url("madrid") == "https://www.idealista.com/alquiler-viviendas/madrid-provincia/"
    assert zona_url("A Coruña") == "https://www.idealista.com/alquiler-viviendas/a-coruna-provincia/"
    assert zona_url("madrid", "venta") == "https://www.idealista.com/venta-viviendas/madrid-provincia/"


def test_zona_url_acepta_slugs_de_zona():
    assert zona_url("sitges-barcelona") == "https://www.idealista.com/alquiler-viviendas/sitges-barcelona/"
    assert zona_url("barcelona/eixample") == "https://www.idealista.com/alquiler-viviendas/barcelona/eixample/"


def test_zona_url_rechaza_desconocida_o_invalida():
    with pytest.raises(ValueError, match="provincia desconocida"):
        zona_url("narnia")
    with pytest.raises(ValueError):
        zona_url("madrid;rm -rf")


def test_listar_incluye_nombre_y_slug():
    tabla = listar()
    assert "Madrid" in tabla and "madrid-provincia" in tabla
    assert len(tabla.splitlines()) == 56


def test_province_from_postcode():
    assert province_from_postcode("08014") == "Barcelona"
    assert province_from_postcode("28001") == "Madrid"
    assert province_from_postcode("41001") == "Sevilla"
    assert province_from_postcode("46001") == "València"
    assert province_from_postcode("AD500") == "Andorra"
    assert province_from_postcode("GX11 1AA") == "Gibraltar"
    assert province_from_postcode(None) is None
    assert province_from_postcode("99999") is None


def test_province_from_url():
    assert province_from_url("https://www.idealista.com/alquiler-viviendas/barcelona-provincia/") == "Barcelona"
    assert province_from_url("https://www.idealista.com/alquiler-viviendas/sitges-barcelona/") == "Barcelona"
    assert province_from_url("https://www.idealista.com/alquiler-viviendas/barcelona/eixample/") == "Barcelona"
    assert province_from_url("https://www.idealista.com/venta-viviendas/madrid-provincia/") == "Madrid"
    assert province_from_url("https://www.idealista.com/alquiler-vacacional/barcelona-provincia/") == "Barcelona"
    assert province_from_url("https://www.idealista.com/alquiler-viviendas/barcelona-provincia/con-precio-hasta_600/") == "Barcelona"
    assert province_from_url("https://example.com/foo/") is None


def test_resolve_url_desde_cli():
    parser = build_parser()

    args = parser.parse_args(["scrape", "--provincia", "madrid", "--pages", "1"])
    assert _resolve_url(args) == "https://www.idealista.com/alquiler-viviendas/madrid-provincia/"

    args = parser.parse_args(["scrape", "--zona", "sitges-barcelona", "--operacion", "venta"])
    assert _resolve_url(args) == "https://www.idealista.com/venta-viviendas/sitges-barcelona/"

    args = parser.parse_args(["scrape", "https://www.idealista.com/alquiler-viviendas/sevilla-provincia/"])
    assert _resolve_url(args).endswith("/alquiler-viviendas/sevilla-provincia/")

    with pytest.raises(ValueError, match="no las dos"):
        _resolve_url(parser.parse_args(["scrape", "https://x/", "--provincia", "madrid"]))

    with pytest.raises(ValueError, match="falta la URL o --provincia"):
        _resolve_url(parser.parse_args(["scrape"]))
