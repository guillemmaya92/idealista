from pathlib import Path

from idealista_scraper.crawl import (
    base_price_bounds,
    extract_price_histogram,
    pick_split,
    price_filter_url,
)

P1 = Path(__file__).parent.parent / "data" / "idealista_barcelona_p1.html"
BASE = "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/"


def test_price_filter_url_builds_con_segment():
    assert price_filter_url(BASE, 1000, 1500) == BASE + "con-precio-desde_1000,precio-hasta_1500/"
    assert price_filter_url(BASE, 2100, None) == BASE + "con-precio-desde_2100/"
    assert price_filter_url(BASE, None, 900) == BASE + "con-precio-hasta_900/"
    assert price_filter_url(BASE + "?ordenado-por=precios-asc", 1000, 1500) == (
        BASE + "con-precio-desde_1000,precio-hasta_1500/?ordenado-por=precios-asc"
    )


def test_price_filter_url_merges_existing_filters():
    url = BASE + "con-piscina,precio-hasta_2000/"
    assert price_filter_url(url, 1000, 1500).endswith("/con-piscina,precio-desde_1000,precio-hasta_1500/")
    # una URL que ya viene acotada por precio se reemplaza, no se duplica
    already = BASE + "con-precio-desde_500,precio-hasta_1200/"
    assert price_filter_url(already, 1000, 1500) == BASE + "con-precio-desde_1000,precio-hasta_1500/"


def test_base_price_bounds_reads_existing_filter():
    assert base_price_bounds(BASE) == (None, None)
    assert base_price_bounds(BASE + "con-precio-hasta_1000/") == (None, 1000)
    assert base_price_bounds(BASE + "con-piscina,precio-desde_500,precio-hasta_1200/") == (500, 1200)
    assert base_price_bounds(BASE + "con-precio-desde_2100/?ordenado-por=precios-asc") == (2100, None)


def test_histogram_from_real_html():
    hist = extract_price_histogram(P1.read_text(encoding="utf-8"))
    assert len(hist) > 10
    values = [v for v, _ in hist]
    assert values == sorted(values)
    totals = dict(hist)
    assert totals[500] == 4
    assert totals[2000] == 1621
    assert totals[4000] == 2752
    assert 0 not in totals  # el valor 0 no vale como corte


def test_pick_split_halves_the_search():
    hist = extract_price_histogram(P1.read_text(encoding="utf-8"))
    total = 3398
    mid = pick_split(hist, None, None, total)
    assert mid is not None
    left = dict(hist)[mid]
    assert abs(left - total / 2) < abs(total / 2) * 0.25  # mitades razonablemente parejas
    mid2 = pick_split(hist, 1000, 3000, 1000)
    assert mid2 is not None and 1000 < mid2 < 3000
    assert pick_split([(500, 4), (900, 130)], 900, None, 100) is None  # sin candidato no inventa corte
