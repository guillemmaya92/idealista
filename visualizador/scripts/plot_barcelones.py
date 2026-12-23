"""Grafico de puntos (dot plot) de los pisos del Barcelones por debajo de 3.000 EUR.

Version en Python de ``plot.r`` / ``plot_supabase.r``: lee los anuncios de Supabase y
dibuja una bola por anuncio, coloreada segun tres tramos (baratos / hasta la mediana /
caros).

    uv run --extra plot python scripts/plot_barcelones.py
    uv run --extra plot python scripts/plot_barcelones.py --salida out/otro.png

Usa SUPABASE_URL y SUPABASE_KEY de .env / entorno (vale la clave anon: lectura publica).
"""

from __future__ import annotations

import argparse
import statistics
import sys
from pathlib import Path

import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from idealista_viz.db import DbError  # noqa: E402
from idealista_viz.precios import MAX_PRICE, precios_barcelones  # noqa: E402

MIN_PRICE = 0
CHEAPER_PRICE = 800

COLOR_CHEAP = "#ffc939"
COLOR_MEDIAN = "#a8c2d2"
COLOR_EXPENSIVE = "#477794"

# Geometria de las bolas (equivalente a dotsize / stackratio de ggdist::geom_dots)
DOTSIZE = 0.8
STACKRATIO = 1.3
FIG_W, FIG_H = 10, 6  # pulgadas
AX_LEFT, AX_BOTTOM, AX_W, AX_H = 0.02, 0.17, 0.96, 0.62
Y_MIN, Y_MAX = -0.73, 0.95
MAX_HALF_HEIGHT = 0.55  # unidades de y que pueden ocupar las bolas por arriba/abajo


def fmt(n: float) -> str:
    """Numero con punto como separador de miles (formato espanol)."""
    return f"{n:,.0f}".replace(",", ".")


