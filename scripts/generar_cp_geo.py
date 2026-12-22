"""Genera data/cp_geo.json: centroide y municipio de cada codigo postal de Cataluña.

Descarga el listado de codigos postales de GeoNames (ES.zip, licencia CC-BY) y
se queda con los CP de Cataluña (08 Barcelona, 17 Girona, 25 Lleida,
43 Tarragona). Un CP puede tener varias filas (varios lugares): se promedian
las coordenadas y se guarda el municipio mas repetido.

    uv run python scripts/generar_cp_geo.py
"""

from __future__ import annotations

import io
import json
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

URL = "https://download.geonames.org/export/zip/ES.zip"
OUT = Path(__file__).resolve().parents[1] / "data" / "cp_geo.json"
PREFIXES = ("08", "17", "25", "43")


def main() -> int:
    with urllib.request.urlopen(URL, timeout=90) as resp:
        blob = resp.read()
    zf = zipfile.ZipFile(io.BytesIO(blob))
    name = next(n for n in zf.namelist() if n.upper().endswith("ES.TXT"))
    rows: dict[str, list] = defaultdict(list)
    for line in zf.read(name).decode("utf-8").splitlines():
        parts = line.split("\t")
        if len(parts) < 12:
            continue
        cp = parts[1].strip()
        if len(cp) != 5 or not cp.startswith(PREFIXES):
            continue
        try:
            lat, lng = float(parts[9]), float(parts[10])
        except ValueError:
            continue
        rows[cp].append((lat, lng, parts[2].strip(), parts[5].strip(), parts[3].strip()))

    out: dict[str, dict] = {}
    for cp, items in sorted(rows.items()):
        lat = sum(i[0] for i in items) / len(items)
        lng = sum(i[1] for i in items) / len(items)
        place = Counter(i[2] for i in items).most_common(1)[0][0]
        town = Counter(i[3] for i in items if i[3]).most_common(1)[0][0] if any(i[3] for i in items) else place
        province = Counter(i[4] for i in items if i[4]).most_common(1)[0][0] if any(i[4] for i in items) else ""
        out[cp] = {"lat": round(lat, 5), "lng": round(lng, 5), "place": place, "town": town, "province": province}
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{len(out)} codigos postales de Cataluña -> {OUT} ({OUT.stat().st_size / 1024:.0f} KB)")
    for cp in ("08001", "17001", "25001", "43001"):
        print(" ", cp, out.get(cp))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
