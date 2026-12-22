# idealista-scraper

Extrae **titulo y precio** (y mas datos utiles) de los anuncios de las paginas de resultados de Idealista.

```bash
uv sync --extra browser --extra dev

# 2 paginas -> base de datos Supabase (tabla public.listings, upsert por id)
uv run idealista-scraper scrape "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/" --pages 2

# TODOS los resultados de la busqueda (3398 anuncios, 115 paginas, ~5 min con --delay 0.5)
uv run idealista-scraper scrape "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/" --all

# si se pasa --out se guarda en fichero (.csv/.json) en vez de en la base
uv run idealista-scraper scrape "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/" --pages 2 --out out/pisos.csv

# parsear un HTML guardado, sin red
uv run idealista-scraper parse data/idealista_barcelona_p1.html
```

## Base de datos (Supabase)

Por defecto cada `scrape` guarda (upsert) en **Supabase** vía su API REST (PostgREST, con
`httpx`; no hace falta `psycopg` ni driver ODBC).

1. Crea la tabla una sola vez: copia `supabase/schema.sql` en el **SQL Editor** del panel de
   Supabase y ejecútalo (crea `public.listings`, índices, trigger de `updated_at` y RLS de
   lectura pública; la escritura queda solo para la clave `service_role`).
2. Copia `.env.example` a `.env` (está en `.gitignore`) y rellena:
   - `SUPABASE_URL` = `https://<proyecto>.supabase.co`
   - `SUPABASE_KEY` = clave **`service_role`** (Project Settings → API). Con la `anon` el RLS
     bloquea el INSERT/UPDATE y el error lo indica.
   - `SUPABASE_TABLE` = `listings` (opcional).
   También valen como variables de entorno, sin `.env`.

- La tabla `listings` tiene los mismos campos que el CSV (`id` PK, `title`, `price_amount`,
  `price_previous`, `rooms`, `size_m2`, `tenants`, `floor`, `published`, `description`, `tags`,
  `province`, `city`, `neighborhood`, `postal_code`) mas `scraped_at` y `updated_at`;
  indices por `(province, city)`, `postal_code` y `updated_at`.
- El guardado es un upsert por `id` (`POST ?on_conflict=id` con
  `Prefer: resolution=merge-duplicates`, en lotes de 500 filas): relanzar un rastreo actualiza
  los existentes y anade los nuevos (`Guardados 30 anuncios en la base de datos (13 nuevos, 17
  actualizados)`).
- Destino: sin `--out` → Supabase; con `--out` → fichero CSV/JSON. `--db` fuerza Supabase
  tambien con `--out` (para escribir en los dos sitios).
- `idealista-scraper parse <html> --db` carga un HTML guardado en Supabase.
- `uv run python scripts/cargar_bd.py <csv>` carga un CSV ya descargado (p. ej. los 3.398 de
  `out/todos_barcelona_cp.csv`).
- La interfaz web (`idealista-scraper web`) y el mapa leen de la misma tabla.

```sql
SELECT COUNT(*) FROM public.listings;
SELECT city, COUNT(*) AS n FROM public.listings GROUP BY city ORDER BY n DESC;
SELECT title, price_amount, postal_code FROM public.listings
 WHERE city = 'Barcelona' ORDER BY updated_at DESC LIMIT 10;
```

## GitHub y carga automatica

El codigo se puede subir a GitHub sin secretos: `.env` (URL y clave de Supabase) y `out/`
estan en `.gitignore`. En GitHub Actions define `SUPABASE_URL` y `SUPABASE_KEY` como
*Repository secrets* si quieres que corra el test de integracion; el workflow
`.github/workflows/tests.yml` ejecuta `pytest` en cada push.

**El rastreo diario NO puede correr en GitHub Actions**: los runners son IP de centro de
datos y sin ventana, y DataDome responde 403 (ver la tabla de fetchers: solo funciona
Playwright con ventana y conexion residencial). Alternativas:

