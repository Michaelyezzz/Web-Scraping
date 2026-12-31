# M5 - Evaluación de calidad y robustez

## 1. Responsables

- Desarrollador: integrante A.
- Revisor: integrante B.
- Estado: borrador; las reglas de normalización y las interfaces con los registros de M3 y M4 son **propuestas pendientes de revisión conjunta**.

## 2. Propósito

Evaluar de forma determinista, reproducible y comparativa la calidad de extracción (exactitud, completitud, evidencia), la eficiencia (latencia y costo API) y la robustez ante perturbaciones del HTML de los extractores M3 (clásico) y M4 (LLM) sobre Books to Scrape.

M5 está diseñado para desarrollarse y probarse de forma independiente utilizando datos sintéticos de prueba, sin requerir el gold standard real ni las implementaciones finales de M3 o M4.

## 3. Entradas

- **Gold standard** (`gold_records`):
  - Evaluación principal: **50 documentos** alineados por `doc_id` con los **10 campos evaluados** ($50 \times 10 = 500$ comparaciones por método).
  - Evaluación de robustez: **10 documentos** (mismas 10 fichas en versión original y modificada, evaluadas contra el mismo gold standard y con extractores congelados).
- **Resultados de M3 y M4** (alineados por `doc_id`):
  - Registros extraídos con los 10 atributos evaluados.
  - Errores de ejecución registrados por documento.
  - Métricas de eficiencia por documento (latencia en ms/s y costo API en USD cuando sea medible).
- **Anotaciones de evidencia** (opcional/parcial según disponibilidad):
  - Estado de evidencia por `(doc_id, campo)`: `valid_evidence`, `no_evidence` o `not_evaluated`.

### Campos evaluados (10)

`book_id`, `title`, `category`, `description`, `price`, `currency`, `rating`, `available_stock`, `number_of_reviews`, `image_url`.

> [!NOTE]
> `doc_id` se utiliza como clave de alineación entre el gold standard y los resultados de cada extractor; `source_url` y `scraped_at` no forman parte de los 10 atributos evaluados.

## 4. Salidas

- Reporte estructurado de evaluación (por ejemplo, `data/processed/validation_report.json` o estructura equivalente en memoria):
  - Resumen por extractor (`M3`, `M4`): exactitud global, exactitud sobre presentes, completitud, conteos por categoría de comparación (`correct`, `omission`, `wrong_value`, `invented_value`, `invalid_value`), errores de ejecución, documentos ausentes, `doc_id` duplicados y documentos adicionales.
  - Métricas desglosadas por cada uno de los 10 campos.
  - Métricas de evidencia: conteos de `valid_evidence`, `no_evidence`, `not_evaluated`, cobertura de evaluación y tasa de valores sin evidencia.
  - Métricas de eficiencia: latencia media y mediana, costo API total y medio por documento, y conteo de mediciones disponibles vs. ausentes.
  - Métricas de robustez: `Accuracy_original`, `Accuracy_modificado` y `Delta Accuracy` por método.

## 5. Interfaces propuestas con M3 y M4

> [!IMPORTANT]
> **Propuesta pendiente de revisión conjunta**: las estructuras de entrada descritas a continuación son propuestas de contrato para desacoplar M5 de M3 y M4 y deben acordarse con el integrante B antes de la integración final.

```python
@dataclass(frozen=True)
class EvaluationRecordInput:
    """Registro normalizable proveniente de M3 o M4 para evaluación."""
    doc_id: str
    fields: dict[str, Any]  # Los 10 campos evaluados
    execution_error: str | None = None
    latency_ms: float | None = None
    api_cost_usd: float | None = None

@dataclass(frozen=True)
class EvidenceAnnotation:
    """Anotación de respaldo documental para una celda (doc_id, field)."""
    doc_id: str
    field: str
    status: Literal["valid_evidence", "no_evidence", "not_evaluated"]
```

- Si un extractor entrega múltiples registros con el mismo `doc_id`, M5 debe **detectar y reportar el `doc_id` duplicado** (conservando la incidencia en el reporte) y aplicar una política determinista explícita (por ejemplo, usar la primera ocurrencia para la matriz de 500 comparaciones y registrar los duplicados aparte).
- Si un extractor entrega `doc_id` que no pertenecen al conjunto de 50 documentos del gold standard, M5 debe **reportarlos como documentos adicionales** sin incluirlos en las 500 comparaciones.
- Si un `doc_id` del gold standard no aparece en la salida del extractor, M5 debe **reportarlo y conservarlo en la lista de documentos ausentes**, manteniendo igualmente sus 10 comparaciones dentro del total de 500 (tratando los valores del extractor como `None`).

## 6. Reglas de normalización (Propuesta pendiente de revisión conjunta)

