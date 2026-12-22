import json
from pathlib import Path

import pytest

from idealista_scraper.cli import _province_hint, build_parser
from idealista_scraper.fetchers import FetchError, looks_blocked, looks_like_detail, looks_like_results
from idealista_scraper.geocode import (
    enrich_postcodes,
    enrich_postcodes_zona,
    geocode_zone,
    reverse_postcode,
    split_title,
)
from idealista_scraper.parser import parse_detail

DATA = Path(__file__).parent.parent / "data"
DETAIL_1 = DATA / "idealista_detalle_109124462.html"
DETAIL_2 = DATA / "idealista_detalle_103914472.html"


def test_parse_detail_coordenadas_y_zona():
    d = parse_detail(DETAIL_1.read_text(encoding="utf-8"))
    assert d["lat"] == pytest.approx(41.37054, abs=1e-4)
    assert d["lng"] == pytest.approx(2.142369, abs=1e-4)
    assert d["street"] == "Calle del Corral"
    assert d["neighborhood"] == "La Bordeta"
    assert d["district"] == "Sants-Montjuïc"
    assert d["city"] == "Barcelona"


def test_parse_detail_segunda_ficha():
    d = parse_detail(DETAIL_2.read_text(encoding="utf-8"))
    assert d["lat"] == pytest.approx(41.405545, abs=1e-5)
    assert d["lng"] == pytest.approx(2.178550, abs=1e-5)
    assert d["neighborhood"] == "La Sagrada Família"
    assert d["district"] == "Eixample"
    assert d["city"] == "Barcelona"


def test_detector_de_ficha():
    html = DETAIL_1.read_text(encoding="utf-8")
    assert looks_like_detail(html)
    assert not looks_like_results(html)
    assert not looks_blocked(html)  # "captcha" aparece en la ficha (formularios), no es un muro


def test_reverse_postcode_cartociudad_y_cache(tmp_path):
    calls = []

    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        calls.append((url, params))
        return {"postalCode": "08014"}

    cache = tmp_path / "cp.json"
    assert reverse_postcode(41.37054, 2.142369, cache_path=cache, http_get=fake_get) == "08014"
    assert len(calls) == 1 and "cartociudad" in calls[0][0]
    # misma rejilla de ~100 m: sale de cache sin llamar
    assert reverse_postcode(41.3709, 2.1424, cache_path=cache, http_get=fake_get) == "08014"
    assert len(calls) == 1
    assert json.loads(cache.read_text(encoding="utf-8"))["41.371,2.142"] == "08014"


def test_reverse_postcode_fallback_photon(tmp_path):
    calls = []

    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        calls.append(url)
        if "cartociudad" in url:
            return {}  # sin postalCode
        return {"features": [{"properties": {"postcode": "AD500"}}]}

    cp = reverse_postcode(42.5, 1.52, cache_path=tmp_path / "c.json", http_get=fake_get)
    assert cp == "AD500"
    assert len(calls) == 2


def test_reverse_postcode_sin_resultado_se_cachea_vacio(tmp_path):
    calls = []

    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        calls.append(url)
        return None

    cache = tmp_path / "c.json"
    assert reverse_postcode(1.0, 2.0, cache_path=cache, http_get=fake_get) is None
    assert reverse_postcode(1.0, 2.0, cache_path=cache, http_get=fake_get) is None
    assert len(calls) == 2  # una vez por fuente; el vacio tambien se cachea


class FakeListing:
    def __init__(self, id_):
        self.id = id_
        self.postal_code = None


def test_enrich_postcodes(tmp_path):
    listings = [FakeListing("109124462"), FakeListing("103914472"), FakeListing(""), FakeListing("roto"), FakeListing("sin-mapa")]
    html1 = DETAIL_1.read_text(encoding="utf-8")
    html2 = DETAIL_2.read_text(encoding="utf-8")

    def fetch_html(url):
        if url.endswith("109124462/"):
            return html1
        if url.endswith("103914472/"):
            return html2
        if url.endswith("roto/"):
            raise FetchError("muro anti-bot")
        if url.endswith("sin-mapa/"):
            return "<html><body>ficha sin mapa</body></html>"
        raise AssertionError(url)

    def reverse(lat, lng, cache_path=None):
        return "08014" if lat < 41.39 else "08013"

    stats = enrich_postcodes(listings, fetch_html, log=lambda m: None, reverse=reverse, cache_path=tmp_path / "c.json")
    assert listings[0].postal_code == "08014"
    assert listings[1].postal_code == "08013"
    assert listings[2].postal_code is None  # sin id: se salta
    assert listings[3].postal_code is None  # error de red/bloqueo: se cuenta y se sigue
    assert listings[4].postal_code is None  # ficha sin coordenadas
    assert stats == {"total": 4, "ok": 2, "sin_cp": 0, "sin_coordenadas": 1, "error": 1}


def test_enrich_no_repite_anuncios_con_cp(tmp_path):
    listing = FakeListing("109124462")
    listing.postal_code = "08001"
    stats = enrich_postcodes([listing], lambda url: (_ for _ in ()).throw(AssertionError(url)), log=lambda m: None,
                             reverse=lambda *a, **k: "x", cache_path=tmp_path / "c.json")
    assert stats["total"] == 0 and listing.postal_code == "08001"


