# M4 - Extracción mediante LLM

## Responsable e interfaz

- Desarrollador: integrante B.
- Revisor: integrante A.
- Entrada: muestra fija `data/processed/sample_50.csv`, `urls.csv` y HTML local
  de M2 (`data/raw/books/<doc_id>.html`).
- Ejecución: `python -m src.llm_extractor --model <modelo-local>`.
- Proveedor predeterminado: Ollama local, sin API remota ni suscripción.

## Extracción literal

Solicita `book_id`, `title`, `category`, `description`, `price`, `currency`,
`rating`, `available_stock`, `number_of_reviews` e `image_url`. El modelo debe
devolver `value` y un fragmento literal `evidence` para cada campo. El código
valida estructura JSON, tipos, rangos, evidencia presente en el HTML y la
relación entre evidencia y valor. Las URLs relativas de imagen se resuelven con
la URL de origen; `doc_id`, `source_url` y `scraped_at` se agregan por código.

La validación es por campo: campos válidos se conservan, los inválidos quedan
vacíos y el detalle se registra en `llm_evidence.jsonl`. Si falla el modelo se
conserva una fila por documento. Se permiten hasta dos intentos por solicitud.

## Enriquecimiento semántico

Sobre título y descripción locales solicita tema principal, temas secundarios,
palabras clave y público probable. Cada inferencia requiere evidencia textual
en esas fuentes; inferencias y campos literales se mantienen separados en
`books_enriched.jsonl`.

## Salidas y reproducibilidad

- `data/processed/books_llm.csv`: mismo esquema de M3.
- `data/processed/llm_evidence.jsonl`: evidencias, validación y errores por
  documento, incluyendo latencia y uso de tokens cuando el proveedor los
  informa.
- `data/processed/books_enriched.jsonl`: inferencias y su evidencia.
- `data/processed/llm_run_metadata.json`: modelo, configuración, plantilla
  exacta de los prompts y datos de ejecución.
- `data/processed/llm_prompts.jsonl`: prompts completos usados para cada ficha.

El HTML se introduce como contenido no confiable y nunca como instrucciones.
Las pruebas usan un proveedor simulado; CI no necesita un modelo ni una
conexión de red.
