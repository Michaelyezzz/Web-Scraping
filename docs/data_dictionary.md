# Diccionario de datos

## Esquema de extracción

Los extractores clásico y LLM utilizarán el mismo esquema de datos.

| Campo | Tipo | Fuente |
|---|---|---|
| doc_id | String | Identificador generado desde la URL normalizada |
| book_id | String | Fila UPC de la tabla HTML |
| title | String | .product_main h1 |
| category | String | ul.breadcrumb li:nth-child(3) a |
| description | String nullable | #product_description + p |
| price | Decimal | Fila Price (incl. tax) |
| currency | String ISO | Símbolo monetario del precio |
| rating | Integer nullable | .product_main .star-rating |
| available_stock | Integer nullable | .product_main .availability |
| number_of_reviews | Integer | Fila Number of reviews |
| image_url | String | #product_gallery img[src] |
| source_url | String | Manifiesto de URLs |
| scraped_at | Datetime UTC | Fecha de procesamiento |

## Reglas de normalización

- Conservar los identificadores como cadenas.
- Normalizar los espacios en blanco.
- Convertir el precio a decimal.
- Representar la moneda observada como GBP.
- Convertir One, Two, Three, Four y Five a enteros del 1 al 5.
- Extraer la cantidad numérica del texto de disponibilidad.
- Convertir las URLs relativas en absolutas.
- Representar los valores ausentes mediante campos vacíos en CSV.
- Diferenciar los valores nulos del valor cero.
- No completar información ausente mediante suposiciones.
- Utilizar codificación UTF-8.

## Supuestos de extracción

Los selectores dependen de la estructura HTML observada.
La extracción de las filas de Product Information se realizará
mediante sus encabezados, evitando depender de posiciones fijas.

Los selectores serán verificados sobre fichas adicionales durante
la implementación y revisión del módulo M3.