1. **Programador de tareas de Windows** en esta maquina (recomendado, usa tu IP y tu perfil
   de navegador). Dos lanzadores:
   - `scripts/carga_cataluna.bat` → Girona, Lleida, Barcelona y Tarragona (las 4 provincias,
     todas las paginas, con CP). Admite `venta` como argumento. Log en `logs/carga_cataluna.log`.
   - `scripts/carga_diaria.bat` → solo Barcelona provincia. Log en `logs/carga_diaria.log`.

   ```bat
   schtasks /Create /TN "Idealista Cataluna" /SC DAILY /ST 08:00 /TR "C:\Sources\idealista2\scripts\carga_cataluna.bat"
   ```

   (tarea interactiva: necesita la sesion iniciada; el navegador abre una ventana unos minutos).
   Edita el `.bat` para cambiar provincia/zona u opciones, y quitarla con `schtasks /Delete /TN "Idealista Cataluna" /F`.
2. **`--fetcher microlink` en Actions** (API externa que renderiza desde su IP): plan gratuito
   ~50 peticiones/dia = 1 pagina de resultados al dia; pondrias `MICROLINK_API_KEY` como secret.
3. **Self-hosted runner** en una maquina con IP residencial y sesion grafica.

## Interfaz web local

```bash
uv run idealista-scraper web              # abre http://127.0.0.1:8765 en el navegador
uv run idealista-scraper web --port 9000 --no-open
uv run idealista-scraper web --host 0.0.0.0   # solo si quieres verla desde otro equipo
```

Una pagina con:

- Formulario: provincia (las 56), operacion (alquiler/venta), zona o URL opcional, paginas
  (1/2/3/5/10/todas), "todos los resultados" (`--all`), codigo postal (barrio rapido / ficha /
  ninguno), pausa entre paginas, `--cap` y casilla **guardar tambien una copia en CSV** (con
  ruta opcional; si se deja vacia se escribe `out/idealista_<fecha>.csv`).
- Boton **Ejecutar** (lanza el mismo trabajo que `scrape`, guardando en la base de datos) y
  **Cancelar** (corta el rastreo en la siguiente pagina).
- Log en vivo por Server-Sent Events y estado (en marcha / terminado / error / cancelado).
- Panel de la base de datos: totales (anuncios, con CP, con barrio, ultima actualizacion),
  ciudades con mas anuncios, buscador por titulo/ciudad/barrio/CP y tabla de los ultimos 40
  anuncios con enlace a su ficha de Idealista.
- **Mapa coroplético de Cataluña por codigo postal** (`GET /api/mapa`): un poligono SVG por CP
  (1.130 CP, datos de `data/cp_polys.json`) en gris de fondo y coloreados los que tienen
  anuncios segun su precio medio mensual (sextiles: azul barato → rojo caro); selector Toda
  Cataluña / Barcelona / Girona / Lleida / Tarragona (reescala el `viewBox`); tooltip con CP,
  municipio, nº de anuncios, precio medio y €/m²; clic en un CP filtra la tabla. Todo es SVG
  autocontenido (sin librerias ni peticiones externas). Poligonos generados con
  `uv run python scripts/generar_cp_polys.py` (dieghernan/codigospostales, areas estimadas de
  CartoCiudad, simplificadas con Douglas-Peucker ~55 m); centroides/municipio en
  `data/cp_geo.json` (`scripts/generar_cp_geo.py`, GeoNames).

Se sirve solo en `127.0.0.1`; los trabajos corren en un hilo dentro del mismo proceso Flask
(waitress no hace falta para uso local). No permite dos busquedas a la vez.

## Elegir provincia o zona

En vez de la URL puedes pasar la provincia (o cualquier zona) con `--provincia`
(alias `--zona`), en alquiler o venta:

```bash
uv run idealista-scraper scrape --provincia madrid --pages 2 --out out/madrid.csv
uv run idealista-scraper scrape --provincia "a coruña" --pages all --out out/coruna.csv
uv run idealista-scraper scrape --provincia barcelona --all --out out/barcelona.csv
uv run idealista-scraper scrape --zona valencia --operacion venta --pages 1 --out out/venta_valencia.csv

uv run idealista-scraper provincias            # lista las 56 zonas con su slug
```

