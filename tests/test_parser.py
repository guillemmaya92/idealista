from pathlib import Path

from idealista_scraper.fetchers import looks_blocked, looks_like_results
from idealista_scraper.parser import CSV_COLUMNS, Listing, parse_amount, parse_html, parse_listings, save_csv

DATA = Path(__file__).parent.parent / "data"
P1 = DATA / "idealista_barcelona_p1.html"
BASE = "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/"

CAMPOS = [
    "id", "title", "price_amount", "price_previous", "rooms", "size_m2",
    "tenants", "floor", "published", "description", "tags",
    "province", "city", "neighborhood", "postal_code",
]


def test_parse_amount():
    assert parse_amount("1.650 €/mes") == 1650.0
    assert parse_amount("950 €/mes") == 950.0
    assert parse_amount("1.250,50 €") == 1250.5
    assert parse_amount("3.400 casas y pisos en alquiler") == 3400.0
    assert parse_amount("A consultar") is None
    assert parse_amount("") is None


def test_parse_listings_from_real_html():
    listings = parse_listings(P1.read_text(encoding="utf-8"))
    assert len(listings) == 30
    first = listings[0]
    assert first.id == "109124462"
    assert first.title.startswith("Piso en Calle del Corral")
    assert first.price_amount == 1650.0
    assert first.rooms == 2
    assert first.size_m2 == 81.0
    assert first.price_previous == "1.950 €"
    assert first.published == "1 hora"
    assert "Alquiler de temporada" in first.tags
    assert first.city == "Barcelona"
    assert first.neighborhood == "La Bordeta"
    assert first.province is None  # se rellena con la provincia de la busqueda o del CP
    assert all(listing.title for listing in listings)


def test_fill_location_completa_ciudad_barrio_y_provincia():
    from idealista_scraper.parser import Listing, fill_location

    a = Listing(id="1", title="Piso en Calle X, La Bordeta, Barcelona", postal_code="08004")
    b = Listing(id="2", title="Piso en Sallent", postal_code="08650")
    c = Listing(id="3", title="Piso en Calle Y, El Raval, Barcelona", province="Barcelona")
    a.city = a.neighborhood = None
    fill_location([a, b, c])
    assert (a.neighborhood, a.city, a.province) == ("La Bordeta", "Barcelona", "Barcelona")
    assert (b.neighborhood, b.city, b.province) == (None, "Sallent", "Barcelona")
    assert (c.neighborhood, c.city, c.province) == ("El Raval", "Barcelona", "Barcelona")


def test_solo_los_campos_pedidos():
    assert CSV_COLUMNS == CAMPOS
    assert list(Listing.__dataclass_fields__) == CAMPOS
    listing = parse_listings(P1.read_text(encoding="utf-8"))[0]
    assert set(listing.to_dict()) == set(CAMPOS)


def test_csv_tiene_esas_columnas(tmp_path):
    listings = parse_listings(P1.read_text(encoding="utf-8"))[:3]
    out = save_csv(listings, tmp_path / "x.csv")
    header = out.read_text(encoding="utf-8-sig").splitlines()[0]
    assert header.split(",") == CAMPOS


def test_parse_html_heading_total_and_next():
    result = parse_html(P1.read_text(encoding="utf-8"))
    assert result["total_results"] == 3400
    assert "Barcelona provincia" in result["heading"]
    assert len(result["listings"]) == 30
    assert result["next_page_url"] == "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/pagina-2.htm"


def test_next_page_relative_href_resolved():
    html = (
        '<html><body><div class="pagination"><li class="next">'
        '<a href="/alquiler-viviendas/barcelona-provincia/pagina-2.htm">Siguiente</a>'
        "</li></div></body></html>"
    )
    assert parse_html(html, base_url=BASE)["next_page_url"] == (
        "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/pagina-2.htm"
    )


def test_total_singular_en_el_titulo():
    html = '<html><body><span id="h1-container__text">1 casa o piso en alquiler en Sitges, Barcelona</span></body></html>'
    assert parse_html(html)["total_results"] == 1


def test_block_detection():
    assert looks_blocked("<html><title>Just a moment...</title></html>")
    assert looks_blocked("<body>Acceso denegado. Tu acceso ha sido bloqueado</body>")
    assert not looks_blocked('<article class="item "><a class="item-link" href="#"></a></article>')
    assert looks_like_results('<article class="item "><a class="item-link" href="#"></a></article>')
