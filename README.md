# Idealista → Supabase → visualización

El proyecto son dos plataformas independientes que se comunican solo a través de la tabla
`public.listings` de Supabase:

```
 Idealista ──► extractor/ ──(escribe, service_role)──► Supabase ◄──(lee, anon)── visualizador/
```

| Carpeta | Qué hace | Se arranca con |
|---|---|---|
| [`extractor/`](extractor/README.md) | Rastrea Idealista (Playwright), calcula el código postal y guarda los anuncios en Supabase. CLI `idealista-scraper` y panel web para lanzar rastreos. | `uv run idealista-scraper web` (puerto 8765) |
| [`visualizador/`](visualizador/README.md) | Lee Supabase y muestra el panel, el mapa por código postal y el gráfico D3. Solo lectura. | `uv run idealista-viz` (puerto 8766) |

Cada una tiene su `pyproject.toml`, su entorno (`uv sync` dentro de la carpeta), sus tests y sus
datos. Se pueden desplegar y ejecutar por separado.

## Puesta en marcha

1. **Base de datos**: ejecuta [`supabase/schema.sql`](supabase/schema.sql) una vez en el SQL Editor de
   Supabase (crea la tabla, índices, trigger de `updated_at` y RLS de lectura pública).
2. **Claves**: copia `.env.example` a `.env` en esta carpeta y rellena `SUPABASE_URL`,
   `SUPABASE_KEY` (service_role, para el extractor) y `SUPABASE_ANON_KEY` (para el visualizador).
   Las dos plataformas leen el mismo `.env`.
3. **Extractor**:
   ```bash
   cd extractor
   uv sync --extra browser --extra dev
   uv run idealista-scraper scrape --provincia barcelona --pages 2 --cp
   ```
4. **Visualizador**:
   ```bash
   cd visualizador
   uv sync --extra plot --extra dev
   uv run idealista-viz
   ```

## Tests

```bash
cd extractor    && uv run python -m pytest -q
cd visualizador && uv run python -m pytest -q
```

El workflow de GitHub Actions (`.github/workflows/tests.yml`) ejecuta los de las dos carpetas.

## Estructura

```
.env.example            variables compartidas (el .env real no se sube)
supabase/schema.sql     esquema de la tabla, compartido por las dos plataformas
.github/workflows/      CI: pytest de extractor y visualizador
docs/                   version estatica del grafico para GitHub Pages (scripts/generar_web_estatica.py)
extractor/              plataforma 1: extraer y guardar en Supabase
visualizador/           plataforma 2: visualizar los datos de Supabase
```