- Acepta el nombre con o sin acentos y en mayusculas/minusculas (`A Coruña`, `a coruna`,
  `València`, `valencia`), el slug (`madrid-provincia`) y alias usuales (`bizkaia` → Vizcaya,
  `gipuzkoa` → Guipúzcoa, `baleares`, `la coruña`, `lerida`, `gerona`).
- Las provincias son las 55 del selector de Idealista mas Barcelona (el selector no incluye la
  provincia en la que ya estas). Para municipios/barrios: `--zona sitges-barcelona` o
  `--zona barcelona/eixample` (cualquier slug de zona con guion o barra vale).
- Con `--operacion venta` usa `/venta-viviendas/<slug>/` (por defecto `alquiler`).
- Si el nombre no se reconoce, el error sugiere provincias parecidas y sale con codigo 2.
- `--provincia` y URL a la vez es un error; si no das ninguna de las dos, tambien.

## Fetchers: por que hay varios

Idealista usa DataDome. Lo comprobado contra la web:

| Intento | Resultado |
|---|---|
| `curl`/`httpx` con UA de Chrome, `curl_cffi` con TLS de Chrome/Safari/Firefox | **403** |
| Playwright **headless** (`--headless`) | **403** "Acceso denegado" |
| Playwright **con ventana** + perfil persistente (Edge/Chrome/Brave instalado) | **OK** |

| `--fetcher`  | Como obtiene el HTML | Cuando |
|---|---|---|
| `playwright` | navegador real **con ventana**, perfil en `~/.idealista-scraper-browser` | **el que funciona** (es el que elige `auto`) |
| `direct`     | httpx con cabeceras de navegador | desde IP residencial a veces; aqui da 403 |
| `microlink`  | API externa que renderiza desde su IP (~50 peticiones/dia gratis, clave en `MICROLINK_API_KEY`) | plan B si no puedes abrir ventana (servidor) |
| `auto`       | `direct` -> `playwright` -> `microlink`; recuerda el que funciona y rota si cae | por defecto |

Reglas: **no uses `--headless`**; el canal del navegador se autodetecta (`msedge` en Windows,
o `--channel chrome|brave`); el perfil persistente conserva `cf_clearance` y acepta el banner
de cookies una vez; si aun asi bloquea, `--proxy http://user:pass@host:port` (proxy residencial).

## Todas las paginas / todos los resultados

Idealista corta la paginacion en **60 paginas** (1800 anuncios): `pagina-61.htm` devuelve la 1.

```bash
# todas las paginas de ESTA busqueda (hasta 1800 anuncios)
idealista-scraper scrape "<url>" --pages all --out out/busqueda.csv

# TODOS los resultados aunque pasen de 1800: trocea por precio y recorre cada tramo
idealista-scraper scrape "<url>" --all --out out/todos.csv
```

- `--all` lee el histograma de precios incrustado en la pagina (JSON `"blockId":"price"`,
  totales acumulados) y corta por la mitad; si la URL ya trae filtro de precio (el histograma
  viene a `null`) usa el minimo y maximo reales del tramo (`?ordenado-por=precios-asc|desc`).
- Cada tramo se pide con el filtro de Idealista `con-precio-desde_X,precio-hasta_Y/`
  (un solo segmento `con-`, tokens separados por comas; dos segmentos `con-.../con-.../` dan 0 resultados).
- `--cap 1800` cambia el tope; si la URL de partida ya viene filtrada por precio, la particion
  respeta ese limite. Los anuncios que caen justo en el corte salen en dos tramos y se
  deduplican por `id`.

## Codigo postal (`--cp`)

Idealista **no publica el codigo postal**, ni en los resultados ni en la ficha del inmueble (la
ficha da calle, barrio, distrito, ciudad y el centro aproximado de la zona, con radio ~200 m).
Hay dos modos:

