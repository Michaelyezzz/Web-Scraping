# M3 - Extractor clásico

## 1. Responsables

- Desarrollador: integrante A.
- Revisor: integrante B.
- Estado: borrador pendiente de revisión conjunta.

## 2. Propósito

Extraer de manera determinista los atributos bibliográficos y comerciales de
las fichas HTML locales de Books to Scrape mediante Beautiful Soup, sin utilizar
modelos de lenguaje (LLM) ni realizar solicitudes HTTP, generando el archivo
estructurado `books_classical.csv` para las etapas de validación y corpus
(M5 y M6). M4 realizará su extracción de forma independiente a partir del HTML,
compartiendo únicamente el contrato de datos.

## 3. Entradas

- Archivos HTML locales de fichas individuales de libros (en `bytes`,
  descargados previamente por M2).
- Metadatos de entrada por ficha provenientes de M1/M2:
  - `doc_id`: identificador SHA-256 generado en M1.
  - `source_url`: URL absoluta de la ficha según `urls.csv`.
  - `final_url`: URL final efectiva tras posibles redirecciones en M2 (usada
    como base para resolver enlaces relativos dentro de la ficha).

## 4. Salidas

- `data/processed/books_classical.csv` (codificación UTF-8).
- Registro de incidencias y métricas de extracción (por ejemplo,
  `data/processed/classical_scraper_report.json` o estructura equivalente en
  memoria/disco):
  - Cantidad de fichas procesadas y filas emitidas.
  - Errores registrados por campo y por `doc_id`.
  - UPC (`book_id`) duplicados detectados.

### Estructura y tipos de `books_classical.csv`

| Campo | Tipo lógico | Formato en CSV | Nullable | Origen |
|---|---|---|---|---|
| `doc_id` | `str` | Cadena hexadecimal (64 chars) | No | Manifiesto M1/M2 |
| `book_id` | `str` | Cadena (UPC sin conversión numérica) | Sí | Tabla Product Information (`UPC`) |
| `title` | `str` | Texto normalizado | Sí | `.product_main h1` |
| `category` | `str` | Texto normalizado | Sí | `ul.breadcrumb li:nth-child(3) a` |
| `description` | `str` | Texto normalizado | Sí | `#product_description + p` |
| `price` | `Decimal` | Decimal serializado (ej. `51.77`) | Sí | Tabla Product Information (`Price (incl. tax)`) |
| `currency` | `str` | Código ISO (ej. `GBP`) | Sí | Símbolo monetario de `Price (incl. tax)` |
| `rating` | `int` | Entero `1` a `5` | Sí | `.product_main .star-rating` |
| `available_stock` | `int` | Entero `>= 0` | Sí | `.product_main .availability` |
| `number_of_reviews` | `int` | Entero `>= 0` | Sí | Tabla Product Information (`Number of reviews`) |
| `image_url` | `str` | URL absoluta | Sí | `#product_gallery img[src]` resuelto con `urljoin` |
| `source_url` | `str` | URL absoluta | No | Manifiesto M1/M2 |
| `scraped_at` | `datetime` (UTC) | ISO 8601 UTC | No | Reloj del sistema al procesar la ficha |

> [!IMPORTANT]
> **Representación de nulos vs. cero**: En Python los valores ausentes o
> inválidos se representan como `None` y se serializan en CSV como campos
> vacíos (`""`). Un valor real igual a cero (por ejemplo, `available_stock = 0`
> o `number_of_reviews = 0`) debe serializarse como `"0"` y nunca confundirse con
> un campo vacío.

## 5. Selectores CSS y reglas de extracción

| Atributo | Selector / Mecanismo | Regla de normalización |
|---|---|---|
| `title` | `.product_main h1` | Colapsar espacios y saltos de línea (`" ".join(text.split())`). |
| `category` | `ul.breadcrumb li:nth-child(3) a` | Normalizar espacios en blanco. |
| `description` | `#product_description + p` | Normalizar espacios en blanco; `None` si no existe `#product_description`. |
| `rating` | `.product_main .star-rating` | Mapear clase CSS: `One`→`1`, `Two`→`2`, `Three`→`3`, `Four`→`4`, `Five`→`5`. |
| `available_stock` | `.product_main .availability` | Extraer entero de `In stock (N available)`; `0` si indica explícitamente agotado sin cantidad; `None` si ausente o no interpretable. |
| `image_url` | `#product_gallery img[src]` | Resolver con `urllib.parse.urljoin(base_url, src)` usando `final_url` (o `source_url` si `final_url` es nulo/vacío). No descargar la imagen. |
| `book_id` | Tabla `Product Information` (`th` = `UPC`) | Conservar exactamente como `str` (normalizando espacios extremos). |
| `price` / `currency` | Tabla `Product Information` (`th` = `Price (incl. tax)`) | Mapear símbolo (`£`→`GBP`, `$`→`USD`, `€`→`EUR`) y parsear monto con `decimal.Decimal` (nunca `float`). |
| `number_of_reviews` | Tabla `Product Information` (`th` = `Number of reviews`) | Convertir a `int`; diferenciar `0` de valor ausente/no numérico. |