Ambos extractores (`M3` y `M4`) se someten exactamente a las mismas reglas de normalización antes de comparar contra el gold standard. **Los valores inválidos nunca se convierten silenciosamente en `None`.**

| Campo | Regla de normalización y validación |
|---|---|
| `book_id` | Conservar como `str`, recortando espacios extremos (`strip()`). Preservar ceros iniciales. Vacío (`""`) se trata como `None`. |
| `title`, `category`, `description` | Colapsar espacios y saltos de línea (`" ".join(str(v).split())`). Cadena vacía tras normalizar se trata como `None`. |
| `price` | Parsear mediante `decimal.Decimal` (aceptando `Decimal`, `int` o `str` numérico válido). Debe ser `>= 0`. Valores no numéricos, `NaN`, `Infinity` o negativos se marcan como **inválidos** (`invalid_value`). |
| `currency` | Normalizar texto a mayúsculas y mapear símbolos conocidos (`£`→`GBP`, `$`→`USD`, `€`→`EUR`). Códigos distintos de 3 letras alfabéticas se marcan como **inválidos**. |
| `rating` | Entero exacto en el rango `[1, 5]` (no aceptar booleanos ni flotantes con parte decimal). Fuera de rango o no entero → **inválido**. |
| `available_stock` | Entero exacto `>= 0`. Diferenciar `0` de `None`. Negativos, decimales o no enteros → **inválido**. |
| `number_of_reviews` | Entero exacto `>= 0`. Diferenciar `0` de `None`. Negativos, decimales o no enteros → **inválido**. |
| `image_url` | Validar como URL absoluta (`http` o `https` con `netloc` no vacío) mediante `urllib.parse.urlsplit`. Normalizar esquema y host a minúsculas, conservar ruta y parámetros significativos (`query`) y descartar fragmento. URLs relativas o malformadas → **inválidas**. |

## 7. Reglas de evaluación y fórmulas

Para cada par `(doc_id, campo)` de los $N \times 10$ ($50 \times 10 = 500$ en evaluación principal):

### Clasificación de cada comparación `(gold, pred)`

1. **`correct` (Correcto)**:
   - `gold is None` y `pred is None` (coincidencia nulo/nulo), **o**
   - `gold is not None`, `pred` válido y `norm(gold) == norm(pred)` (respetando que `0 == 0` y `0 != None`).
2. **`omission` (Omisión)**:
   - `gold is not None` y `pred is None` (incluye documentos ausentes del resultado del extractor).
3. **`wrong_value` (Valor erróneo)**:
   - `gold is not None` y `pred is not None`, cuando `pred` es inválido o `norm(gold) != norm(pred)`.
4. **`invented_value` (Valor inventado)**:
   - `gold is None` y `pred is not None` (tanto si `pred` es sintácticamente válido como si es inválido).

Adicionalmente, todo `pred` que incumpla la validación de tipo/rango de la sección 6 incrementa el contador `invalid_values` (sin transformarse en `None`).

### Fórmulas de calidad

Sea $T = N_{\text{docs}} \times 10$ el total de comparaciones ($500$ para 50 documentos), $P = |\{(d, c) : \text{gold}(d, c) \neq \text{None}\}|$ el total de campos presentes en el gold standard, y $P_{\text{campo}}(c) = |\{d : \text{gold}(d, c) \neq \text{None}\}|$:

- **Exactitud global**:
  $$\text{Accuracy}_{\text{global}} = \frac{\text{correct}}{T}$$
- **Exactitud por campo $c$**:
  $$\text{Accuracy}(c) = \frac{\text{correct}(c)}{N_{\text{docs}}}$$
- **Exactitud sobre campos presentes**:
  $$\text{Accuracy}_{\text{presentes}} = \frac{\text{correct}_{\text{gold} \neq \text{None}}}{P}$$
- **Completitud sobre campos presentes** (diferenciada de exactitud: mide entrega de un valor no nulo cuando `gold` es no nulo, sea correcto o erróneo):
  $$\text{Completeness} = \frac{|\{(d, c) : \text{gold}(d, c) \neq \text{None} \land \text{pred}(d, c) \neq \text{None}\}|}{P}$$

### Manejo de denominadores iguales a cero

Si cualquier denominador ($T$, $N_{\text{docs}}$, $P$, $P_{\text{campo}}(c)$, o el denominador de evidencia/eficiencia) es igual a `0`, la métrica correspondiente debe retornar `None` (`null` en JSON, campo vacío en CSV) y nunca lanzar `ZeroDivisionError` ni sustituir por `0.0` o `1.0`.

## 8. Evaluación de evidencia

M5 distingue explícitamente tres estados de evidencia para los valores emitidos por un extractor:

