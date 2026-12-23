# Extractor de Idealista

Plataforma 1 de 2: **extrae los anuncios** de Idealista (titulo, precio y mas datos) y los **guarda en Supabase**.
La plataforma de visualizacion esta en [../visualizador](../visualizador/README.md).

Todos los comandos se lanzan desde esta carpeta (`extractor/`).

```bash
uv sync --extra browser --extra dev

# 2 paginas -> base de datos Supabase (tabla public.listings, upsert por id)
uv run idealista-scraper scrape "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/" --pages 2

# TODOS los resultados de la busqueda (3398 anuncios, 115 paginas, ~5 min con --delay 0.5)
uv run idealista-scraper scrape "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/" --all

# si se pasa --out se guarda en fichero (.csv/.json) en vez de en la base
uv run idealista-scraper scrape "https://www.idealista.com/alquiler-viviendas/barcelona-provincia/" --pages 2 --out out/pisos.csv

# parsear un HTML guardado, sin red
uv run idealista-scraper parse tests/fixtures/idealista_barcelona_p1.html
```

## Base de datos (Supabase)

Por defecto cada `scrape` guarda (upsert) en **Supabase** vía su API REST (PostgREST, con
`httpx`; no hace falta `psycopg` ni driver ODBC).

1. Crea la tabla una sola vez: copia `../supabase/schema.sql` en el **SQL Editor** del panel de
   Supabase y ejecútalo (crea `public.listings`, índices, trigger de `updated_at` y RLS de
   lectura pública; la escritura queda solo para la clave `service_role`).
2. Copia `../.env.example` a `../.env` (raíz del repo, está en `.gitignore`; lo leen las dos
   plataformas) y rellena:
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
- El visualizador (`../visualizador`) lee de la misma tabla, solo en lectura.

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
`../.github/workflows/tests.yml` ejecuta `pytest` de cada plataforma en cada push.

**El rastreo diario NO puede correr en GitHub Actions**: los runners son IP de centro de
datos y sin ventana, y DataDome responde 403 (ver la tabla de fetchers: solo funciona
Playwright con ventana y conexion residencial). Alternativas:

1. **Programador de tareas de Windows** en esta maquina (recomendado, usa tu IP y tu perfil
   de navegador). `scripts/carga_cataluna.bat` rastrea Girona, Lleida, Barcelona y Tarragona
   (todas las paginas, con CP) y guarda en Supabase; admite `venta` como argumento y deja log
   en `logs/carga_cataluna.log`:

   ```bat
   schtasks /Create /TN "Idealista Cataluna" /SC DAILY /ST 08:00 /TR "C:\Sources\idealista\extractor\scripts\carga_cataluna.bat"
   ```

   (tarea interactiva: necesita la sesion iniciada; el navegador abre una ventana unos minutos).
   Edita el `.bat` para cambiar provincias/zonas u opciones, y quitarla con `schtasks /Delete /TN "Idealista Cataluna" /F`.
2. **`--fetcher microlink` en Actions** (API externa que renderiza desde su IP): plan gratuito
   ~50 peticiones/dia = 1 pagina de resultados al dia; pondrias `MICROLINK_API_KEY` como secret.
3. **Self-hosted runner** en una maquina con IP residencial y sesion grafica.

## Panel web local (lanzar rastreos)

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
Para consultar lo guardado (tabla, mapa por codigo postal, graficos) usa el **visualizador**:
[../visualizador](../visualizador/README.md).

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

## Cargar toda España

`scripts/carga_espana.py` lanza una busqueda completa (`--all --cp`) por cada una de las 52
provincias de España (excluye Andorra, Cerdanya Francesa, Gibraltar y Pais Vasco Frances) y
hace upsert en Supabase. Necesita el navegador con ventana y la clave `service_role`.

```bash
uv run python scripts/carga_espana.py --lista        # plan: provincias hechas y pendientes
uv run python scripts/carga_espana.py                # alquiler, toda España
uv run python scripts/carga_espana.py --saltar Girona Lleida Barcelona Tarragona
uv run python scripts/carga_espana.py --solo Madrid --repetir   # recargar una ya hecha (mantiene el estado de las demas)
```

- **Reanuda**: tras cada provincia anota `logs/carga_espana.estado.json`; si se corta, relanza el
  mismo comando y salta las ya hechas (`--desde-cero` lo ignora). Alquiler y venta se anotan aparte.
- **Se detiene solo** tras 3 provincias seguidas con error (`--max-fallos`): casi seguro es un
  bloqueo de DataDome; espera un rato o cambia de red.
- Pausa de 20 s entre provincias (`--pausa`) y 0,5 s entre paginas (`--delay`). Los argumentos
  que no reconoce se pasan a `scrape` (p. ej. `--channel chrome`, `--proxy URL`).
- Log completo en `logs/carga_espana.log`.
- **Espacio**: una fila ocupa ~0,8 KB de datos (~1-1,5 KB con indices), unos 100-150 MB por cada
  100.000 anuncios. El plan gratuito de Supabase da 500 MB.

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
extractor/
  pyproject.toml, uv.lock     proyecto independiente (entorno propio: uv sync)
  src/idealista_scraper/
    parser.py      Listing + parse del HTML (resultados y ficha) + export CSV/JSON
    fetchers.py    DirectFetcher / PlaywrightFetcher / MicrolinkFetcher / AutoFetcher
    crawl.py       paginacion, filtros de precio y particion para --all
    provincias.py  56 provincias/zonas (nombre -> slug) y construccion de la URL
    geocode.py     codigo postal: por barrio/ciudad o por ficha (CartoCiudad/Photon) + cache
    db.py          Supabase (REST/PostgREST con httpx): config .env y upsert por lotes (solo escritura)
    web.py         panel web local para lanzar rastreos (Flask: /api/run, /api/stream SSE)
    web_ui.html    pagina del panel (formulario y log)
    cli.py         argparse: scrape, parse, fetch, provincias, web
  scripts/         carga_cataluna.bat (carga programada de las 4 provincias),
                   cargar_bd.py (CSV -> Supabase), enriquecer_cp.py (CP/ubicacion de un CSV),
                   probar_supabase.py (prueba de humo de la conexion)
  data/            caches de geocodificacion: cp_zonas_cache.json (por barrio/ciudad) y cp_cache.json
  tests/           pytest; fixtures/ tiene HTML real: pagina 1 de Barcelona provincia y 2 fichas
  out/             (ignorado por git) salidas CSV, p. ej. todos_barcelona_cp.csv con 3.398 anuncios
  logs/            (ignorado por git) log de carga_cataluna.bat
```
## Notas

- Paginacion: se sigue el enlace "Siguiente" de la pagina (`.../<zona>/pagina-N.htm`), resuelto
  con `urljoin` porque segun el fetcher llega relativo. `?pagina=N` se ignora.
- Selectores: anuncio `article.item` (id en `data-element-id`), titulo `a.item-link` (`title`),
  precio `.item-price` (`data-price`), detalles `.item-detail-char .item-detail`.
- `--delay` (2.5 s) pausa entre paginas; no bajar de 1-2 s. Tope de Idealista: 60 paginas por
  busqueda; para mas volumen, trocear por zonas.
- Solo datos publicos del listado; respeta los terminos de Idealista y su `robots.txt`.