> [!NOTE]
> Las filas de `Product Information` deben localizarse buscando por el texto
> normalizado del encabezado `<th>` y leyendo su `<td>` adyacente, evitando
> depender de índices fijos de fila.

## 6. Interfaz con M2

M3 se desacopla del almacenamiento específico de M2 mediante un contrato de
entrada en memoria por ficha y un adaptador que leerá el manifiesto de M2 una
vez cerrado el acuerdo con el integrante B:

```python
@dataclass(frozen=True)
class DownloadedPageInput:
    doc_id: str
    source_url: str
    final_url: str | None
    html_bytes: bytes
```

- La función principal de extracción por ficha recibirá `DownloadedPageInput`
  (o los parámetros equivalentes `html_bytes: bytes`, `doc_id: str`,
  `source_url: str`, `final_url: str | None = None`) y retornará el registro
  extraído junto con la lista de errores de campo detectados.
- `html_bytes` se pasa directamente a Beautiful Soup como `bytes` para respetar
  la codificación original declarada por el documento sin asumir UTF-8 previo.
- `final_url` (o `source_url` como respaldo) se utiliza como URL base al resolver
  `image_url`.

> [!WARNING]
> **Acuerdos pendientes con el integrante B (M2)**:
> Los siguientes elementos de integración **no están aprobados todavía** y deben
> acordarse conjuntamente antes de implementar el adaptador de lectura de M2:
> 1. Valores exactos de la columna `status` en `crawl_log.csv` para distinguir
>    fichas descargadas válidas de fallidas o omitidas.
> 2. Ubicación definitiva del archivo `crawl_log.csv`.
> 3. Formato y convención de rutas de `html_path` (relativa al proyecto,
>    relativa a `data/raw/`, o absoluta).

## 7. Comportamiento esperado

1. Recibir la colección de fichas descargadas (`html_bytes`, `doc_id`,
   `source_url`, `final_url`).
2. Emitir **una fila por ficha válida** procesada, incluso cuando uno o más
   campos opcionales o esperados estén ausentes o fallen al parsearse.
3. Conservar `doc_id` y `source_url` sin alterarlos.
4. Extraer cada atributo mediante Beautiful Soup y las reglas de normalización
   definidas en la sección 5.
5. Generar `scraped_at` en UTC (formato ISO 8601) al momento de procesar la
   ficha.
6. Registrar errores granulares por campo (`doc_id`, campo afectado, motivo y
   fragmento/valor observado) sin abortar el procesamiento del resto de campos
   ni del lote.
7. Detectar y reportar `book_id` (UPC) duplicados entre fichas procesadas **sin
   eliminar ni fusionar registros** en `books_classical.csv`.
8. Escribir `books_classical.csv` en UTF-8 con encabezado explícito y valores
   `None` representados como campos vacíos.

## 8. Restricciones

- No utilizar LLM ni heurísticas probabilísticas.
- No completar información ausente mediante suposiciones o valores por defecto
  inventados.
- No realizar solicitudes HTTP ni descargar imágenes.
- No convertir `book_id` (UPC) a entero ni `price` a `float`.
- No modificar archivos de M1 ni de M2.

## 9. Ejemplos

### Entrada (contrato M2)

