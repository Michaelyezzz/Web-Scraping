# Arquitectura del sistema

## 1. Objetivo

Construir un sistema de adquisición, extracción y recuperación de
información sobre el catálogo de Books to Scrape, comparando métodos
de extracción deterministas y métodos basados en LLM.

## 2. Fuente de datos

- Sitio: https://books.toscrape.com/
- Documentos anunciados: 1000 libros.
- Páginas del catálogo anunciadas: 50.
- Libros por página observados: 20.
- Formato de origen: HTML.

## 3. Exploración inicial

Las pruebas realizadas mediante HTTP y Beautiful Soup permitieron
identificar los enlaces de los libros y el mecanismo de paginación
sin ejecutar JavaScript.

Resultados:

- Código HTTP del catálogo: 200.
- Enlaces encontrados en la primera página: 20.
- Enlace siguiente: catalogue/page-2.html.
- Respuesta de robots.txt: 404.
- Fichas comprobadas mediante HTTP: 5.
- Categorías distintas comprobadas: 5.

## 4. Selectores del catálogo

| Elemento | Selector CSS | Atributo |
|---|---|---|
| Enlaces de libros | article.product_pod h3 a[href] | href |
| Página siguiente | ul.pager li.next a[href] | href |

Los enlaces relativos se resolverán mediante urllib.parse.urljoin.

## 5. Política de adquisición

- Solicitudes secuenciales.
- Intervalo mínimo de un segundo entre solicitudes.
- Timeout y reintentos limitados con espera creciente.
- Respeto de Retry-After y señales de limitación.
- Navegación restringida al dominio autorizado.
- No descargar imágenes.
- Almacenar los HTML originales para su reutilización.

## 6. Arquitectura modular

| Módulo | Responsabilidad | Salida |
|---|---|---|
| M1 | Descubrimiento de URLs | urls.csv |
| M2 | Descarga de fichas HTML | HTML y crawl_log.csv |
| M3 | Extracción clásica | books_classical.csv |
| M4 | Extracción y enriquecimiento LLM | CSV y JSONL |
| M5 | Validación y robustez | Métricas de extracción |
| M6 | Construcción del corpus | Corpus A, B y C |
| M7 | Recuperación de información | Rankings |
| M8 | Evaluación de recuperación | Métricas de RI |

## 7. Riesgos identificados

Los cambios en las clases CSS, la reorganización de elementos HTML,
la ausencia de atributos y las respuestas HTTP fallidas pueden
afectar al funcionamiento del sistema.

Se utilizarán pruebas independientes, fixtures locales y mecanismos
de validación para comprobar estos escenarios.

## 8. Validaciones pendientes

- Contrastar las cinco fichas HTTP con el DOM del navegador.
- Verificar los selectores de todos los atributos.
- Revisar la documentación conjuntamente con ambos integrantes.

## 9. Comportamiento de la paginación

Durante la inspección de la primera y segunda página
se comprobó que las rutas relativas de los libros
varían según la ubicación de la página del catálogo.

Por ello, las URLs se resolverán mediante urljoin,
utilizando la URL de la página actual como base.

En la página 50 se comprobó la ausencia del elemento
li.next, lo que permite identificar el final del catálogo
sin construir artificialmente las URLs de paginación.

Se mantendrá un conjunto de URLs visitadas para evitar
ciclos y procesamiento duplicado.
