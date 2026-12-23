"""Provincias (zonas) de Idealista: nombre -> slug de URL.

La lista sale del selector de provincias de la propia web de Idealista
(`li.breadcrumb-dropdown-element`, 55 zonas en la captura de
`data/idealista_barcelona_p1.html`) mas la provincia de la busqueda actual
(Barcelona), que ese selector no incluye: 56 en total. Las URLs tienen la
forma ``https://www.idealista.com/<alquiler|venta>-viviendas/<slug>/``.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

PROVINCIAS: list[tuple[str, str]] = [
    ("A Coruña", "a-coruna-provincia"),
    ("Álava", "alava"),
    ("Albacete", "albacete-provincia"),
    ("Alicante", "alicante"),
    ("Almería", "almeria-provincia"),
    ("Andorra", "andorra-provincia"),
    ("Asturias", "asturias"),
    ("Ávila", "avila-provincia"),
    ("Badajoz", "badajoz-provincia"),
    ("Balears (Illes)", "balears-illes"),
    ("Barcelona", "barcelona-provincia"),
    ("Burgos", "burgos-provincia"),
    ("Cáceres", "caceres-provincia"),
    ("Cádiz", "cadiz-provincia"),
    ("Cantabria", "cantabria"),
    ("Castellón", "castellon"),
    ("Cerdanya Francesa", "cerdanya-francesa"),
    ("Ceuta", "ceuta-ceuta"),
    ("Ciudad Real", "ciudad-real-provincia"),
    ("Córdoba", "cordoba-provincia"),
    ("Cuenca", "cuenca-provincia"),
    ("Gibraltar", "gibraltar-gibraltar"),
    ("Girona", "girona-provincia"),
    ("Granada", "granada-provincia"),
    ("Guadalajara", "guadalajara-provincia"),
    ("Guipúzcoa", "guipuzcoa"),
    ("Huelva", "huelva-provincia"),
    ("Huesca", "huesca-provincia"),
    ("Jaén", "jaen-provincia"),
    ("La Rioja", "la-rioja"),
    ("Las Palmas", "las-palmas"),
    ("León", "leon-provincia"),
    ("Lleida", "lleida-provincia"),
    ("Lugo", "lugo-provincia"),
    ("Madrid", "madrid-provincia"),
    ("Málaga", "malaga-provincia"),
    ("Melilla", "melilla-melilla"),
    ("Murcia", "murcia-provincia"),
    ("Navarra", "navarra"),
    ("Ourense", "ourense-provincia"),
    ("País Vasco Francés", "pais-vasco-frances"),
    ("Palencia", "palencia-provincia"),
    ("Pontevedra", "pontevedra-provincia"),
    ("Salamanca", "salamanca-provincia"),
    ("Santa Cruz de Tenerife", "santa-cruz-de-tenerife-provincia"),
    ("Segovia", "segovia-provincia"),
    ("Sevilla", "sevilla-provincia"),
    ("Soria", "soria-provincia"),
    ("Tarragona", "tarragona-provincia"),
    ("Teruel", "teruel-provincia"),
    ("Toledo", "toledo-provincia"),
    ("València", "valencia-provincia"),
    ("Valladolid", "valladolid-provincia"),
    ("Vizcaya", "vizcaya"),
    ("Zamora", "zamora-provincia"),
    ("Zaragoza", "zaragoza-provincia"),
]

# Nombres alternativos usuales (euskera, castellano, catalan...).
ALIASES: dict[str, str] = {
    "bizkaia": "Vizcaya",
    "gipuzkoa": "Guipúzcoa",
    "araba": "Álava",
    "baleares": "Balears (Illes)",
    "illes balears": "Balears (Illes)",
    "islas baleares": "Balears (Illes)",
    "la coruna": "A Coruña",
    "coruna": "A Coruña",
    "lerida": "Lleida",
    "gerona": "Girona",
    "valencia": "València",
    "castellon de la plana": "Castellón",
    "rioja": "La Rioja",
    "euskadi": "Vizcaya",
}


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("(", " ").replace(")", " ")
    return " ".join(text.split())


_INDEX: dict[str, tuple[str, str]] = {}
for _name, _slug in PROVINCIAS:
    _INDEX[_norm(_name)] = (_name, _slug)
    _INDEX[_norm(_slug)] = (_name, _slug)
    _INDEX[_norm(_name) + " provincia"] = (_name, _slug)
_index_aliases = {_norm(k): v for k, v in ALIASES.items()}
_NAMES = {_name: _slug for _name, _slug in PROVINCIAS}


def find_provincia(query: str) -> tuple[str, str] | None:
    """(nombre, slug) de la provincia, o None si no se reconoce."""
    key = _norm(query)
    if key in _INDEX:
        return _INDEX[key]
    alias = _index_aliases.get(key)
    if alias and alias in _NAMES:
        return alias, _NAMES[alias]
    # "A Coruña provincia", "Madrid prov"...
    for suffix in (" provincia", " prov"):
        if key.endswith(suffix) and (key[: -len(suffix)] in _INDEX):
            return _INDEX[key[: -len(suffix)]]
    # coincidencia unica por palabra (p.ej. "coruña" -> A Coruña)
    matches = [pair for norm_name, pair in _INDEX.items() if key in norm_name.split()]
    unique = {pair for pair in matches}
    if len(unique) == 1:
        return next(iter(unique))
    return None


def suggest_provincias(query: str, n: int = 3) -> list[str]:
    names = [_norm(name) for name, _ in PROVINCIAS]
    close = difflib.get_close_matches(_norm(query), names, n=n, cutoff=0.7)
    by_norm = {_norm(name): name for name, _ in PROVINCIAS}
    return [by_norm[c] for c in close]


def zona_url(zona: str, operacion: str = "alquiler") -> str:
    """URL de resultados para una provincia (nombre o slug) o para cualquier zona.

    Acepta el nombre ('Madrid', 'A Coruña', 'valencia'), el slug de una provincia
    ('madrid-provincia') o el slug de cualquier zona de Idealista con guiones
    ('sitges-barcelona', 'barcelona/eixample').
    """
    query = zona.strip()
    found = find_provincia(query)
    if found:
        slug = found[1]
    elif "/" in query or "-" in query:
        slug = query.strip("/").lower()
        if not re.fullmatch(r"[a-z0-9\-/]+", slug):
            raise ValueError(f"zona no valida: {zona!r}")
    else:
        sugerencias = suggest_provincias(query)
        extra = f" (quizas: {', '.join(sugerencias)})" if sugerencias else ""
        raise ValueError(f"provincia desconocida: {zona!r}{extra}. Usa 'idealista-scraper provincias' para ver la lista")
    if not re.fullmatch(r"[a-z0-9\-/]+", slug):
        raise ValueError(f"zona no valida: {zona!r}")
    prefijo = "venta" if operacion.lower().startswith("venta") else "alquiler"
    return f"https://www.idealista.com/{prefijo}-viviendas/{slug}/"


# Prefijo de codigo postal (2 digitos) -> provincia.
CP_PREFIX_TO_PROVINCE: dict[str, str] = {
    "01": "Álava", "02": "Albacete", "03": "Alicante", "04": "Almería", "05": "Ávila",
    "06": "Badajoz", "07": "Balears (Illes)", "08": "Barcelona", "09": "Burgos",
    "10": "Cáceres", "11": "Cádiz", "12": "Castellón", "13": "Ciudad Real", "14": "Córdoba",
    "15": "A Coruña", "16": "Cuenca", "17": "Girona", "18": "Granada", "19": "Guadalajara",
    "20": "Guipúzcoa", "21": "Huelva", "22": "Huesca", "23": "Jaén", "24": "León",
    "25": "Lleida", "26": "La Rioja", "27": "Lugo", "28": "Madrid", "29": "Málaga",
    "30": "Murcia", "31": "Navarra", "32": "Ourense", "33": "Asturias", "34": "Palencia",
    "35": "Las Palmas", "36": "Pontevedra", "37": "Salamanca", "38": "Santa Cruz de Tenerife",
    "39": "Cantabria", "40": "Segovia", "41": "Sevilla", "42": "Soria", "43": "Tarragona",
    "44": "Teruel", "45": "Toledo", "46": "València", "47": "Valladolid", "48": "Vizcaya",
    "49": "Zamora", "50": "Zaragoza", "51": "Ceuta", "52": "Melilla",
}


def province_from_postcode(postal_code: str | None) -> str | None:
    """Provincia a partir del CP ('08014' -> 'Barcelona', 'AD500' -> 'Andorra')."""
    if not postal_code:
        return None
    code = postal_code.strip().upper()
    if code.startswith("AD"):
        return "Andorra"
    if code.startswith("GX"):
        return "Gibraltar"
    return CP_PREFIX_TO_PROVINCE.get(code[:2])


def province_from_url(url: str) -> str | None:
    """Provincia de una URL de busqueda de Idealista.

    Acepta el slug de la provincia ('barcelona-provincia'), la ciudad
    ('barcelona' en '/alquiler-viviendas/barcelona/eixample/') y el slug de
    municipio ('sitges-barcelona' -> sufijo 'barcelona').
    """
    m = re.search(
        r"/(?:alquiler-viviendas|venta-viviendas|alquiler-vacacional)/([^/?#]+)(?:/([^/?#]+))?", url
    )
    if not m:
        return None
    zona = m.group(1).lower()
    found = find_provincia(zona)
    if found:
        return found[0]
    if "-" in zona:
        found = find_provincia(zona.rsplit("-", 1)[1])
        if found:
            return found[0]
    return None


def listar() -> str:
    """Tabla de provincias para la CLI."""
    width = max(len(name) for name, _ in PROVINCIAS)
    return "\n".join(f"{name:<{width}}  {slug}" for name, slug in PROVINCIAS)
