"""Parser del HTML de resultados de Idealista y exportacion de resultados.

La pagina de resultados envuelve cada anuncio en <article class="item ...">
con un enlace <a class="item-link" title="..."> y el precio en
<span class="item-price" data-price="1.650 €/mes">.
"""

from __future__ import annotations

import csv
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

_PRICE_RE = re.compile(r"(\d[\d.]*(?:,\d+)?)")
_ROOMS_RE = re.compile(r"(\d+)\s*hab", re.I)
_SIZE_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*m(?:²|2)", re.I)
_TENANTS_RE = re.compile(r"(\d+)\s*inquilinos?", re.I)
_RELATIVE_TIME_RE = re.compile(r"^(hace\s+)?\d+\s*(min|minutos?|horas?|d[ií]as?)$|^\d+\s*(min|minutos?|horas?|d[ií]as?)$", re.I)


@dataclass
class Listing:
    """Un anuncio de la pagina de resultados."""

    id: str
    title: str
    price_amount: float | None = None
    price_previous: str | None = None
    rooms: int | None = None
    size_m2: float | None = None
    tenants: int | None = None
    floor: str | None = None
    published: str | None = None
    description: str | None = None
    tags: list[str] = field(default_factory=list)
    province: str | None = None
    city: str | None = None
    neighborhood: str | None = None
    postal_code: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def parse_amount(text: str) -> float | None:
    """'1.650 €/mes' -> 1650.0 ; '950 €' -> 950.0 ; '1.250,50 €' -> 1250.5."""
    if not text:
        return None
    m = _PRICE_RE.search(text)
    if not m:
        return None
    raw = m.group(1)
    raw = raw.replace(".", "").replace(",", ".") if "," in raw else raw.replace(".", "")
    try:
        return float(raw)
    except ValueError:
        return None


def _text(node: Tag | None) -> str | None:
    if node is None:
        return None
    value = " ".join(node.get_text(" ", strip=True).split())
    return value or None


def split_title(title: str) -> tuple[str | None, str | None]:
    """(barrio, ciudad) a partir del titulo del anuncio.

    'Piso en Calle del Corral, La Bordeta, Barcelona' -> ('La Bordeta', 'Barcelona')
    'Piso en Sallent' -> (None, 'Sallent')
    'Piso en Plaza Municipal, 5, Guardiola de Bergueda' -> (None, 'Guardiola de Bergueda')
    """
    parts = [p.strip() for p in title.split(",") if p.strip()]
    if not parts:
        return None, None
    city = parts[-1]
    neighborhood = None
    if len(parts) >= 3 and not parts[-2].replace(" ", "").isdigit():
        neighborhood = parts[-2]
    if len(parts) == 1 and " en " in city:
        city = city.split(" en ", 1)[1].strip()
    return neighborhood, city or None


def fill_location(listings: Iterable["Listing"]) -> None:
    """Completa city/neighborhood (del titulo) y province (del CP) si faltan."""
    from .provincias import province_from_postcode

    for listing in listings:
        if not (listing.city or listing.neighborhood):
            listing.neighborhood, listing.city = split_title(listing.title)
            listing.neighborhood = listing.neighborhood or None
            listing.city = listing.city or None
        if not listing.province and listing.postal_code:
            listing.province = province_from_postcode(listing.postal_code)


def parse_article(article: Tag) -> Listing | None:
    link = article.select_one("a.item-link")
    if link is None:
        return None
    title = (link.get("title") or _text(link) or "").strip()
    if not title:
        return None
    neighborhood, city = split_title(title)

    price_node = article.select_one(".item-price")
    price_text = ""
    if price_node is not None:
        price_text = " ".join((price_node.get("data-price") or _text(price_node) or "").split())

    details = [d for d in (_text(n) for n in article.select(".item-detail-char .item-detail")) if d]
    rooms = size = tenants = floor = published = None
    for d in details:
        low = d.lower()
        if rooms is None and (m := _ROOMS_RE.search(d)):
            rooms = int(m.group(1))
        elif size is None and (m := _SIZE_RE.search(d)):
            size = float(m.group(1).replace(",", "."))
        elif tenants is None and (m := _TENANTS_RE.search(d)):
            tenants = int(m.group(1))
        elif published is None and _RELATIVE_TIME_RE.match(d):
            published = d
        elif floor is None and any(w in low for w in ("planta", "bajo", "ático", "sótano", "entresuelo", "ascensor")):
            floor = d

    return Listing(
        id=(article.get("data-element-id") or "").strip(),
        title=title,
        price_amount=parse_amount(price_text),
        price_previous=_text(article.select_one(".pricedown_price")),
        rooms=rooms,
        size_m2=size,
        tenants=tenants,
        floor=floor,
        published=published,
        description=_text(article.select_one(".item-description")),
        tags=[t for t in (_text(n) for n in article.select(".listing-tags")) if t],
        city=city,
        neighborhood=neighborhood,
    )


