# Visualizador de Idealista

Plataforma 2 de 2: **lee los anuncios guardados en Supabase y los muestra** (panel, mapa por
código postal y gráficos). Es de solo lectura: no scrapea ni escribe nada. Los datos los
rellena el [extractor](../extractor/README.md).

Todos los comandos se lanzan desde esta carpeta (`visualizador/`).

```bash
uv sync --extra dev --extra plot
uv run idealista-viz                      # http://127.0.0.1:8766
uv run idealista-viz --port 9000 --no-open
```

## Configuración

Copia `../.env.example` a `../.env` (raíz del repo) y rellena `SUPABASE_URL` y
`SUPABASE_ANON_KEY`. Basta la clave **anon**: la tabla tiene lectura pública por RLS y esta
plataforma no necesita la `service_role`. Si no defines `SUPABASE_ANON_KEY` usa `SUPABASE_KEY`.

## Páginas

- **`/` panel**
  - **Mapa coroplético de Cataluña por código postal** (`GET /api/mapa`): un polígono SVG por
    CP (1.130 CP, datos de `data/cp_polys.json`) en gris de fondo y coloreados los que tienen
    anuncios según su precio medio mensual (sextiles: azul barato → rojo caro). Selector Toda
    Cataluña / Barcelona / Girona / Lleida / Tarragona; tooltip con CP, municipio, nº de
    anuncios, precio medio y €/m²; clic en un CP filtra la tabla. Todo es SVG autocontenido.
  - **Base de datos** (`GET /api/resumen`): totales (anuncios, con CP, con barrio, última
    actualización), ciudades con más anuncios, buscador por título/ciudad/barrio/CP y tabla de
    los últimos 40 anuncios con enlace a su ficha de Idealista.
- **`/grafico` gráfico D3 de los anuncios de toda España**:
  - `GET /api/filtros` devuelve las provincias y municipios con anuncios y su nº de anuncios
    (52 provincias y ~2.600 municipios): alimenta los selectores de provincia y municipio.
  - `GET /api/anuncios?province=…&city=…&rooms=…` devuelve solo los anuncios que cumplen esos
    filtros (se filtran en PostgREST, no en el navegador). Con toda España en la tabla (~60.000
    anuncios) traerlos todos tardaba ~40 s y pesaba ~14 MB, así que el filtrado es del servidor y
    las respuestas se cachean 2 minutos en memoria.
  - Una bola por anuncio, con tooltip (título, precio, barrio, municipio y provincia,
    habitaciones, m², €/m²), clic para abrir el anuncio, selectores de provincia y municipio
    (el municipio depende de la provincia) y controles arrastrables en el propio gráfico: la
    línea del umbral «barato» (por defecto 700 €) y un deslizador de precio máximo bajo el eje.
    Resalte de tramos y descarga en SVG. Abre con los anuncios de menos de 3.000 €; el deslizador de precio máximo
    llega hasta 10.000 € (los anuncios de más de 10.000 € no se envían).
  - Con más de 10.000 anuncios (p. ej. toda España) se dibuja una muestra uniforme de 10.000
    bolas para que el gráfico quepa y responda; el total y los tramos siguen siendo de todos los
    anuncios. La densidad se calcula por convolución de un
    histograma cuando hay muchos datos (mismo resultado que sumar las gaussianas una a una).
  - Carga D3 desde jsDelivr, así que necesita conexión.

La provincia sale de la columna `province` de la tabla, que está rellena en todos los anuncios.

## Publicar el gráfico en GitHub Pages

GitHub Pages solo sirve ficheros estáticos, así que `docs/` lleva una copia del gráfico que
sabe leer los datos de tres maneras (se elige sola, por este orden):

1. **Supabase en directo**: si existe `docs/config.js` con `window.SUPABASE_ANON = {url, key}`.
2. **Snapshot estático**: `docs/data/filtros.json` + `docs/data/anuncios.json`, el mismo JSON
   que `/api/filtros` y `/api/anuncios`, con todos los anuncios de menos de 10.000 €.
3. **Flask local** (`/api/...`) cuando no hay ninguna de las dos cosas encima.

Se genera con:

```bash
uv run python scripts/generar_web_estatica.py
```

Escribe `docs/index.html` (copia de `templates/grafico.html`), `docs/data/*.json`, `docs/.nojekyll`
y, **solo si el entorno o `.env` tiene `SUPABASE_ANON_KEY`**, `docs/config.js` (la clave anon es
pública: RLS solo permite lectura). Sin clave anon la página funciona con el snapshot; para
refrescarlo basta con volver a ejecutar el script y subir `docs/`.

En GitHub: *Settings → Pages → Deploy from a branch → main / docs*. URL:
`https://<usuario>.github.io/<repo>/`.

## Versiones estáticas del gráfico (Barcelonès)

El mismo gráfico de puntos (una bola por anuncio, tres tramos de color), solo del Barcelonès y por
debajo de 3.000 €, en otros lenguajes. El Barcelonès se define por municipio (Barcelona,
L'Hospitalet, Badalona, Santa Coloma de Gramenet y Sant Adrià de Besòs) y, solo si falta el
municipio, por código postal, porque el CP guardado no siempre es fiable:

```bash
uv run --extra plot python scripts/plot_barcelones.py            # Python/matplotlib -> out/Barcelones.png
Rscript r/barcelones.r                                           # R/ggplot2 + ggdist -> out/Barcelones.jpeg
```

`r/plot_original.r` es el script de R original (lee un CSV de GitHub); `r/barcelones.r` es su
versión leyendo de Supabase. Paquetes de R: `httr2 jsonlite stringi dplyr ggplot2 ggdist ggtext scales`.

## Estructura

```
visualizador/
  pyproject.toml              proyecto independiente (entorno propio: uv sync)
  src/idealista_viz/
    db.py          Supabase en solo lectura: config .env, estadisticas, ultimos anuncios, precio por CP
    mapa.py        datos del mapa: poligonos proyectados + precio medio por CP
    precios.py     filtros del grafico D3 (provincia/municipio/habitaciones, con cache), selectores
                   (filtros()) y precios del Barcelones para los graficos estaticos
    app.py         Flask: /, /grafico, /api/mapa, /api/resumen, /api/filtros, /api/anuncios
    cli.py         comando idealista-viz
    templates/     index.html (panel + mapa) y grafico.html (D3)
  data/            cp_polys.json (1.130 CP con poligonos simplificados) y cp_geo.json (centroides)
  scripts/         generar_cp_polys.py, generar_cp_geo.py (regeneran data/), plot_barcelones.py
                   y generar_web_estatica.py (docs/ para GitHub Pages)
  r/               barcelones.r y plot_original.r
  tests/           pytest (cliente de lectura, mapa y paginas)
```

Los polígonos se regeneran con `uv run python scripts/generar_cp_polys.py`
(dieghernan/codigospostales, áreas estimadas de CartoCiudad, simplificadas con Douglas-Peucker
~55 m) y los centroides con `scripts/generar_cp_geo.py` (GeoNames).
