from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .fetchers import FetchError, build_fetcher
from .parser import Listing, fill_location, parse_html, save_any
from .provincias import listar, province_from_url, zona_url


def _resolve_url(args: argparse.Namespace) -> str:
    """URL de la busqueda: el argumento `url`, o --provincia/--zona + --operacion."""
    url = getattr(args, "url", None)
    provincia = getattr(args, "provincia", None)
    if url and provincia:
        raise ValueError("indica una URL o --provincia, no las dos")
    if url:
        return url
    if provincia:
        return zona_url(provincia, getattr(args, "operacion", "alquiler"))
    raise ValueError("falta la URL o --provincia (p.ej. --provincia madrid; lista con 'idealista-scraper provincias')")


def _fmt_price(listing) -> str:
    return f"{listing.price_amount:.0f} EUR" if listing.price_amount is not None else "?"


def _province_hint(url: str) -> str | None:
    """Provincia de una URL de busqueda (para la columna province y el geocodificador)."""
    return province_from_url(url)


def _fetcher_name(fetcher) -> str:
    if getattr(fetcher, "name", "?") == "auto":
        return getattr(fetcher.active, "name", "auto")
    return getattr(fetcher, "name", "?")


def cmd_scrape(args: argparse.Namespace) -> int:
    from .crawl import crawl_all, crawl_query

    try:
        url = _resolve_url(args)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    fetcher = build_fetcher(
        args.fetcher,
        proxy=args.proxy,
        headless=args.headless,
        channel=args.channel,
        user_data_dir=args.user_data_dir,
    )
    meta: dict = {"url": url, "pages": [], "slices": [], "fetcher": None, "mode": None}

    def log(msg: str) -> None:
        print(msg, file=sys.stderr)

    pages_arg = str(args.pages).lower()
    try:
        if args.all:
            meta["mode"] = "all (particionado por precio)"
            result = crawl_all(
                fetcher, url, cap=args.cap, delay=args.delay,
                save_html=args.save_html, log=log,
            )
        elif pages_arg in ("all", "todas", "0"):
            meta["mode"] = "todas las paginas de la busqueda"
            result = crawl_query(
                fetcher, url, delay=args.delay, save_html=args.save_html, log=log,
            )
        else:
            meta["mode"] = f"primeras {args.pages} pagina(s)"
            result = crawl_query(
                fetcher, url, delay=args.delay, max_pages=int(pages_arg),
                save_html=args.save_html, log=log,
            )
        listings = result.unique()
        province = _province_hint(url)
        if province:
            for listing in listings:
                if not listing.province:
                    listing.province = province
        meta["cp"] = args.cp or None
        if args.cp == "ficha":
            from .fetchers import looks_like_detail
            from .geocode import enrich_postcodes

            log("[cp ficha] una ficha por anuncio + geocodificacion inversa (lento)")
            stats = enrich_postcodes(
                listings, lambda target: fetcher.fetch(target, expect=looks_like_detail), log=log
            )
            log(
                f"[cp] {stats['ok']} con CP, {stats['sin_cp']} sin CP, "
                f"{stats['sin_coordenadas']} sin coordenadas, {stats['error']} errores"
            )
        elif args.cp:
            from .geocode import enrich_postcodes_zona

            log("[cp barrio] codigo postal por barrio/ciudad del titulo (sin abrir fichas)")
            stats = enrich_postcodes_zona(listings, hint=province, log=log)
            log(f"[cp] {stats['ok']} anuncios con CP, {stats['sin_cp']} sin CP")
        fill_location(listings)  # city/neighborhood del titulo y province del CP si faltan
        meta["fetcher"] = _fetcher_name(fetcher)
    finally:
        if hasattr(fetcher, "close"):
            fetcher.close()

    meta["pages"] = result.pages
    meta["slices"] = result.slices
    meta["count"] = len(listings)
    to_db = args.db or not args.out
    if args.out:
        out = save_any(listings, args.out, meta)
        print(f"Guardados {len(listings)} anuncios en {out}", file=sys.stderr)
    if to_db:
        code = _save_to_db(listings)
        if code:
            return code
    if not args.out:
        for listing in listings[: args.preview]:
            print(f"{_fmt_price(listing):>12} | {listing.title}")

    resumen = (
        f"Resumen: {len(listings)} anuncios unicos | {len(result.pages)} paginas | "
        f"fetcher={meta['fetcher']} | modo={meta['mode']}"
    )
    if result.slices:
        resumen += f" | {len(result.slices)} tramo(s) de precio"
    print(resumen, file=sys.stderr)
    return 0


def _save_to_db(listings: list[Listing]) -> int:
    """Guarda en Supabase; devuelve 0 si va bien o 3 si falla la conexion."""
    from .db import save_listings

    try:
        stats = save_listings(listings)
    except Exception as exc:  # noqa: BLE001 - config ausente, red, RLS, tabla sin crear...
        print(f"ERROR: no se pudo guardar en Supabase: {exc}", file=sys.stderr)
        return 3
    extra = f", {stats['descartados']} descartados" if stats["descartados"] else ""
    print(
        f"Guardados {stats['total']} anuncios en la base de datos "
        f"({stats['nuevos']} nuevos, {stats['actualizados']} actualizados{extra})",
        file=sys.stderr,
    )
    return 0