- **`valid_evidence`**: el valor emitido cuenta con respaldo verificable en el HTML fuente.
- **`no_evidence`**: el valor emitido carece de respaldo en el HTML fuente. **No debe confundirse con `invented_value`**: un valor puede tener `gold = None` (inventado) y además `no_evidence`, o coincidir con el gold por azar/conocimiento previo sin respaldo en el HTML.
- **`not_evaluated`**: la evidencia de esa celda aún no ha sido evaluada.

Sea $E_{\text{eval}} = |\text{celdas con } \texttt{valid\_evidence}| + |\text{celdas con } \texttt{no\_evidence}|$ el denominador explícito de la tasa de valores sin evidencia:

- **Tasa de valores sin evidencia**:
  $$\text{NoEvidenceRate} = \frac{|\text{celdas con } \texttt{no\_evidence}|}{E_{\text{eval}}}$$
  (retorna `None` si $E_{\text{eval}} = 0$).
- **Cobertura de evaluación de evidencia**:
  $$\text{EvidenceCoverage} = \frac{E_{\text{eval}}}{T}$$
  (reportando también el número absoluto de celdas `not_evaluated`).

## 9. Evaluación de eficiencia

Para cada método (`M3`, `M4`):

- **Latencia**: calcular media (`mean`) y mediana (`median`) únicamente sobre los documentos con medición de latencia disponible (`latency_ms is not None`), reportando explícitamente `latency_available_count` y `latency_missing_count`.
- **Costo API**: calcular costo total y costo medio por documento sobre los documentos con medición de costo disponible (`api_cost_usd is not None`), reportando `cost_available_count` y `cost_missing_count` (para M3, normalmente `0.0` si se registra o `not_applicable` / `missing` si no se mide).
- **Alcance temporal de la medición**: la latencia y el costo deben incluir preparación de la entrada, validación del esquema y reintentos propios del extractor, **excluyendo la descarga común de HTML realizada en M2**.
- Si no hay mediciones disponibles (`available_count == 0`), las métricas agregadas retornan `None`.

## 10. Evaluación de robustez

- Se evalúan las **mismas 10 fichas** en su versión original y en su versión modificada ($10 \times 10 = 100$ comparaciones por versión y método), utilizando el **mismo gold standard** y **extractores congelados** (sin reentrenar ni ajustar prompts/selectores entre ambas corridas).
- Cálculo de variación:
  $$\Delta \text{Accuracy} = \text{Accuracy}_{\text{modificado}} - \text{Accuracy}_{\text{original}}$$
- Se reporta $\Delta \text{Accuracy}$ global (y por campo cuando se requiera diagnóstico) para M3 y M4.
- Las perturbaciones reales del HTML no se generan dentro de esta especificación.

## 11. Ejemplo calculado manualmente

Supóngase un subconjunto ilustrativo de **2 documentos** ($N_{\text{docs}} = 2$, $T = 20$ comparaciones) con los siguientes resultados para un extractor:

- **Documento 1 (`doc_1`)**:
  - `book_id`: gold=`"001"`, pred=`"001"` → `correct`
  - `title`: gold=`"Libro A"`, pred=`"Libro A"` → `correct`
  - `category`: gold=`"Fiction"`, pred=`"Fiction"` → `correct`
  - `description`: gold=`None`, pred=`None` → `correct` (coincidencia `nulo/nulo`)
  - `price`: gold=`Decimal("10.00")`, pred=`Decimal("10.0")` → `correct`
  - `currency`: gold=`"GBP"`, pred=`"GBP"` → `correct`
  - `rating`: gold=`4`, pred=`4` → `correct`
  - `available_stock`: gold=`0`, pred=`0` → `correct` (`0` ≠ `None`)
  - `number_of_reviews`: gold=`0`, pred=`None` → `omission` (`0` no coincide con `None`)
  - `image_url`: gold=`"https://books.toscrape.com/a.jpg"`, pred=`"https://books.toscrape.com/a.jpg"` → `correct`
- **Documento 2 (`doc_2`)**:
  - `book_id`: gold=`"002"`, pred=`"002"` → `correct`
  - `title`: gold=`"Libro B"`, pred=`"Libro X"` → `wrong_value`
  - `category`: gold=`"Poetry"`, pred=`"Poetry"` → `correct`
  - `description`: gold=`None`, pred=`"Texto inventado"` → `invented_value`
  - `price`: gold=`Decimal("15.50")`, pred=`"no-num"` → `wrong_value` + `invalid_value` (no se convierte en `None`)
  - `currency`: gold=`"GBP"`, pred=`"GBP"` → `correct`
  - `rating`: gold=`3`, pred=`3` → `correct`
  - `available_stock`: gold=`5`, pred=`None` → `omission`
  - `number_of_reviews`: gold=`2`, pred=`2` → `correct`
  - `image_url`: gold=`"https://books.toscrape.com/b.jpg"`, pred=`"https://books.toscrape.com/b.jpg"` → `correct`

