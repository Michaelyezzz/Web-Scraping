# M2 - Descarga de fichas

## Responsable e interfaz

- Desarrollador: integrante B.
- Revisor: integrante A.
- Entrada: `data/processed/urls.csv` con `doc_id` y `source_url`.
- Ejecución: `python -m src.downloader`.
- Salidas: HTML originales en `data/raw/books/<doc_id>.html` y
  `data/processed/crawl_log.csv`.

## Comportamiento

- Solo acepta URLs HTTPS de fichas bajo `books.toscrape.com`.
- Ejecuta solicitudes secuenciales con pausa mínima de un segundo, timeout de
  15 segundos y hasta tres reintentos para errores transitorios.
- Respeta `Retry-After`; detiene la adquisición ante una espera excesiva o un
  HTTP 429 persistente.
- No guarda respuestas no-200, contenido no HTML ni cuerpos vacíos.
- Escribe el HTML de forma atómica y conserva los bytes sin decodificarlos.
- Reanuda sin descargar archivos registrados como válidos si tamaño y SHA-256
  del archivo coinciden.
- Conserva tanto éxitos como fallos en el log.

## Esquema de `crawl_log.csv`

`doc_id`, `source_url`, `final_url`, `status`, `http_status`, `fetched_at`
(UTC), `elapsed_ms`, `bytes`, `html_path`, `sha256`, `error`.

La cobertura reportada es `(descargados + reutilizados válidos) / URLs del
manifiesto`. Las pruebas automatizadas usan sesiones simuladas para timeout,
HTTP 404, HTTP 429, contenido no HTML, escritura fallida y reanudación.