def parse_listings(html: str) -> list[Listing]:
    soup = BeautifulSoup(html, "html.parser")
    return [l for a in soup.select("article.item") if (l := parse_article(a)) is not None]


def parse_html(html: str, base_url: str | None = None) -> dict:
    """Resultado completo: metadatos de la pagina + anuncios."""
    soup = BeautifulSoup(html, "html.parser")
    heading_text = _text(soup.select_one("#h1-container__text, h1")) or ""
    total = None
    if m := re.search(r"([\d.]+)\s+(?:casas?|pisos?|viviendas?)", heading_text):
        total = parse_amount(m.group(1))
    next_url = None
    if link := soup.select_one(".pagination li.next a, .pagination a.icon-arrow-right-after"):
        next_url = (link.get("href") or "").strip() or None
        if next_url and base_url:
            next_url = urljoin(base_url, next_url)
    return {
        "heading": heading_text or None,
        "total_results": int(total) if total is not None else None,
        "next_page_url": next_url,
        "listings": [listing.to_dict() for listing in parse_listings(html)],
    }


def parse_detail(html: str) -> dict:
    """Datos de la ficha (/inmueble/<id>/): coordenadas aproximadas y zona.

    Idealista no publica el codigo postal; si las coordenadas del mapa
    (centro de la zona aproximada) y la calle/barrio/distrito/ciudad.
    """
    out = {"lat": None, "lng": None, "street": None, "neighborhood": None, "district": None, "city": None}
    m = re.search(r"staticmap\?[^\"']*?center=(-?[\d.]+)(?:%2C|,)(-?[\d.]+)", html)
    if not m:
        m = re.search(r'influenceCircle:\s*\{\s*"lat":\s*(-?[\d.]+),\s*"lng":\s*(-?[\d.]+)', html)
    if m:
        out["lat"], out["lng"] = float(m.group(1)), float(m.group(2))
    for item in re.findall(r'class="header-map-list">\s*([^<]+?)\s*<', html):
        if item.startswith("Barrio "):
            out["neighborhood"] = item[7:].strip()
        elif item.startswith("Distrito "):
            out["district"] = item[9:].strip()
        elif item.lower().startswith("área de "):
            continue
        elif out["street"] is None:
            out["street"] = item
        else:
            out["city"] = item
    return out


# --------------------------------------------------------------------------- #
# Exportacion
# --------------------------------------------------------------------------- #
CSV_COLUMNS = [
    "id", "title", "price_amount", "price_previous", "rooms", "size_m2",
    "tenants", "floor", "published", "description", "tags",
    "province", "city", "neighborhood", "postal_code",
]


def save_csv(listings: Iterable[Listing], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for listing in listings:
            row = listing.to_dict()
            row["tags"] = " | ".join(row.get("tags") or [])
            writer.writerow({k: ("" if row.get(k) is None else row.get(k)) for k in CSV_COLUMNS})
    return path


def save_json(listings: Iterable[Listing], path: str | Path, meta: dict | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"meta": meta or {}, "listings": [listing.to_dict() for listing in listings]}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def save_any(listings: Iterable[Listing], path: str | Path, meta: dict | None = None) -> Path:
    """CSV por defecto; JSON si la extension es .json."""
    return save_json(listings, path, meta) if str(path).lower().endswith(".json") else save_csv(listings, path)