@pytest.mark.parametrize(
    "title, esperado",
    [
        ("Piso en Calle del Corral, La Bordeta, Barcelona", ("La Bordeta", "Barcelona")),
        ("Piso en Sallent", (None, "Sallent")),
        ("Piso en Plaza Municipal, 5, Guardiola de Berguedà", (None, "Guardiola de Berguedà")),
        ("Estudio en Avenida de Canaletes, 55, Caneletes-Turonet, Cerdanyola del Vallès", ("Caneletes-Turonet", "Cerdanyola del Vallès")),
        ("Casa o chalet independiente en Calle del Bosc, Sarrià, Barcelona", ("Sarrià", "Barcelona")),
    ],
)
def test_split_title(title, esperado):
    assert split_title(title) == esperado


def test_geocode_zone_prefiere_la_misma_ciudad(tmp_path):
    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        if "photon" in url:
            return {"features": [
                {"properties": {"city": "Badalona", "postcode": "08911"}},
                {"properties": {"city": "Barcelona", "postcode": "08004"}},
            ]}
        return []

    assert geocode_zone("La Bordeta", "Barcelona", cache_path=tmp_path / "z.json", http_get=fake_get) == "08004"


def test_geocode_zone_fallback_cartociudad_y_cache(tmp_path):
    calls = []

    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        calls.append((url, params["q"]))
        if "photon" in url:
            return {"features": [{"properties": {"city": "Barcelona"}}]}  # sin CP
        return [{"muni": "Sallent", "postalCode": "08650"}]

    cache = tmp_path / "z.json"
    assert geocode_zone(None, "Sallent", hint="Barcelona", cache_path=cache, http_get=fake_get) == "08650"
    assert calls[0][1] == "Sallent, Barcelona"  # la provincia desambigua
    assert len(calls) == 1  # CartoCiudad resuelve a la primera, sin tocar Photon
    assert geocode_zone(None, "Sallent", hint="Barcelona", cache_path=cache, http_get=fake_get) == "08650"
    assert len(calls) == 1  # de cache


def test_geocode_zone_rechaza_cp_de_otra_ciudad(tmp_path):
    """Un barrio raro no debe heredar el CP de una calle homonima de otra provincia."""

    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        if "cartociudad" in url:
            return [{"muni": "Bagà", "postalCode": None}, {"muni": "l'Alcora", "postalCode": "12110"}]
        return {"features": []}

    assert geocode_zone("Bagà", "Bagà", hint="Barcelona", cache_path=tmp_path / "z.json", http_get=fake_get) is None


def test_geocode_zone_normaliza_varios_cp(tmp_path):
    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        if "cartociudad" in url:
            return [{"muni": "Barcelona", "postalCode": "08022 08023"}]
        return []

    assert geocode_zone("Sant Gervasi", "Barcelona", hint="Barcelona", cache_path=tmp_path / "z.json", http_get=fake_get) == "08022"


def test_geocode_zone_fallback_solo_ciudad(tmp_path):
    """Si el barrio no se encuentra, se reintenta con la ciudad a secas."""
    seen = []

    def fake_get(url, params, min_interval=1.0, timeout=25.0):
        q = params["q"]
        seen.append(q)
        if "photon" in url:
            if q == "Manresa, Barcelona":
                return {"features": [{"properties": {"city": "Manresa", "postcode": "08241"}}]}
            return {"features": []}
        return []

    assert geocode_zone("Escodines", "Manresa", hint="Barcelona", cache_path=tmp_path / "z.json", http_get=fake_get) == "08241"
    assert seen[0] == "Escodines, Manresa, Barcelona"
    assert "Manresa, Barcelona" in seen  # reintento solo con la ciudad


def test_enrich_postcodes_zona_agrupa_por_zona(tmp_path):
    class L:
        def __init__(self, title):
            self.title = title
            self.postal_code = None

    listings = [
        L("Piso en Calle A, La Bordeta, Barcelona"),
        L("Piso en Calle B, La Bordeta, Barcelona"),
        L("Piso en Sallent"),
        L("Piso en Calle C, El Raval, Barcelona"),
    ]
    calls = []

    def fake_geocode(barrio, ciudad, hint=None, cache_path=None):
        calls.append((barrio, ciudad, hint))
        return {"La Bordeta": "08004", "El Raval": "08001", None: "08650"}[barrio]

    stats = enrich_postcodes_zona(listings, hint="Barcelona", log=lambda m: None, geocode=fake_geocode,
                                  cache_path=tmp_path / "z.json")
    assert [l.postal_code for l in listings] == ["08004", "08004", "08650", "08001"]
    assert len(calls) == 3  # La Bordeta se geocodifica una sola vez para los dos anuncios
    assert stats == {"total": 4, "ok": 4, "sin_cp": 0}


def test_cli_modos_cp_y_pista_provincia():
    parser = build_parser()
    assert parser.parse_args(["scrape", "--cp"]).cp == "barrio"
    assert parser.parse_args(["scrape", "--cp", "barrio"]).cp == "barrio"
    assert parser.parse_args(["scrape", "--cp", "ficha"]).cp == "ficha"
    assert parser.parse_args(["scrape"]).cp is None
    assert _province_hint("https://www.idealista.com/alquiler-viviendas/barcelona-provincia/") == "Barcelona"
    assert _province_hint("https://www.idealista.com/alquiler-viviendas/barcelona-provincia/con-precio-hasta_600/") == "Barcelona"
    assert _province_hint("https://www.idealista.com/alquiler-viviendas/sitges-barcelona/") == "Barcelona"