def suavizar(prices: list[float], adjust: float = 0.6) -> list[float]:
    """Equivalente a ``ggdist::smooth_bounded(adjust=0.6)``.

    Estima una densidad (nucleo gaussiano, ancho de banda nrd0 * adjust) reflejada en los
    limites de los datos, y coloca una bola por anuncio en los cuantiles de esa densidad.
    Asi las bolas no se amontonan en los precios redondos (1.500, 2.000, ...).
    """
    x = np.asarray(prices, dtype=float)
    n = len(x)
    q75, q25 = np.percentile(x, [75, 25])
    sd = min(x.std(ddof=1), (q75 - q25) / 1.34) or x.std(ddof=1)
    bw = 0.9 * sd * n ** -0.2 * adjust
    lo, hi = float(x.min()), float(x.max())
    grid = np.linspace(lo, hi, 2048)
    dens = np.zeros_like(grid)
    for shift in (x, 2 * lo - x, 2 * hi - x):  # reflexion en los limites
        for chunk in np.array_split(shift, max(1, n // 200)):
            z = (grid[:, None] - chunk[None, :]) / bw
            dens += np.exp(-0.5 * z * z).sum(axis=1)
    cdf = np.cumsum(dens)
    cdf = (cdf - cdf[0]) / (cdf[-1] - cdf[0])
    return np.interp((np.arange(n) + 0.5) / n, cdf, grid).tolist()


def apilar(prices: list[float]) -> tuple[list[tuple[float, int]], float]:
    """Agrupa los precios en columnas de ancho ``bw`` (unidades de x).

    Devuelve ([(centro_columna, n_bolas)], bw). ``bw`` es el mayor ancho de columna con el
    que la columna mas alta cabe en el area del grafico, como hace geom_dots al ajustar el
    tamano de las bolas.
    """
    ax_w_pt = AX_W * FIG_W * 72
    ax_h_pt = AX_H * FIG_H * 72
    max_height_pt = ax_h_pt * MAX_HALF_HEIGHT * 2 / (Y_MAX - Y_MIN)
    span = MAX_PRICE - MIN_PRICE

    best = None
    bw = span / 20
    while bw > span / 400:
        counts: dict[int, int] = {}
        for p in prices:
            idx = int((p - MIN_PRICE) // bw)
            counts[idx] = counts.get(idx, 0) + 1
        dot_pt = bw / span * ax_w_pt * DOTSIZE
        if max(counts.values()) * dot_pt * STACKRATIO <= max_height_pt:
            best = (counts, bw)
            break
        bw *= 0.97
    if best is None:  # no cabe ni con el ancho minimo
        bw = span / 400
        counts = {}
        for p in prices:
            idx = int((p - MIN_PRICE) // bw)
            counts[idx] = counts.get(idx, 0) + 1
        best = (counts, bw)
    counts, bw = best
    columns = [(MIN_PRICE + (idx + 0.5) * bw, n) for idx, n in sorted(counts.items())]
    return columns, bw


def dibujar(prices: list[float], salida: Path) -> None:
    median_price = statistics.median(prices)
    total = len(prices)

    n1 = sum(1 for p in prices if MIN_PRICE < p <= CHEAPER_PRICE)
    n2 = sum(1 for p in prices if CHEAPER_PRICE < p <= median_price)
    n3 = sum(1 for p in prices if median_price < p <= MAX_PRICE)
    mid1 = (CHEAPER_PRICE + MIN_PRICE) / 2
    mid2 = (median_price + CHEAPER_PRICE) / 2
    mid3 = (MAX_PRICE + median_price) / 2

    columns, bw = apilar(suavizar(prices))

    fig = plt.figure(figsize=(FIG_W, FIG_H), dpi=300)
    ax = fig.add_axes((AX_LEFT, AX_BOTTOM, AX_W, AX_H))
    span = MAX_PRICE - MIN_PRICE
    dot_pt = bw / span * (AX_W * FIG_W * 72) * DOTSIZE
    y_step = dot_pt * STACKRATIO / ((AX_H * FIG_H * 72) / (Y_MAX - Y_MIN))  # unidades de y

    xs, ys, colors = [], [], []
    for x, n in columns:
        color = COLOR_CHEAP if x <= CHEAPER_PRICE else COLOR_MEDIAN if x <= median_price else COLOR_EXPENSIVE
        for k in range(n):
            xs.append(x)
            ys.append((k - (n - 1) / 2) * y_step)  # apiladas y centradas (side="both")
            colors.append(color)
    ax.scatter(xs, ys, s=dot_pt**2, c=colors, linewidths=0, zorder=3)

    # Ejes
    ax.set_xlim(MIN_PRICE - 100, MAX_PRICE + 100)
    ax.set_ylim(Y_MIN, Y_MAX)
    ax.set_xticks(range(MIN_PRICE, MAX_PRICE + 1, 200))
    ax.set_xticklabels([fmt(v) for v in range(MIN_PRICE, MAX_PRICE + 1, 200)], fontsize=9, color="#4d4d4d")
    ax.set_yticks([])
    ax.tick_params(axis="x", length=0, pad=6)
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)
    ax.set_xlabel("Precio (€)", fontsize=9, fontweight="bold", labelpad=4)

    # Lineas
    ax.axhline(0, color="grey", linewidth=0.8, alpha=0.6, zorder=1)
    ax.axvline(CHEAPER_PRICE, color="#9c7a1f", linestyle=":", linewidth=0.7, zorder=2)
    ax.axvline(median_price, color="#477794", linestyle=":", linewidth=0.7, zorder=2)

    # Ciudad y total
    ax.text(0, 0.05, "Barcelonès", fontsize=12, fontweight="bold", ha="left", va="bottom", zorder=4)
    ax.text(0, -0.08, f"Total anuncios:\n {fmt(total)}", fontsize=10, ha="left", va="top", zorder=4)

    # Etiquetas por tramo
    for mid, n, lo, hi, face in (
        (mid1, n1, MIN_PRICE, CHEAPER_PRICE, "#a68221"),
        (mid2, n2, CHEAPER_PRICE, median_price, "grey"),
        (mid3, n3, median_price, MAX_PRICE, "#477794"),
    ):
        ax.text(
            mid, 0.8, f"{fmt(n)} pisos", fontsize=11, ha="center", va="center", zorder=5,
            bbox={"boxstyle": "round,pad=0.25", "facecolor": face, "alpha": 0.3, "edgecolor": "none"},
        )
        ax.text(
            mid, 0.72, f"Entre {fmt(lo)} y {fmt(hi)} (€)", fontsize=8.5, color="#909090",
            ha="center", va="center", zorder=5,
        )

    # Titulos
    fig.text(0.02, 0.955, "Pisos ofertados en Idealista por menos de 3.000 euros",
             fontsize=16, fontweight="bold", ha="left", va="center")
    fig.text(0.02, 0.895, "Anuncios en la comarca del Barcelonès",
             fontsize=12, ha="left", va="center")
    fig.text(0.02, 0.04, r"$\bf{Fuente}$: Idealista (datos en Supabase)", fontsize=8, ha="left", va="center")
    fig.text(0.02, 0.015, r"$\bf{Notas}$: Cada bola representa un anuncio", fontsize=8, ha="left", va="center")

    salida.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(salida, dpi=300, facecolor="white")
    plt.close(fig)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--salida", type=Path, default=Path("out/Barcelones.png"),
                        help="fichero de salida (png/jpg/svg)")
    args = parser.parse_args()

    try:
        prices = precios_barcelones()
    except DbError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if not prices:
        print("ERROR: no hay anuncios del Barcelones con precio < 3000 en Supabase", file=sys.stderr)
        return 1

    dibujar(prices, args.salida)
    print(f"{len(prices)} anuncios | mediana {statistics.median(prices):,.0f} € | guardado en {args.salida.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
