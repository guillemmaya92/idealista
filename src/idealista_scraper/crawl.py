"""Recorrido completo de resultados de Idealista.

Idealista corta la paginacion en 60 paginas (60 x 30 = 1800 anuncios) y
devuelve la pagina 1 si se pide ``pagina-61.htm``. Para sacar TODOS los
resultados de una busqueda grande hay que trocearla con filtros de precio
(``con-precio-desde_X,precio-hasta_Y``), que van en un unico segmento ``con-``
y se pueden encadenar recursivamente.

La primera pagina de cada trozo trae un histograma JSON de precios con
totales acumulados (bloque ``"blockId":"price"``); con el se elige el corte
que parte el trozo por la mitad. Si la URL ya trae filtro de precio ese
histograma viene a ``null`` y el corte se calcula con el minimo y el maximo
reales del tramo.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from .fetchers import FetchError, polite_sleep
from .parser import Listing, parse_html

# 60 paginas x 30 anuncios por pagina.
PAGINATION_CAP = 1800

_PRICE_TOKENS = ("precio-desde", "precio-hasta")


# --------------------------------------------------------------------------- #
# URLs con filtro de precio
# --------------------------------------------------------------------------- #
def price_filter_url(base_url: str, price_from: int | None = None, price_to: int | None = None) -> str:
    """URL de la misma busqueda acotada por precio.

    Los filtros de Idealista van en un unico segmento ``con-`` con tokens
    separados por comas: ``.../barcelona-provincia/con-precio-desde_1000,precio-hasta_1500/``.
    Si la URL ya trae filtros (``con-piscina``, ``con-precio-hasta_2000``...)
    se conservan los que no son de precio.
    """
    parts = urlparse(base_url)
    segs = [s for s in parts.path.split("/") if s]
    tokens: list[str] = []
    if segs and segs[-1].startswith("con-"):
        tokens = [t for t in segs.pop()[4:].split(",") if t]
        tokens = [t for t in tokens if not t.startswith(_PRICE_TOKENS)]
    if price_from is not None:
        tokens.append(f"precio-desde_{int(price_from)}")
    if price_to is not None:
        tokens.append(f"precio-hasta_{int(price_to)}")
    if tokens:
        segs.append("con-" + ",".join(tokens))
    return urlunparse(parts._replace(path="/" + "/".join(segs) + "/"))


def base_price_bounds(url: str) -> tuple[int | None, int | None]:
    """Rango de precio que ya trae la URL de partida (si trae filtro de precio).

    Si el usuario pide ``.../con-precio-hasta_1000/`` con ``--all`` hay que
    trocear DENTRO de ese limite, no reemplazarlo por la busqueda entera.
    """
    segs = [s for s in urlparse(url).path.split("/") if s]
    price_from = price_to = None
    if segs and segs[-1].startswith("con-"):
        for token in segs[-1][4:].split(","):
            if token.startswith("precio-desde_"):
                price_from = int(token.split("_", 1)[1])
            elif token.startswith("precio-hasta_"):
                price_to = int(token.split("_", 1)[1])
    return price_from, price_to


def _query_url(url: str, **params: str) -> str:
    parts = urlparse(url)
    query = dict(parse_qsl(parts.query))
    query.update(params)
    return urlunparse(parts._replace(query=urlencode(query)))


def _slice_price_bounds(fetcher, base_url: str, price_from: int | None, price_to: int | None) -> tuple[float, float] | None:
    """Min y max precio reales del tramo ordenando asc/desc (sin histograma)."""
    prices: list[float] = []
    for order in ("precios-asc", "precios-desc"):
        url = _query_url(price_filter_url(base_url, price_from, price_to), **{"ordenado-por": order})
        try:
            html = fetcher.fetch(url)
        except FetchError:
            return None
        parsed = parse_html(html, base_url=url)
        values = [v for item in parsed["listings"] if (v := item["price_amount"]) is not None]
        if not values:
            return None
        prices.append(min(values) if order == "precios-asc" else max(values))
    return prices[0], prices[1]


# --------------------------------------------------------------------------- #
# Histograma de precios de la propia pagina
# --------------------------------------------------------------------------- #
def extract_price_histogram(html: str) -> list[tuple[int, int]]:
    """[(precio_max, total_acumulado_hasta_ese_precio), ...] ordenado.

    Sale del bloque JSON de filtros que Idealista incrusta en la pagina
    (``"blockId":"price"`` → primer filtro ``price`` → ``options``).
    """
    i = html.find('"blockId":"price"')
    if i < 0:
        return []
    j = html.find('"options":[', i)
    if j < 0:
        return []
    start = j + len('"options":')
    depth = 0
    k = start
    while k < len(html):
        ch = html[k]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                break
        k += 1
    try:
        options = json.loads(html[start : k + 1])
    except (ValueError, IndexError):
        return []
    best: dict[int, int] = {}
    for opt in options:
        try:
            value, total = int(opt["value"]), int(opt["total"])
        except (KeyError, TypeError, ValueError):
            continue
        if value > 0:  # el valor 0 trae el total global y no sirve como corte
            best[value] = max(best.get(value, 0), total)
    return sorted(best.items())


def pick_split(
    histogram: list[tuple[int, int]],
    price_from: int | None,
    price_to: int | None,
    total: int,
) -> int | None:
    """Precio de corte que deja mitades parecidas (None si no hay candidato)."""
    lo = price_from or 0
    cum = dict(histogram)
    cum_lo = max((c for v, c in histogram if v <= lo), default=0)
    target = total / 2
    candidates = [v for v in cum if lo < v and (price_to is None or v < price_to)]
    if not candidates:
        return None
    return min(candidates, key=lambda v: abs((cum[v] - cum_lo) - target))


# --------------------------------------------------------------------------- #
# Rastreo
# --------------------------------------------------------------------------- #
@dataclass
class CrawlResult:
    listings: list[Listing] = field(default_factory=list)
    pages: list[dict] = field(default_factory=list)
    slices: list[dict] = field(default_factory=list)

    def unique(self) -> list[Listing]:
        seen: set[str] = set()
        out: list[Listing] = []
        for listing in self.listings:
            key = listing.id or listing.title
            if key in seen:
                continue
            seen.add(key)
            out.append(listing)
        return out


def _save_html(save_dir: str | Path | None, name: str, html: str) -> None:
    if not save_dir:
        return
    directory = Path(save_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / f"{name.replace(' ', '_')}.html").write_text(html, encoding="utf-8")


def crawl_query(
    fetcher,
    url: str,
    *,
    delay: float = 2.5,
    max_pages: int | None = None,
    save_html: str | Path | None = None,
    result: CrawlResult | None = None,
    label: str = "",
    log=print,
    first_html: str | None = None,
) -> CrawlResult:
    """Recorre una busqueda siguiendo el enlace "Siguiente".

    ``first_html`` reutiliza una primera pagina ya descargada (la particion por
    precio necesita leerla antes de decidir si trocea).
    """
    crawl = result or CrawlResult()
    prefix = f"{label} " if label else ""
    current: str | None = url
    html = first_html
    page_no = 0
    while current and (max_pages is None or page_no < max_pages):
        if html is None:
            if page_no > 0:
                polite_sleep(delay, delay * 1.8)
            try:
                html = fetcher.fetch(current)
            except FetchError as exc:
                log(f"{prefix}ERROR: {exc}")
                break
        page_no += 1
        parsed = parse_html(html, base_url=current)
        listings = [Listing(**item) for item in parsed["listings"]]
        crawl.listings.extend(listings)
        crawl.pages.append(
            {"page": page_no, "url": current, "count": len(listings), "total_results": parsed["total_results"]}
        )
        if save_html:
            _save_html(save_html, f"{label or 'page'}_{page_no:03d}", html)
        log(f"{prefix}[pagina {page_no}] {len(listings)} anuncios | total busqueda: {parsed['total_results']}")
        html = None  # la siguiente pagina, si toca, se descarga
        if not listings:
            break
        next_url = parsed.get("next_page_url")
        if not next_url or (max_pages is not None and page_no >= max_pages):
            break
        current = next_url
    return crawl


def crawl_all(
    fetcher,
    base_url: str,
    *,
    cap: int = PAGINATION_CAP,
    delay: float = 2.5,
    max_depth: int = 5,
    save_html: str | Path | None = None,
    log=print,
) -> CrawlResult:
    """Todos los resultados de una busqueda, troceando por precio si excede el tope.

    ``cap`` es el maximo de anuncios que se pueden recorrer de una busqueda
    (Idealista corta a 60 paginas = 1800). Si la busqueda tiene mas, se parte
    en tramos de precio recursivamente hasta que cada tramo entra en el tope.
    """
    result = CrawlResult()

    def crawl_slice(price_from: int | None, price_to: int | None, depth: int) -> None:
        url = base_url if price_from is None and price_to is None else price_filter_url(base_url, price_from, price_to)
        lo, hi = price_from or 0, price_to if price_to is not None else float("inf")
        label = f"[{lo:g}-{hi:g}]"
        try:
            html = fetcher.fetch(url)
        except FetchError as exc:
            log(f"{label} ERROR: {exc}")
            return
        total = parse_html(html, base_url=url)["total_results"] or 0

        if total > cap and depth < max_depth:
            histogram = extract_price_histogram(html)
            mid = pick_split(histogram, price_from, price_to, total) if histogram else None
            if mid is None:
                bounds = _slice_price_bounds(fetcher, base_url, price_from, price_to)
                if bounds and bounds[1] - bounds[0] >= 2:
                    mid = int((bounds[0] + bounds[1]) // 2)
                    log(f"{label} sin histograma utilizable; corte en {mid} EUR (precios {bounds[0]:g}-{bounds[1]:g})")
            if mid is not None and (price_from is None or mid > price_from) and (price_to is None or mid < price_to):
                log(f"{label} {total} anuncios > tope {cap}: se parte por {mid} EUR")
                result.slices.append({"from": price_from, "to": price_to, "total": total, "split_at": mid, "depth": depth})
                crawl_slice(price_from, mid, depth + 1)
                crawl_slice(mid, price_to, depth + 1)
                return
            log(f"{label} AVISO: {total} anuncios sin corte posible; se recorre hasta el tope")

        result.slices.append({"from": price_from, "to": price_to, "total": total, "split_at": None, "depth": depth})
        crawl_query(
            fetcher, url, delay=delay,
            max_pages=None if total <= cap else cap // 30,
            save_html=save_html, result=result, label=label, log=log, first_html=html,
        )

    crawl_slice(*base_price_bounds(base_url), 0)
    return result