```text
doc_id:     "a1b2c3..." (64 hex)
source_url: "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
final_url:  "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html"
html_bytes: b"""
  <ul class="breadcrumb">
    <li><a href="../../index.html">Home</a></li>
    <li><a href="../category/books_1/index.html">Books</a></li>
    <li><a href="../category/books/poetry_23/index.html">Poetry</a></li>
    <li class="active">A Light in the Attic</li>
  </ul>
  <div id="product_gallery"><img src="../../media/cache/fe/72/fe72f0532301ec28892ae79a629a293c.jpg"/></div>
  <div class="product_main">
    <h1>A Light in the Attic</h1>
    <p class="star-rating Three"></p>
    <p class="instock availability">In stock (22 available)</p>
  </div>
  <div id="product_description"></div><p>It's hard to imagine...</p>
  <table class="table table-striped">
    <tr><th>UPC</th><td>a897fe39b1053632</td></tr>
    <tr><th>Price (incl. tax)</th><td>\xc2\xa351.77</td></tr>
    <tr><th>Number of reviews</th><td>0</td></tr>
  </table>
"""
```

### Salida esperada en `books_classical.csv`

```csv
doc_id,book_id,title,category,description,price,currency,rating,available_stock,number_of_reviews,image_url,source_url,scraped_at
a1b2c3...,a897fe39b1053632,A Light in the Attic,Poetry,It's hard to imagine...,51.77,GBP,3,22,0,https://books.toscrape.com/media/cache/fe/72/fe72f0532301ec28892ae79a629a293c.jpg,https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html,2026-12-30T16:49:33+00:00
```

Si en otra ficha `#product_description` estuviera ausente, el campo
`description` se almacenaría vacío (`...Poetry,,51.77...`), mientras que
`number_of_reviews` igual a cero permanece como `0`.

## 10. Manejo de errores

- **Campo ausente o selector sin coincidencia**: asignar `None` al campo,
  registrar incidencia indicando `doc_id` y nombre del campo, y continuar con el
  resto de la ficha.
- **Formato inválido** (ej. precio no convertible a `Decimal`, rating con clase
  desconocida, `Number of reviews` no entero): asignar `None` al campo,
  registrar error de parseo por campo y no interrumpir el lote.
- **URL de imagen inválida o vacía**: asignar `None` a `image_url` y registrar
  error de campo.
- **HTML vacío o no interpretable**: registrar error a nivel de ficha; no emitir
  datos inventados.
- **UPC duplicado**: emitir ambas filas en `books_classical.csv` y agregar el
  UPC duplicado (junto con los `doc_id` involucrados) al reporte de incidencias.

## 11. Criterios de aceptación

- Produce exactamente el esquema de 13 columnas definido en `docs/data_dictionary.md`.
- Procesa HTML en `bytes` sin realizar peticiones HTTP ni descargar imágenes.
- Mantiene `book_id` como cadena y `price` como `Decimal`.
- Diferencia explícitamente `0` de `None` (campo vacío en CSV).
- Resuelve `image_url` relativa usando `final_url` (o `source_url` en su defecto).
- Conserva `doc_id` y `source_url` del manifiesto y genera `scraped_at` en UTC.
- Registra errores por campo y reporta UPC duplicados sin eliminar filas.
- Pasa todas las pruebas unitarias sobre fixtures locales sin depender de M2 ni de Internet.

## 12. Casos de prueba

| ID | Caso | Resultado esperado |
|---|---|---|
| CP01 | Ficha completa estándar | Los 13 campos extraídos con tipos correctos (`Decimal`, `int`, `str`, UTC). |
| CP02 | Campo opcional ausente (ej. sin `#product_description`) | Fila emitida con `description = None` (vacío en CSV) y error de campo registrado. |
| CP03 | Diferenciación entre cero y ausente | `number_of_reviews = 0` se serializa como `"0"`; campo ausente como `""`. |
| CP04 | UPC con ceros a la izquierda o alfanumérico | `book_id` conservado íntegro como `str`. |
| CP05 | Resolución de `image_url` relativa con `final_url` | URL absoluta correcta sin descargas HTTP. |
| CP06 | Filas de `Product Information` en orden distinto | Extracción correcta por texto de `<th>`. |
| CP07 | Precio o disponibilidad malformados | Campo afectado en `None`, error registrado por campo, resto de la fila conservado. |
| CP08 | UPC duplicado en dos fichas distintas | Ambas filas conservadas en `books_classical.csv` y duplicado reportado. |
| CP09 | `html_bytes` en codificación no UTF-8 (ej. Latin-1) | Decodificación correcta desde `bytes` sin pérdida de caracteres. |
| CP10 | Mapeo de valoraciones `One` a `Five` y clase desconocida | Enteros `1..5` para válidas y `None` + error para clase desconocida. |
