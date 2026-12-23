"""Carga de TODA España en Supabase: una busqueda completa (--all) por provincia.

    uv run python scripts/carga_espana.py --lista          # solo muestra lo que haria
    uv run python scripts/carga_espana.py                  # alquiler, las 52 provincias
    uv run python scripts/carga_espana.py --operacion venta
    uv run python scripts/carga_espana.py --solo Madrid Sevilla
    uv run python scripts/carga_espana.py --saltar Girona Lleida Barcelona Tarragona

Por cada provincia lanza ``idealista-scraper scrape --provincia X --all --cp``: todas las
paginas (troceando por precio si pasa de 1800 anuncios), codigo postal por barrio/ciudad y
upsert por id en public.listings.

- Reanuda: al terminar cada provincia anota en ``logs/carga_espana.estado.json``; si se corta
  (Ctrl+C, bloqueo, apagado) basta con relanzar el mismo comando y salta las ya hechas.
  ``--desde-cero`` ignora ese estado (y lo sobrescribe: despues solo constan las provincias de
  este pase). Para recargar una provincia ya hecha sin perder el estado de las demas:
  ``--solo Madrid --repetir``.
- Si fallan ``--max-fallos`` provincias seguidas se detiene (casi seguro es un bloqueo de
  DataDome: espera un rato o cambia de red antes de reanudar).
- Log completo en ``logs/carga_espana.log``; en consola solo el resumen de cada provincia.
- Los argumentos que no reconoce se pasan tal cual a ``scrape`` (p. ej. ``--channel chrome``).
- Excluye las zonas de Idealista que no son España (Andorra, Cerdanya Francesa, Gibraltar y
  Pais Vasco Frances).

Necesita el navegador con ventana (Playwright) y SUPABASE_URL/SUPABASE_KEY (service_role).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from idealista_scraper.provincias import PROVINCIAS, find_provincia

ROOT = Path(__file__).resolve().parents[1]  # carpeta extractor/
LOG = ROOT / "logs" / "carga_espana.log"
ESTADO = ROOT / "logs" / "carga_espana.estado.json"

FUERA_DE_ESPANA = {"Andorra", "Cerdanya Francesa", "Gibraltar", "País Vasco Francés"}
GUARDADOS = re.compile(r"Guardados (\d+) anuncios en la base de datos \((\d+) nuevos, (\d+) actualizados")
MOSTRAR = re.compile(r"Guardados|Resumen|ERROR|Error|403|bloque|captcha", re.IGNORECASE)


def provincias_de_espana() -> list[str]:
    return [name for name, _ in PROVINCIAS if name not in FUERA_DE_ESPANA]


def resolver(nombres: list[str]) -> list[str]:
    """Nombres de provincia canonicos; SystemExit si alguno no se reconoce."""
    resueltos = []
    for nombre in nombres:
        found = find_provincia(nombre)
        if not found:
            raise SystemExit(f"provincia desconocida: {nombre!r} (lista: idealista-scraper provincias)")
        resueltos.append(found[0])
    return resueltos


def cargar_estado() -> dict:
    try:
        return json.loads(ESTADO.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def guardar_estado(estado: dict) -> None:
    ESTADO.parent.mkdir(parents=True, exist_ok=True)
    ESTADO.write_text(json.dumps(estado, ensure_ascii=False, indent=2), encoding="utf-8")


def lanzar(provincia: str, operacion: str, delay: float, extra: list[str], log) -> tuple[int, dict | None]:
    """Ejecuta el rastreo de una provincia. Devuelve (codigo_salida, estadisticas_guardado)."""
    cmd = [
        sys.executable, "-m", "idealista_scraper.cli", "scrape",
        "--provincia", provincia, "--operacion", operacion,
        "--all", "--cp", "--delay", str(delay), "--preview", "0", *extra,
    ]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(
        cmd, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
    )
    stats = None
    try:
        for line in proc.stdout:
            log.write(line)
            log.flush()
            found = GUARDADOS.search(line)
            if found:
                total, nuevos, actualizados = map(int, found.groups())
                stats = {"anuncios": total, "nuevos": nuevos, "actualizados": actualizados}
            if MOSTRAR.search(line):
                print("    " + line.rstrip())
        return proc.wait(), stats
    except KeyboardInterrupt:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--operacion", choices=["alquiler", "venta"], default="alquiler")
    parser.add_argument("--solo", nargs="+", metavar="PROVINCIA", help="solo estas provincias")
    parser.add_argument("--saltar", nargs="+", metavar="PROVINCIA", default=[], help="no cargar estas")
    parser.add_argument("--delay", type=float, default=0.5, help="pausa entre paginas (s, default 0.5)")
    parser.add_argument("--pausa", type=float, default=20.0, help="pausa entre provincias (s, default 20)")
    parser.add_argument("--max-fallos", type=int, default=3, help="parar tras N provincias seguidas con error")
    parser.add_argument("--desde-cero", action="store_true", help="ignorar el estado guardado")
    parser.add_argument("--repetir", action="store_true",
                        help="volver a cargar las provincias elegidas aunque figuren como hechas")
    parser.add_argument("--lista", action="store_true", help="mostrar el plan sin rastrear")
    args, extra = parser.parse_known_args()

    provincias = resolver(args.solo) if args.solo else provincias_de_espana()
    saltar = set(resolver(args.saltar))
    provincias = [p for p in provincias if p not in saltar]

    estado = {} if args.desde_cero else cargar_estado()
    hechas = estado.get(args.operacion, {})
    pendientes = [p for p in provincias if args.repetir or p not in hechas]

    print(f"Operacion: {args.operacion} | provincias: {len(provincias)} | "
          f"ya cargadas: {len(provincias) - len(pendientes)} | pendientes: {len(pendientes)}")
    for p in provincias:
        if p in hechas:
            marca = f"hecha ({hechas[p]['anuncios']} anuncios)" + (" -> se repite" if args.repetir else "")
        else:
            marca = "pendiente"
        print(f"  {p:<24} {marca}")
    if args.lista or not pendientes:
        return 0

    # comprobar la configuracion de Supabase antes de gastar horas rastreando
    from idealista_scraper.db import DbError, Supabase

    try:
        with Supabase() as client:
            print(f"Supabase OK: {client.count()} anuncios en la tabla ahora")
    except DbError as exc:
        print(f"ERROR de Supabase: {exc}", file=sys.stderr)
        return 2

    LOG.parent.mkdir(parents=True, exist_ok=True)
    seguidos = 0
    nuevos_total = 0
    inicio = time.monotonic()
    with LOG.open("a", encoding="utf-8") as log:
        log.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] ##### inicio {args.operacion}: {len(pendientes)} provincias #####\n")
        try:
            for i, provincia in enumerate(pendientes, 1):
                print(f"\n[{i}/{len(pendientes)}] {provincia} ...")
                log.write(f"\n[{datetime.now():%H:%M:%S}] === {provincia} ({args.operacion}) ===\n")
                t0 = time.monotonic()
                codigo, stats = lanzar(provincia, args.operacion, args.delay, extra, log)
                minutos = (time.monotonic() - t0) / 60
                if codigo == 0 and stats is not None:
                    seguidos = 0
                    nuevos_total += stats["nuevos"]
                    hechas[provincia] = {**stats, "fin": datetime.now().isoformat(timespec="seconds")}
                    estado[args.operacion] = hechas
                    guardar_estado(estado)
                    print(f"    OK {provincia}: {stats['anuncios']} anuncios ({stats['nuevos']} nuevos) en {minutos:.1f} min")
                else:
                    seguidos += 1
                    print(f"    FALLO {provincia} (codigo {codigo}); queda pendiente para la proxima vez")
                    if seguidos >= args.max_fallos:
                        print(f"\n{seguidos} fallos seguidos: parece un bloqueo. Espera un rato o cambia de red y relanza.")
                        return 1
                if i < len(pendientes):
                    time.sleep(args.pausa)
        except KeyboardInterrupt:
            print("\nInterrumpido. Relanza el mismo comando para continuar donde se quedo.")
            return 130
    total_horas = (time.monotonic() - inicio) / 3600
    print(f"\nTerminado en {total_horas:.1f} h: {nuevos_total} anuncios nuevos. Log: {LOG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
