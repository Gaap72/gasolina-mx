# gasolina-mx

[![CI](https://github.com/Gaap72/gasolina-mx/actions/workflows/ci.yml/badge.svg)](https://github.com/Gaap72/gasolina-mx/actions/workflows/ci.yml)
[![ETL diario](https://github.com/Gaap72/gasolina-mx/actions/workflows/diario.yml/badge.svg)](https://github.com/Gaap72/gasolina-mx/actions/workflows/diario.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Solo stdlib](https://img.shields.io/badge/dependencias-solo%20stdlib-0f766e)](pyproject.toml)
[![Licencia MIT](https://img.shields.io/badge/licencia-MIT-informational)](LICENSE)

Pipeline ETL diario con datos abiertos reales de México que extrae, valida, agrega, almacena y publica los precios de gasolina **regular**, **premium** y **diésel** en un tablero estático en GitHub Pages.

- **Tablero en vivo:** https://gaap72.github.io/gasolina-mx/
- **Código fuente:** https://github.com/Gaap72/gasolina-mx
- **Cero dependencias externas en ejecución:** todo el pipeline usa exclusivamente la biblioteca estándar de Python 3.11+ (`urllib`, `xml.etree.ElementTree`, `gzip`, `sqlite3`, `statistics`, `csv`, `json`, `html`, `math`).

![Tablero con las medianas nacionales y las ciudades más baratas y más caras (datos reales de la CRE)](capturas/gasolina.png)

---

## Fuente de datos y aviso legal

Los datos provienen de los servicios públicos de la **Comisión Reguladora de Energía (CRE)** de México (datos abiertos):

- Catálogo de estaciones (`places`): `https://publicacionexterna.azurewebsites.net/publicaciones/places`
- Precios vigentes reportados (`prices`): `https://publicacionexterna.azurewebsites.net/publicaciones/prices`

Según la información disponible, las funciones de la CRE pasaron en 2025 a la **Comisión Nacional de Energía (CNE)**. Aquí se cita a la CRE porque es la entidad que dio origen a este servicio y a los permisos (`cre_id`) que contiene.

> **Aviso:** datos de la CRE; este sitio no es oficial ni está afiliado a la CRE, a la CNE ni a ninguna otra autoridad. La licencia MIT cubre **solo el código**. Los datos son información pública de su fuente: antes de reutilizarlos, consulta los términos vigentes en el portal de datos abiertos del Gobierno de México, [datos.gob.mx](https://datos.gob.mx/).

**Privacidad:** el nombre de algunas estaciones es el de la persona física titular del permiso. Por eso el pipeline no lee, guarda ni publica ese campo. En la muestra de `tests/datos/`, los 27 nombres detectados de ese tipo se sustituyeron por nombres ficticios («ESTACIÓN MUESTRA 01», etc.); coordenadas, permisos y precios son los originales.

---

## Arquitectura del pipeline

```text
  CRE (XML público, BOM UTF-8)
        │
        ▼
  1. EXTRAER (gasolina/extraer.py)
     • urllib con User-Agent propio, timeout y 3 reintentos exponenciales
     • Valida tamaño mínimo y XML <places> bien formado (acepta Content-Type: text/html)
     • Guarda crudos comprimidos en datos/crudos/AAAA-MM-DD/*.xml.gz (no versionados)
        │
        ▼
  2. TRANSFORMAR (gasolina/transformar.py + gasolina/ciudades.py)
     • Parseo en streaming (ET.iterparse liberando nodos en memoria)
     • Unión por place_id + validación de coordenadas y rango de precios
     • Conteo auditable de descartes por motivo y de duplicados
     • Asignación por distancia haversine (≤ 15 km) a 40 ciudades o "Resto del país"
     • Agregados por ciudad y nacional: n, mín, P25, mediana, P75, máx y promedio
     • Control de integridad: sin datos suficientes, termina con error y no carga nada
        │
        ▼
  3. CARGAR (gasolina/cargar.py)
     • Base SQLite del día con cargas idempotentes (reemplaza la fecha, no duplica)
     • Histórico compacto versionado en CSV (historico/resumen.csv en la rama datos)
        │
        ▼
  4. PUBLICAR (gasolina/tablero.py)
     • Sitio autocontenido: index.html + resumen.json + historico.csv
     • SVG propios (serie histórica y mapa de estaciones por coordenadas), sin CDN
     • Despliegue automático en GitHub Pages desde GitHub Actions
```

![Mapa de unas 15 000 estaciones coloreadas por precio de gasolina regular](capturas/gasolina-mapa.png)

---

## Modelo de datos

### Base SQLite diaria (`datos/gasolina.db`)

La base del día se regenera y admite recargas idempotentes por fecha (volver a cargar el mismo día reemplaza las filas de esa fecha dentro de una transacción):

| Tabla | Clave primaria | Contenido |
| --- | --- | --- |
| `estaciones` | `place_id` | Catálogo limpio (`cre_id`, `latitud`, `longitud`, `ciudad`, `estado`, `distancia_km`). |
| `precios_diarios` | `(fecha, place_id, tipo)` | Precio limpio por estación y combustible (`regular`, `premium`, `diesel`), con clave foránea a `estaciones`. |
| `resumen_diario` | `(fecha, ciudad, tipo)` | Estadísticos diarios (`estaciones`, `minimo`, `p25`, `mediana`, `p75`, `maximo`, `promedio`) por ciudad y `Nacional`. |
| `calidad_diaria` | `fecha` | Conteos de registros leídos, válidos, descartados por cada regla de calidad y duplicados. |

Índices creados automáticamente: `idx_estaciones_ciudad` e `idx_precios_diarios_fecha_tipo`.

El flujo diario ofrece esta base como artefacto `gasolina-sqlite` (14 días) en cada ejecución de [ETL diario](https://github.com/Gaap72/gasolina-mx/actions/workflows/diario.yml); GitHub pide iniciar sesión para descargarlo.

### Histórico compacto (`historico/resumen.csv`)

Es el único archivo que crece día a día (en la rama `datos`), con una fila por `(fecha, ciudad, tipo)`:

```csv
fecha,ciudad,tipo,estaciones,p25,mediana,p75,promedio
```

Si una fecha se procesa más de una vez, sus filas previas se reemplazan para evitar duplicados.

---

## Reglas de calidad de datos y por qué

Los archivos públicos de la CRE presentan particularidades reales que el pipeline maneja de forma explícita:

1. **Encabezado HTTP y BOM UTF-8:** el servidor suele responder `Content-Type: text/html` aunque el cuerpo sea XML y añade un BOM UTF-8 al inicio. El extractor no rechaza por `Content-Type` y el lector en streaming omite el BOM sin cargar el archivo completo en memoria.
2. **Coordenadas válidas dentro de México:** se descartan estaciones sin `<location>` o con valores no numéricos (`sin_ubicacion`), así como coordenadas fuera del rectángulo aproximado del país: latitud `14.0` a `33.0` y longitud `−119.0` a `−86.0` (`coordenadas_fuera`).
3. **Unión por `place_id`:** los registros de precio cuyo `place_id` no corresponde a una estación válida se cuentan en `sin_estacion` (y se registra el número de identificadores distintos ausentes en `estaciones_sin_catalogo`).
4. **Rango plausible de precios (`15.0` a `40.0` MXN/l por defecto, parametrizable):** los archivos reales contienen errores de captura evidentes (por ejemplo `0.01`, `1.0`, `7.1` o `89.89` MXN/l). Filtrarlos evita distorsionar promedios y mínimos, mientras se audita el conteo exacto en `precio_fuera_rango`.
5. **Tipo de combustible válido:** únicamente `regular`, `premium` y `diesel`; cualquier otro valor se contabiliza en `tipo_desconocido`.
6. **Duplicados:** si se repite un `place_id`, o un precio para la misma estación y combustible, se conserva el último y se cuenta en `estaciones_duplicadas` o `precios_duplicados`.
7. **Control de integridad antes de cargar:** si falta algún combustible a nivel nacional, o si una descarga real trae menos de 5 000 estaciones o 5 000 precios válidos, el proceso termina con error sin tocar la base, el histórico ni el tablero.
8. **Comparaciones honestas:** el cambio diario solo aparece si existe el corte del día anterior, y el de 30 días solo si hay un corte de hace 25 a 35 días. El ranking de ciudades exige al menos 5 estaciones.
9. **Percentiles y mediana exactos:** se usa interpolación lineal (método R-7) para `P25` y `P75`, junto con `statistics.median` y `statistics.fmean`.

### Resultado comprobado con la muestra real (`tests/datos/`)

Al ejecutar el pipeline sobre la muestra real incluida en el repositorio (`places_muestra.xml` y `prices_muestra.xml`):

- **Estaciones:** 300 leídas, 300 válidas (0 sin ubicación, 0 fuera de México).
- **Precios:** 735 leídos, 721 válidos, 14 descartados:
  - 12 precios sin estación en el catálogo (5 `place_id` distintos).
  - 2 precios fuera de rango (`0.01` en regular y `89.89` en premium).
  - 0 con tipo desconocido.
- **Duplicados:** 0 estaciones y 0 precios.
- **Medianas en la muestra:** regular `$23.99` (273 estaciones), premium `$28.99` (273 estaciones) y diésel `$27.00` (175 estaciones), distribuidas en 21 ciudades del catálogo más `Resto del país`.


---

## Ejecución local

Requiere **Python 3.11 o superior** (no necesita instalar paquetes para ejecutar el pipeline).

### 1. Con descarga directa desde la CRE (requiere red)

```bash
python -m gasolina ejecutar --salida sitio/
```

Opcionalmente puedes indicar rutas de histórico, base SQLite o rango de precios:

```bash
python -m gasolina ejecutar \
  --historico historico/resumen.csv \
  --bd datos/gasolina.db \
  --crudos datos/crudos \
  --precio-min 15 \
  --precio-max 40 \
  --salida sitio/
```

La fuente solo ofrece los precios vigentes, así que una descarga siempre se guarda con la fecha de hoy (hora de Mérida). `--fecha` con otro día solo se admite junto con archivos locales.

### 2. Sin red, usando archivos XML o `.xml.gz` locales

```bash
python -m gasolina ejecutar \
  --fecha 2026-05-01 \
  --places tests/datos/places_muestra.xml \
  --prices tests/datos/prices_muestra.xml \
  --historico historico/muestra.csv \
  --salida sitio/
```

### 3. Generar la página de demostración en `docs/`

```bash
python -m gasolina demo
```

Genera `docs/index.html`, `docs/resumen.json` y `docs/historico.csv` a partir de la muestra de 300 estaciones, marcada claramente como demostración. La fecha que muestra es la de **generación** de la página, no la de los precios.

---

## Automatización en GitHub Actions

Para activar la publicación, en **Settings → Pages → Build and deployment** elige **GitHub Actions** como origen (*Source*) y lanza *ETL diario y publicación* desde la pestaña **Actions**. Con ese ajuste solo se publica el artefacto del flujo diario: `docs/` es una demostración para abrir en local y no se publica sola.

El proyecto incluye dos flujos de trabajo:

- **`.github/workflows/diario.yml`:** se ejecuta cada día a las **13:00 UTC** (07:00 hora de Mérida, UTC−6) y admite ejecución manual (`workflow_dispatch`).
  - Usa `concurrency` (`cancel-in-progress: false`) para evitar que dos ejecuciones se pisen.
  - Job `etl` (único job con `contents: write`): prepara la rama `datos` (creándola huérfana con el encabezado de `historico/resumen.csv` si aún no existe), ejecuta el ETL, actualiza el CSV sin duplicar fechas, hace commit con `github-actions[bot]` y sube `sitio/` con `actions/upload-pages-artifact@v3` y la base SQLite con `actions/upload-artifact@v4`.
  - Si la fuente falla, devuelve XML inválido o trae datos insuficientes, el paso ETL termina con error y **no** toca el histórico ni publica un tablero vacío.
  - Job `deploy` (`needs: etl`, `pages: write`, `id-token: write`, entorno `github-pages`): configura y publica el artefacto con `actions/configure-pages@v5` y `actions/deploy-pages@v4`.
- **`.github/workflows/ci.yml`:** se ejecuta en cada `push` y `pull_request` con permisos `contents: read` sobre Python 3.11, 3.12 y 3.13, validando `ruff`, `pytest` y `python -m gasolina demo`.

---

## Limitaciones honestas

- **Asignación geográfica aproximada:** las estaciones se asignan a la ciudad más cercana dentro de un radio de **15 km** (haversine) respecto a 40 ciudades de referencia; no utiliza polígonos oficiales de municipios del INEGI, por lo que zonas metropolitanas amplias pueden repartir estaciones periféricas en `Resto del país`.
- **Precios autorreportados:** la CRE publica los precios reportados por los permisionarios; pueden existir retrasos o diferencias puntuales respecto al precio exhibido físicamente en la estación.
- **Corte diario único:** el tablero captura una fotografía diaria, no cambios intradía.
- **Mapa esquemático:** sitúa las estaciones por longitud y latitud sobre una retícula, sin contorno del país ni de los estados.
- **Demostración en `docs/`:** usa solo la muestra de 300 estaciones; no representa el promedio del país.

---

## Pruebas y verificación

Para ejecutar la suite de pruebas sin red y el linter (con `pytest` y `ruff` instalados, por ejemplo vía `pip install -e ".[dev]"`):

```bash
python -B -m pytest -q -p no:cacheprovider
python -m ruff check .
```

La suite verifica, entre otras cosas: cálculo haversine y límites de 15 km, reintentos y validación de XML roto/vacío/HTML y descargas cortadas simulando `urllib`, parseo en streaming con BOM UTF-8 y `.xml.gz`, descartes por cada motivo (incluidos `0.01` y `89.89`), percentiles y medianas exactos, cargas idempotentes en SQLite, histórico CSV sin fechas duplicadas, que los nombres de la fuente no lleguen a publicarse, ausencia de recursos externos, comparaciones solo entre fechas válidas, leyenda y peso del mapa, traducciones completas, rechazo de datos insuficientes sin tocar el histórico, y ejecución de la CLI.

---

## Licencia

El código fuente se distribuye bajo la [Licencia MIT](LICENSE) © 2026 Genaro Aurelio Antonio Pacheco. Esa licencia no cubre los datos: son información pública de la Comisión Reguladora de Energía (CRE); consulta [Fuente de datos y aviso legal](#fuente-de-datos-y-aviso-legal).

## Uso y atribución

Puedes usar este código bajo la licencia MIT, también en proyectos comerciales. La condición es conservar el aviso de copyright y el texto de la licencia. Si te sirve, se agradece una mención con enlace a [este repositorio](https://github.com/Gaap72/gasolina-mx).

Los archivos llevan un encabezado de autoría y un identificador de origen (`gaap72-fp-df4968c30e`) que solo sirve para reconocer copias: es texto fijo y no recopila ni envía datos. Más en [NOTICE](NOTICE) y [CITATION.cff](CITATION.cff).

---

## English

**gasolina-mx** is an automated daily ETL pipeline built with **real Mexican open data** from the Energy Regulatory Commission (**CRE**). It extracts, validates, aggregates, stores, and publishes regular, premium, and diesel fuel prices across Mexico as a self-contained static dashboard on GitHub Pages.

- **Live dashboard:** https://gaap72.github.io/gasolina-mx/
- **Repository:** https://github.com/Gaap72/gasolina-mx
- **Zero runtime dependencies:** the entire pipeline runs on Python 3.11+ standard library only (`urllib`, `xml.etree.ElementTree`, `gzip`, `sqlite3`, `statistics`, `csv`, `json`, `html`, `math`).

### Data source & disclaimer

Data is fetched from the public CRE endpoints:
- Stations catalog (`places`): `https://publicacionexterna.azurewebsites.net/publicaciones/places`
- Reported fuel prices (`prices`): `https://publicacionexterna.azurewebsites.net/publicaciones/prices`

As far as we know, CRE's functions passed to the National Energy Commission (**CNE**) in 2025. CRE is credited here because it is where this service and its permit IDs (`cre_id`) originated.

> **Disclaimer:** data from CRE; this site is not official and is not affiliated with CRE, CNE, or any other authority. The MIT license covers the **source code only**. The data is public information from its source: check the current terms on Mexico's open data portal, [datos.gob.mx](https://datos.gob.mx/), before reusing it.

**Privacy:** some stations are named after the individual who holds the permit, so the pipeline never reads, stores, or publishes station names. In the bundled sample (`tests/datos/`), the 27 such names detected were replaced with fictitious ones; coordinates, permits, and prices are the originals.

### Pipeline architecture

1. **Extract (`gasolina/extraer.py`):** downloads both XML feeds using `urllib` with a custom `User-Agent`, timeout, 3 exponential-backoff retries, minimum byte-size validation, and streaming XML verification (tolerating CRE's `Content-Type: text/html` header and UTF-8 BOM). Compresses daily raw files into `datos/crudos/YYYY-MM-DD/*.xml.gz` (git-ignored). Fails fast without writing partial outputs if the upstream source is unavailable.
2. **Transform (`gasolina/transformar.py`, `gasolina/ciudades.py`):** parses XML in streaming mode (`ET.iterparse` clearing processed nodes), joins stations and prices by `place_id`, validates coordinates within Mexico (lat `14–33`, lon `−119` to `−86`) and plausible prices (`15–40 MXN/l`, configurable), audits every discarded or duplicate record by reason, assigns each station to the nearest of 40 reference cities within 15 km (haversine) or `Resto del país`, and computes station count, min, P25, median, P75, max, and mean per city and nationwide. Before loading, an integrity check aborts the run if any fuel type is missing nationwide or if a live download has fewer than 5,000 valid stations or prices.
3. **Load (`gasolina/cargar.py`):** performs idempotent loads into SQLite (`estaciones`, `precios_diarios`, `resumen_diario`, `calidad_diaria` with indexes) and updates a compact, versionable historical CSV (`historico/resumen.csv`) without duplicating dates.
4. **Publish (`gasolina/tablero.py`):** generates a self-contained static site (`index.html`, `resumen.json`, `historico.csv`) with zero external CDNs or map tiles: national medians with 1-day and 30-day deltas (shown only when a comparable date exists), cheapest/most expensive cities (at least 5 stations), custom inline SVG historical chart, custom inline SVG station dot map with accessible color scale, sortable cities table, daily data-quality audit, UTC and Mérida (UTC−6) timestamps, light/dark mode, and ES/EN language toggle. Hovering over a map dot shows only its city and prices.

### Local usage

```bash
# Full run downloading live CRE XMLs
python -m gasolina ejecutar --salida sitio/

# Offline run using local XML or .xml.gz files
python -m gasolina ejecutar \
  --fecha 2026-05-01 \
  --places tests/datos/places_muestra.xml \
  --prices tests/datos/prices_muestra.xml \
  --historico historico/muestra.csv \
  --salida sitio/

# Generate the demo page in docs/ using the bundled 300-station sample
python -m gasolina demo
```

The source only serves current prices, so live downloads are always stored under today's date (Mérida time); a different `--fecha` is accepted only with local files.

### Automation & CI

To enable publishing, set **Settings → Pages → Source** to **GitHub Actions** and run the daily workflow from the **Actions** tab. With that setting, `docs/` is a local demo and is not published on its own.

- **`.github/workflows/diario.yml`:** runs daily at 13:00 UTC (07:00 Mérida, UTC−6) and via `workflow_dispatch`, guarded by `concurrency`. An `etl` job (with `contents: write` scoped strictly to that job) checks out/creates the orphan `datos` branch, runs the ETL, commits `historico/resumen.csv` as `github-actions[bot]` only on success, uploads `sitio/` as a Pages artifact, and offers the day's SQLite database as a downloadable artifact (`gasolina-sqlite`, 14 days, GitHub sign-in required). A separate `deploy` job (`pages: write`, `id-token: write`) publishes to GitHub Pages. If the source fails or returns too little data, neither the history nor the live dashboard is modified.
- **`.github/workflows/ci.yml`:** runs `ruff`, `pytest`, and `python -m gasolina demo` on Python 3.11, 3.12, and 3.13 with read-only permissions.

### Honest limitations

- City assignment uses a 15 km haversine radius around 40 reference cities rather than official INEGI municipal polygons.
- Prices are self-reported by stations to CRE and captured as a single daily snapshot.
- The map is schematic: stations are plotted by longitude and latitude on a grid, with no country or state outlines.
- The demo page in `docs/` covers only the bundled 300-station sample (721 valid prices out of 735, 14 discarded) and shows its generation date, not the date of the prices.

### Testing & license

```bash
python -B -m pytest -q -p no:cacheprovider
python -m ruff check .
```

The offline test suite covers haversine accuracy, city boundaries, retry/validation logic, BOM/gzip streaming, discard accounting (`0.01` and `89.89`), exact percentiles, idempotent SQLite and CSV updates, station names never being published, single-day and multi-day dashboards, complete translations, rejection of insufficient data, and CLI execution.

Source code licensed under the [MIT License](LICENSE) © 2026 Genaro Aurelio Antonio Pacheco; the license does not cover the data.

### Use and attribution

You may use this code under the MIT License, including in commercial projects, as long as you keep the copyright notice and the license text. If you find it useful, a mention linking to [this repository](https://github.com/Gaap72/gasolina-mx) is appreciated.

Files carry an authorship header and an origin identifier (`gaap72-fp-df4968c30e`) whose only purpose is to recognize copies: it is fixed text and neither collects nor sends data. See [NOTICE](NOTICE) and [CITATION.cff](CITATION.cff).
