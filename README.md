# Web Scraping - Books to Scrape

Proyecto académico para descubrir y descargar las fichas de Books to Scrape,
comparar extracción determinista y extracción con LLM, y evaluar su uso en
recuperación de información. Los HTML locales son la fuente de los experimentos;
los módulos posteriores no deben volver a descargar las páginas.

## Requisitos

- Python 3.10 o posterior.
- Dependencias fijadas en `requirements.txt`.
- Para M4: Ollama instalado y un modelo local disponible. No se requiere una
  API remota ni una suscripción de pago.

## Instalación y pruebas

```powershell
python -m pip install -r requirements.txt
python -m pytest -q
```

Las pruebas usan fixtures, sesiones simuladas y respuestas LLM simuladas; no
hacen descargas masivas ni requieren Ollama.

## M2: descargar fichas

Primero debe existir `data/processed/urls.csv`, generado por M1. Ejecuta:

```powershell
python -m src.downloader
```

Las solicitudes son secuenciales, con pausa mínima de un segundo, timeout y
reintentos limitados. Si el servidor devuelve `Retry-After` excesivo o persiste
un HTTP 429, el proceso se detiene en vez de eludir la limitación. La ejecución
se puede reanudar: los HTML ya descargados se reutilizan solo si su tamaño y
SHA-256 coinciden con el log.

Salidas:

- `data/raw/books/<doc_id>.html`: bytes originales de cada ficha válida.
- `data/processed/crawl_log.csv`: resultado, tiempos, hashes y fallos por URL.

El reporte de M2 imprime la cobertura como HTML válidos adquiridos dividido
por URLs únicas del manifiesto.

## M4: extracción LLM y enriquecimiento

M4 consume `data/processed/sample_50.csv` (una columna `doc_id` por fila),
`urls.csv` y los HTML descargados por M2. La muestra debe ser la misma muestra
fija y previamente acordada para la evaluación. Inicia Ollama y selecciona un
modelo local instalado, por ejemplo:

```powershell
ollama pull qwen2.5:7b
python -m src.llm_extractor --model qwen2.5:7b
```

El extractor registra un prompt para atributos literales y otro para
enriquecimiento semántico. Trata el HTML como datos no confiables, valida tipos,
rangos y evidencias contra la fuente, y conserva errores sin inventar valores.
Se permiten dos intentos por solicitud; si el modelo falla, se conserva una
fila por documento con sus errores.

Salidas bajo `data/processed/`:

- `books_llm.csv`: esquema común con el extractor clásico.
- `llm_evidence.jsonl`: valor/evidencia por campo, errores, tokens, latencia y
  reintentos.
- `books_enriched.jsonl`: temas, palabras clave y público probable con evidencia.
- `llm_run_metadata.json`: modelo/configuración y plantillas de prompts.
- `llm_prompts.jsonl`: prompts completos por documento para reproducibilidad.

## Estado de esta rama

Este workspace reúne M1-M5 desde las ramas de crawler, extracción clásica y
validación, además de las implementaciones M2/M4 descritas arriba. M3 ya tiene
el extractor por ficha, pero su adaptador para leer el manifiesto/log de M2
todavía requiere acordar la interfaz entre ambos módulos. M4 necesita la muestra
fija y los HTML de M2; M5 necesita las salidas de M3/M4 y las anotaciones del
gold standard.

Consulta [la arquitectura](docs/architecture.md), el
[diccionario de datos](docs/data_dictionary.md) y las
[especificaciones de M1](docs/specifications/M1_crawler.md),
[M2](docs/specifications/M2_downloader.md),
[M3](docs/specifications/M3_classical_scraper.md),
[M4](docs/specifications/M4_llm_extractor.md) y
[M5](docs/specifications/M5_validation.md).