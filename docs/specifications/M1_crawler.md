# M1 - Crawler

## 1. Responsables

- Desarrollador: integrante A.
- Revisor: integrante B.
- Estado: borrador pendiente de revisión conjunta.

## 2. Propósito

Recorrer las páginas del catálogo de Books to Scrape y descubrir
las URLs únicas de las fichas individuales de los libros.

## 3. Entradas

- URL inicial: https://books.toscrape.com/
- Tiempo de espera entre solicitudes: mínimo 1 segundo.
- Timeout: 15 segundos.
- Número máximo de reintentos: 3.

## 4. Salidas

- data/processed/urls.csv
- data/raw/catalogue/: HTML original de las páginas del catálogo.
- data/processed/crawler_report.json

### Estructura de urls.csv

| Campo | Tipo | Descripción |
|---|---|---|
| doc_id | String | SHA-256 de la URL normalizada |
| source_url | String | URL absoluta de la ficha |
| catalogue_url | String | URL del catálogo donde fue descubierta |
| discovered_at | Datetime UTC | Fecha de descubrimiento en ISO 8601 |

## 5. Interfaces

El módulo M2 utilizará urls.csv como entrada para descargar
las fichas individuales de los libros.

El identificador doc_id permanecerá estable durante todas
las etapas del sistema.

## 6. Selectores CSS

- Enlaces de libros: article.product_pod h3 a[href]
- Página siguiente: ul.pager li.next a[href]

## 7. Comportamiento esperado

1. Inicializar una cola con la URL principal.
2. Mantener un conjunto de páginas visitadas.
3. Obtener la siguiente página pendiente.
4. Validar la respuesta HTTP y su tipo de contenido.
5. Almacenar los bytes originales del HTML del catálogo.
6. Extraer las URLs de las fichas individuales.
7. Resolver enlaces relativos usando la URL de la página actual.
8. Normalizar URLs sin eliminar parámetros significativos.
9. Descartar enlaces duplicados, inválidos o fuera del alcance.
10. Generar un identificador estable para cada ficha.
11. Agregar la siguiente página a la cola si existe y no fue visitada.
12. Finalizar cuando no existan páginas pendientes.
13. Generar el manifiesto CSV y el reporte de ejecución.

## 8. Restricciones

- Utilizar únicamente el dominio books.toscrape.com.
- No descargar imágenes ni fichas individuales.
- No recorrer páginas de categorías innecesarias.
- No construir artificialmente las URLs de los libros.
- No construir artificialmente las URLs de paginación.
- Realizar solicitudes secuenciales.
- Mantener una pausa mínima de un segundo.
- Respetar Retry-After y otras señales de limitación.

## 9. Manejo de errores

- Aplicar reintentos limitados con espera creciente para
  errores transitorios.
- Registrar respuestas HTTP fallidas.
- Registrar enlaces inválidos y externos.
- Evitar ciclos de paginación.
- Rechazar respuestas que no contengan HTML.
- No seguir redirecciones fuera del alcance autorizado.
- Conservar los resultados parciales y reportar una ejecución
  incompleta cuando no sea posible recorrer todo el catálogo.

## 10. Criterios de aceptación

- Recorrer el catálogo hasta su última página.
- Obtener URLs absolutas, únicas y dentro del alcance.
- Generar identificadores estables y únicos.
- Guardar las páginas originales del catálogo.
- Finalizar correctamente ante ausencia del enlace next.
- Finalizar ante ciclos de paginación.
- Reportar páginas recorridas, URLs únicas, duplicados y errores.
- Contrastar los resultados con los 1000 libros anunciados
  y justificar cualquier diferencia.

## 11. Casos de prueba

| ID | Caso | Resultado esperado |
|---|---|---|
| CP01 | Enlaces relativos | URLs absolutas correctas |
| CP02 | Página sin next | Finalización del recorrido |
| CP03 | Enlace duplicado | Una sola entrada en el CSV |
| CP04 | Ciclo de paginación | Finalización sin bucle infinito |
| CP05 | Enlace externo | Enlace descartado |
| CP06 | Respuesta HTTP fallida | Error registrado |
| CP07 | Misma URL en dos ejecuciones | Mismo doc_id |
| CP08 | Respuesta no HTML | Respuesta rechazada |

Las pruebas automatizadas utilizarán fixtures locales y mocks,
sin realizar solicitudes masivas a Internet.