**Conteos resultantes**:
- `correct` = $9 + 6 = 15$ (incluye 1 coincidencia `nulo/nulo` en `doc_1.description`).
- `omission` = $1 + 1 = 2$ (`doc_1.number_of_reviews`, `doc_2.available_stock`).
- `wrong_value` = $0 + 2 = 2$ (`doc_2.title`, `doc_2.price`).
- `invented_value` = $0 + 1 = 1$ (`doc_2.description`).
- `invalid_values` = $1$ (`doc_2.price`).
- Campos presentes en gold ($P$) = $20 - 2 = 18$ (todos excepto `doc_1.description` y `doc_2.description`).
- Campos presentes entregados por el extractor (no nulos cuando `gold != None`) = $18 - 2\text{ omisiones} = 16$.
- Correctos sobre campos presentes = $15 - 1\text{ (nulo/nulo)} = 14$.

**Métricas**:
- $\text{Accuracy}_{\text{global}} = 15 / 20 = 0.75$ (75.0%).
- $\text{Accuracy}_{\text{presentes}} = 14 / 18 \approx 0.7778$ (77.78%).
- $\text{Completeness} = 16 / 18 \approx 0.8889$ (88.89%).
- Si se evaluó evidencia en 10 celdas (`8 valid_evidence`, `2 no_evidence`, `10 not_evaluated`):
  - $\text{NoEvidenceRate} = 2 / 10 = 0.20$ (20.0%).
  - $\text{EvidenceCoverage} = 10 / 20 = 0.50$ (50.0%).
- Si en robustez (sobre 10 fichas) $\text{Accuracy}_{\text{original}} = 0.90$ y $\text{Accuracy}_{\text{modificado}} = 0.72$:
  - $\Delta \text{Accuracy} = 0.72 - 0.90 = -0.18$.

## 12. Criterios de aceptación

- Evalúa exactamente los 50 documentos y 10 campos ($500$ comparaciones por extractor), conservando documentos ausentes y reportando `doc_id` duplicados y adicionales.
- Trata `nulo/nulo` como acierto, diferencia `0` de `None` y no convierte valores inválidos en `None` silenciosamente.
- Calcula exactitud global, por campo, exactitud sobre presentes y completitud sobre presentes, manejando denominadores iguales a `0` con `None`.
- Distingue `valid_evidence`, `no_evidence` y `not_evaluated`, reportando denominador y cobertura explícitos.
- Calcula latencia media/mediana y costo API medio excluyendo la descarga de M2 y contabilizando mediciones ausentes.
- Calcula `Delta Accuracy = Accuracy_modificado - Accuracy_original` sobre 10 fichas con extractores congelados.
- Funciona íntegramente con datos sintéticos en pruebas automatizadas.

## 13. Casos de prueba

| ID | Caso | Resultado esperado |
|---|---|---|
| CP01 | Coincidencia `nulo/nulo` en campo opcional | Contabilizado como `correct` en `Accuracy_global`, excluido de `P` en `Accuracy_presentes`. |
| CP02 | Diferencia entre `0` y `None` | `gold=0, pred=0` → `correct`; `gold=0, pred=None` → `omission`. |
| CP03 | Valor inválido (`price="abc"`, `rating=9`, `stock=-1`) | Marcado como `invalid_value` y `wrong_value`/`invented_value`; no se convierte en `None`. |
| CP04 | Documento ausente en salida del extractor | Reportado en `missing_docs`; sus 10 campos cuentan en las 500 comparaciones. |
| CP05 | `doc_id` duplicado y `doc_id` adicional | Ambos detectados y reportados sin alterar el denominador de 500 comparaciones. |
| CP06 | Denominador cero (p. ej. 0 campos presentes o 0 evidencias evaluadas) | Métrica retorna `None` sin `ZeroDivisionError`. |
| CP07 | Completitud vs. exactitud | `pred` erróneo sobre `gold` presente suma a `Completeness` pero no a `Accuracy`. |
| CP08 | Evidencia mixta (`valid_evidence`, `no_evidence`, `not_evaluated`) | `NoEvidenceRate` usa solo `valid + no_evidence` como denominador y reporta cobertura. |
| CP09 | Eficiencia con mediciones parciales | Media y mediana calculadas sobre disponibles; conteo exacto de ausentes. |
| CP10 | Robustez (`Accuracy_modificado - Accuracy_original`) | Cálculo exacto de `Delta Accuracy` (negativo, cero o positivo) sobre 10 fichas. |
| CP11 | Normalización simétrica M3/M4 | `"00123"`, `Decimal("10.0") == Decimal("10.00")`, espacios colapsados y URLs con query. |
| CP12 | Errores de ejecución por documento | Contabilizados por documento sin detener la evaluación del resto del lote. |