```bash
# rapido (por defecto): usa barrio y ciudad del titulo; NO abre fichas
uv run idealista-scraper scrape --provincia barcelona --pages 5 --cp --out out/barcelona_cp.csv

# lento pero por coordenadas: abre cada ficha y geocodifica su mapa (~3-5 s/anuncio)
uv run idealista-scraper scrape --provincia barcelona --pages 1 --cp ficha --out out/barcelona_cp.csv

# o rellenar el postal_code de un CSV ya descargado (barrio; --ficha para los que queden)
uv run python scripts/enriquecer_cp.py out/todos_barcelona_cp.csv --hint Barcelona --ficha
```

- **`--cp` / `--cp barrio`**: agrupa por (barrio, ciudad) sacados del titulo ("… La Bordeta,
  Barcelona") y geocodifica cada zona una sola vez con **CartoCiudad (IGN, campo `postalCode`)**;
  si no hay resultado, solo con la ciudad, y como ultimo recurso **Photon/OSM** (`postcode`).
  Con `--provincia` se anade la provincia a la consulta para desambiguar (Sallent, Girona…).
  En Barcelona provincia son ~405 zonas para 3.398 anuncios: 0 peticiones a Idealista.
  Solo se acepta un CP de la misma ciudad (si no, un barrio raro heredaba el CP de una calle
  homonima de otra provincia) y si la zona abarca varios CP (`"08022 08023"`) se guarda el primero.
- **`--cp ficha`**: abre `/inmueble/<id>/`, lee las coordenadas del mapa estatico de Google
  (`center=lat%2Clng`) y geocodifica inversamente (CartoCiudad y Photon de respaldo).
- Caches: `data/cp_zonas_cache.json` (por barrio/ciudad) y `data/cp_cache.json` (por rejilla de
  ~100 m de coordenadas). Repetir el rastreo no repite consultas.
- **Es el CP de la zona, no el del portal**: la ubicacion de Idealista es aproximada; en bordes
  entre codigos postales puede tocar el vecino. Comparado en una muestra de 12 anuncios,
  `--cp` (barrio) y `--cp ficha` coinciden en 11 (el otro esta en el limite 08241/08242).
- Algunos municipios pequenos (Vilassar de Mar, Caldes d'Estrac, Bagà…) no traen CP en
  CartoCiudad: `scripts/enriquecer_cp.py --ficha` abre solo esas fichas y saca el CP de sus
  coordenadas.
- La columna `postal_code` existe siempre en el CSV/JSON; va vacia si no usas `--cp`.

## Velocidad

Medido en esta maquina (Edge con ventana, perfil caliente):

| Que | Antes | Ahora |
|---|---|---|
| Pagina de resultados o ficha (sin imagenes/css) | 1,72 s | 1,11 s (-35%) |
| 3 paginas con `--delay 0.5` (incluye arranque del navegador) | ~15 s | 12,5 s (~2,5 s/pagina) |
| CP de 12 anuncios | 34,5 s (`--cp ficha`) | 8,5 s (`--cp` barrio, con cache) |

- El fetcher `playwright` **no descarga imagenes, video, fuentes ni CSS** (`page.route`): solo
  hace falta el HTML.
- `--delay` es la pausa entre paginas (2,5 s por defecto → 2,5-4,5 s aleatorios). Con
  `--delay 0.5` un rastreo completo de Barcelona (115 paginas) baja a ~5 min; no bajar de ~0,3 s.
- `--cp` por barrio sustituye una peticion a Idealista por anuncio por una consulta por zona
  (405 en vez de 3.398) y paraleliza las consultas (3 hilos) con cache incremental.
- Lo que **no** funciona: reutilizar las cookies del navegador (`cf_clearance`) con `httpx` o
  `curl_cffi` para pedir por HTTP: DataDome responde 403 igualmente; hace falta el navegador.
- No hay concurrencia dentro de Playwright (la API sincrona es de un solo hilo): la forma de
  acelerar el rastreo es `--delay` bajo y no abrir fichas si no son necesarias.

## Comandos y opciones

```bash
idealista-scraper scrape <url> [--provincia NOMBRE] [--operacion alquiler|venta]
                          [--pages N|all] [--all] [--cap 1800] [--delay 2.5] [--cp]
                          [--out fichero.csv|json] [--db] [--save-html carpeta] [--preview N]
idealista-scraper parse <html> [--out fichero.csv|json] [--db]
idealista-scraper fetch <url> --out page.html        # o fetch --provincia madrid
idealista-scraper provincias                         # lista de provincias/zonas
```

Comunes: `--fetcher auto|direct|playwright|microlink`, `--proxy URL`, `--headless`,
`--channel msedge|chrome|brave`, `--user-data-dir RUTA`, `--provincia/--zona`, `--operacion`.

Campos CSV/JSON: `id`, `title`, `price_amount` (numero, EUR/mes), `price_previous` (precio
tachado si lo hay), `rooms`, `size_m2`, `tenants`, `floor`, `published`, `description`,
`tags`, `province`, `city`, `neighborhood` y `postal_code` (vacio salvo `--cp`).

- `city` y `neighborhood` salen del titulo del anuncio ("…, La Bordeta, Barcelona" →
  barrio `La Bordeta`, ciudad `Barcelona`); si el titulo no trae barrio (p. ej.
  "Piso en Sallent" o "…, 5, Guardiola de Berguedà") `neighborhood` queda vacio.
- `province` sale de la URL de la busqueda (`--provincia`, slug de provincia o de municipio) y,
  si no se conoce, del prefijo del codigo postal (`08` → Barcelona). El nombre es el de
  Idealista (`València`, `A Coruña`, `Balears (Illes)`…).
- El enlace al anuncio se reconstruye con el id: `https://www.idealista.com/inmueble/<id>/`.

## Estructura

```
src/idealista_scraper/
  parser.py     Listing + parse del HTML (resultados y ficha) + export CSV/JSON
  fetchers.py   DirectFetcher / PlaywrightFetcher / MicrolinkFetcher / AutoFetcher
  crawl.py      paginacion, filtros de precio y particion para --all
  provincias.py 56 provincias/zonas (nombre -> slug) y construccion de la URL
  geocode.py    codigo postal: por barrio/ciudad o por ficha (CartoCiudad/Photon) + cache
  db.py         Supabase (REST/PostgREST con httpx): config .env, upsert por lotes y consultas
  supabase/schema.sql  tabla public.listings, indices, trigger y RLS (ejecutar una vez en Supabase)
  mapa.py       datos del mapa: CP de Cataluña con lat/lng + precio medio por CP
  web.py        interfaz web local (Flask: /api/run, /api/stream SSE, /api/resumen, /api/mapa)
  web_ui.html   pagina de la interfaz (formulario, log, mapa SVG y tabla)
  cli.py        argparse: scrape, parse, fetch, provincias, web
scripts/        enriquecer_cp.py (CP/ubicacion de un CSV), cargar_bd.py (CSV -> base de datos),
                generar_cp_geo.py (centroides de los CP de Cataluña -> data/cp_geo.json),
                generar_cp_polys.py (poligonos de los CP de Cataluña -> data/cp_polys.json)
tests/          98 tests pytest (HTML real, provincias, paginacion, CP, BD, mapa, web)
data/           HTML real: pagina 1 de Barcelona provincia y 2 fichas de inmueble;
                caches de geocodificacion cp_zonas_cache.json / cp_cache.json;
                cp_geo.json (1.161 CP de Cataluña con centroide y municipio);
                cp_polys.json (1.130 CP con poligonos simplificados, 1,1 MB)
out/            todos_barcelona_cp.csv: los 3.398 anuncios con postal_code (3.397 con CP)
```

## Notas

- Paginacion: se sigue el enlace "Siguiente" de la pagina (`.../<zona>/pagina-N.htm`), resuelto
  con `urljoin` porque segun el fetcher llega relativo. `?pagina=N` se ignora.
- Selectores: anuncio `article.item` (id en `data-element-id`), titulo `a.item-link` (`title`),
  precio `.item-price` (`data-price`), detalles `.item-detail-char .item-detail`.
- `--delay` (2.5 s) pausa entre paginas; no bajar de 1-2 s. Tope de Idealista: 60 paginas por
  busqueda; para mas volumen, trocear por zonas.
- Solo datos publicos del listado; respeta los terminos de Idealista y su `robots.txt`.