def cmd_parse(args: argparse.Namespace) -> int:
    html = Path(args.html).read_text(encoding="utf-8", errors="replace")
    result = parse_html(html)
    listings = [Listing(**item) for item in result["listings"]]
    print(f"Titulo: {result['heading']} | total web: {result['total_results']}")
    if args.out:
        out = save_any(listings, args.out, {"source": args.html, "count": len(listings)})
        print(f"Guardados {len(listings)} anuncios en {out}")
    elif args.db:
        from .parser import fill_location

        fill_location(listings)
        code = _save_to_db(listings)
        if code:
            return code
    else:
        for listing in listings:
            print(f"{_fmt_price(listing):>12} | {listing.title}")
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    try:
        url = _resolve_url(args)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    fetcher = build_fetcher(
        args.fetcher, proxy=args.proxy, headless=args.headless,
        channel=args.channel, user_data_dir=args.user_data_dir,
    )
    try:
        html = fetcher.fetch(url)
    except FetchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        if hasattr(fetcher, "close"):
            fetcher.close()
    Path(args.out).write_text(html, encoding="utf-8")
    print(f"HTML guardado en {args.out} ({len(html)} caracteres)")
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    from .web import serve

    serve(host=args.host, port=args.port, open_browser=not args.no_open)
    return 0


def cmd_provincias(args: argparse.Namespace) -> int:
    print(listar())
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="idealista-scraper", description="Scraper de listados de Idealista")
    sub = p.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--fetcher", default="auto", choices=["auto", "direct", "playwright", "microlink"])
    common.add_argument("--proxy", default=None, help="p.ej. http://user:pass@host:port")
    common.add_argument("--headless", action="store_true", help="navegador sin ventana: DataDome suele bloquearlo (evitalo)")
    common.add_argument("--channel", default=None, help="msedge | chrome | brave | (vacio = autodetectar)")
    common.add_argument("--user-data-dir", default=None, help="perfil persistente del navegador")
    common.add_argument("--provincia", "--zona", dest="provincia", default=None, metavar="NOMBRE",
                        help="provincia o zona en vez de URL: madrid, 'a coruna', valencia, lleida, sitges-barcelona...")
    common.add_argument("--operacion", default="alquiler", choices=["alquiler", "venta"],
                        help="tipo de busqueda al usar --provincia (default alquiler)")

    s = sub.add_parser("scrape", parents=[common], help="rastrear una o varias paginas de resultados")
    s.add_argument("url", nargs="?", default=None,
                   help="URL de resultados (o usa --provincia), p.ej. https://www.idealista.com/alquiler-viviendas/barcelona-provincia/")
    s.add_argument("--pages", default="1", help="numero de paginas, o 'all' para todas las de esta busqueda (tope 60)")
    s.add_argument("--all", action="store_true",
                   help="TODOS los resultados de la busqueda, troceando por precio si excede el tope de paginacion")
    s.add_argument("--cap", type=int, default=1800,
                   help="anuncios maximos por busqueda antes de trocear por precio (default 1800 = 60 paginas x 30)")
    s.add_argument("--delay", type=float, default=2.5, help="pausa base entre paginas en segundos")
    s.add_argument("--cp", nargs="?", const="barrio", choices=["barrio", "ficha"], metavar="{barrio,ficha}",
                   help="anade postal_code sin abrir fichas (por barrio/ciudad del titulo, rapido) "
                        "o en modo 'ficha' (abre cada ficha y geocodifica, ~3-5 s/anuncio)")
    s.add_argument("--out", default=None, help="salida .csv o .json (si no se da, guarda en Supabase)")
    s.add_argument("--db", action="store_true",
                   help="guardar en Supabase (por defecto si no hay --out)")
    s.add_argument("--save-html", default=None, help="carpeta donde guardar el HTML de cada pagina")
    s.add_argument("--preview", type=int, default=30, help="cuantos anuncios imprimir si no hay --out")
    s.set_defaults(func=cmd_scrape)

    pa = sub.add_parser("parse", help="extraer anuncios de un HTML guardado")
    pa.add_argument("html")
    pa.add_argument("--out", default=None, help="salida .csv o .json")
    pa.add_argument("--db", action="store_true", help="guardar en Supabase en vez de imprimir")
    pa.set_defaults(func=cmd_parse)

    f = sub.add_parser("fetch", parents=[common], help="descargar el HTML de una URL o provincia")
    f.add_argument("url", nargs="?", default=None)
    f.add_argument("--out", default="page.html")
    f.set_defaults(func=cmd_fetch)

    pv = sub.add_parser("provincias", help="lista las provincias/zonas disponibles")
    pv.set_defaults(func=cmd_provincias)

    w = sub.add_parser("web", help="interfaz web local para lanzar busquedas y ver la base de datos")
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--port", type=int, default=8765)
    w.add_argument("--no-open", action="store_true", help="no abrir el navegador automaticamente")
    w.set_defaults(func=cmd_web)

    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
