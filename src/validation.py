from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re
import statistics
from typing import Any, Literal
from urllib.parse import urlsplit, urlunsplit


EVALUATED_FIELDS = (
    "book_id",
    "title",
    "category",
    "description",
    "price",
    "currency",
    "rating",
    "available_stock",
    "number_of_reviews",
    "image_url",
)

CURRENCY_SYMBOL_MAP = {
    "£": "GBP",
    "$": "USD",
    "€": "EUR",
}


@dataclass(frozen=True)
class EvaluationRecordInput:
    """Registro de entrada normalizable proveniente de un extractor o gold standard."""

    doc_id: str
    fields: dict[str, Any]
    execution_error: str | None = None
    latency_ms: float | None = None
    api_cost_usd: float | None = None


@dataclass(frozen=True)
class EvidenceAnnotation:
    """Anotación de evidencia documental para una celda (doc_id, field)."""

    doc_id: str
    field: str
    status: Literal["valid_evidence", "no_evidence", "not_evaluated"]


@dataclass(frozen=True)
class FieldMetrics:
    """Métricas de calidad desglosadas por atributo."""

    correct: int
    omissions: int
    wrong_values: int
    invented_values: int
    invalid_values: int
    present_in_gold: int
    accuracy: float | None
    present_accuracy: float | None
    completeness: float | None


@dataclass(frozen=True)
class EvidenceMetrics:
    """Métricas de respaldo documental sobre las celdas evaluadas."""

    valid_evidence_count: int
    no_evidence_count: int
    not_evaluated_count: int
    evaluated_count: int
    total_cells: int
    no_evidence_rate: float | None
    coverage: float | None


@dataclass(frozen=True)
class EfficiencyMetrics:
    """Métricas de latencia y costo API por documento."""

    latency_mean_ms: float | None
    latency_median_ms: float | None
    latency_available_count: int
    latency_missing_count: int
    api_cost_total_usd: float | None
    api_cost_mean_usd: float | None
    cost_available_count: int
    cost_missing_count: int


@dataclass(frozen=True)
class ValidationReport:
    """Reporte completo de evaluación para un método de extracción."""

    total_docs: int
    total_comparisons: int
    correct: int
    omissions: int
    wrong_values: int
    invented_values: int
    invalid_values: int
    execution_error_count: int
    missing_docs: list[str]
    duplicate_doc_ids: list[str]
    extra_doc_ids: list[str]
    overall_accuracy: float | None
    present_accuracy: float | None
    completeness: float | None
    field_metrics: dict[str, FieldMetrics]
    evidence_metrics: EvidenceMetrics
    efficiency_metrics: EfficiencyMetrics


@dataclass(frozen=True)
class RobustnessReport:
    """Comparación de robustez entre fichas originales y modificadas."""

    doc_ids: list[str]
    original_accuracy: float | None
    modified_accuracy: float | None
    delta_accuracy: float | None
    original_report: ValidationReport
    modified_report: ValidationReport


def _safe_div(numerator: int | float, denominator: int | float) -> float | None:
    """Divide de forma segura retornando None cuando el denominador es cero."""

    if denominator == 0:
        return None
    return numerator / denominator


def _normalize_decimal(value: Any) -> tuple[Any, bool]:
    """Normaliza un precio a Decimal no negativo sin convertir inválidos a None."""

    if isinstance(value, bool):
        return value, False

    if isinstance(value, Decimal):
        if not value.is_finite() or value < 0:
            return value, False
        return value, True

    if isinstance(value, (int, float)):
        try:
            dec = Decimal(str(value))
        except InvalidOperation:
            return value, False
        if not dec.is_finite() or dec < 0:
            return value, False
        return dec, True

    if isinstance(value, str):
        raw = value.strip()
        if raw == "":
            return None, True
        try:
            dec = Decimal(raw)
        except InvalidOperation:
            return value, False
        if not dec.is_finite() or dec < 0:
            return value, False
        return dec, True

    return value, False


def _normalize_int_range(
    value: Any,
    min_value: int,
    max_value: int | None = None,
) -> tuple[Any, bool]:
    """Normaliza enteros dentro de un rango conservando 0 distinto de None."""

    if isinstance(value, bool):
        return value, False

    if isinstance(value, int):
        valid = value >= min_value and (max_value is None or value <= max_value)
        return value, valid

    if isinstance(value, str):
        raw = value.strip()
        if raw == "":
            return None, True
        if re.fullmatch(r"[+-]?\d+", raw):
            parsed = int(raw)
            valid = parsed >= min_value and (max_value is None or parsed <= max_value)
            return parsed, valid
        return value, False

    return value, False


def _normalize_currency(value: Any) -> tuple[Any, bool]:
    """Normaliza códigos de moneda ISO o símbolos conocidos."""

    raw = str(value).strip()
    if raw == "":
        return None, True

    if raw in CURRENCY_SYMBOL_MAP:
        return CURRENCY_SYMBOL_MAP[raw], True

    upper = raw.upper()
    if re.fullmatch(r"[A-Z]{3}", upper):
        return upper, True

    return value, False


def _normalize_url(value: Any) -> tuple[Any, bool]:
    """Normaliza URLs absolutas preservando parámetros significativos."""

    raw = str(value).strip()
    if raw == "":
        return None, True

    try:
        parsed = urlsplit(raw)
        _ = parsed.port
    except ValueError:
        return value, False

    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    if scheme not in ("http", "https") or not netloc:
        return value, False

    normalized = urlunsplit((scheme, netloc, parsed.path, parsed.query, ""))
    return normalized, True


def normalize_field_value(field: str, value: Any) -> tuple[Any, bool]:
    """Normaliza un valor según su campo; retorna (valor_normalizado, es_válido)."""

    if value is None:
        return None, True

    if field == "book_id":
        raw = str(value).strip()
        return (None, True) if raw == "" else (raw, True)

    if field in ("title", "category", "description"):
        normalized = " ".join(str(value).split())
        return (None, True) if normalized == "" else (normalized, True)

    if field == "price":
        return _normalize_decimal(value)

    if field == "currency":
        return _normalize_currency(value)

    if field == "rating":
        return _normalize_int_range(value, min_value=1, max_value=5)

    if field in ("available_stock", "number_of_reviews"):
        return _normalize_int_range(value, min_value=0, max_value=None)

    if field == "image_url":
        return _normalize_url(value)

    raise ValueError(f"Campo no soportado para normalización: {field}")


def _compute_evidence_metrics(
    gold_doc_ids: list[str],
    evidence_annotations: list[EvidenceAnnotation] | None,
) -> EvidenceMetrics:
    """Calcula métricas de evidencia diferenciando evaluadas y no evaluadas."""

    annotation_map: dict[tuple[str, str], str] = {}
    if evidence_annotations:
        for ann in evidence_annotations:
            annotation_map[(ann.doc_id, ann.field)] = ann.status

    valid_count = 0
    no_evidence_count = 0
    not_evaluated_count = 0

    for doc_id in gold_doc_ids:
        for field in EVALUATED_FIELDS:
            status = annotation_map.get((doc_id, field), "not_evaluated")
            if status == "valid_evidence":
                valid_count += 1
            elif status == "no_evidence":
                no_evidence_count += 1
            else:
                not_evaluated_count += 1

    evaluated_count = valid_count + no_evidence_count
    total_cells = len(gold_doc_ids) * len(EVALUATED_FIELDS)

    return EvidenceMetrics(
        valid_evidence_count=valid_count,
        no_evidence_count=no_evidence_count,
        not_evaluated_count=not_evaluated_count,
        evaluated_count=evaluated_count,
        total_cells=total_cells,
        no_evidence_rate=_safe_div(no_evidence_count, evaluated_count),
        coverage=_safe_div(evaluated_count, total_cells),
    )


def _compute_efficiency_metrics(
    gold_doc_ids: list[str],
    pred_by_id: dict[str, EvaluationRecordInput],
) -> EfficiencyMetrics:
    """Calcula latencia media/mediana y costo API sobre mediciones disponibles."""

    latencies: list[float] = []
    costs: list[float] = []

    for doc_id in gold_doc_ids:
        rec = pred_by_id.get(doc_id)
        if rec is None:
            continue
        if (
            rec.latency_ms is not None
            and not isinstance(rec.latency_ms, bool)
            and rec.latency_ms >= 0
        ):
            latencies.append(float(rec.latency_ms))
        if (
            rec.api_cost_usd is not None
            and not isinstance(rec.api_cost_usd, bool)
            and rec.api_cost_usd >= 0
        ):
            costs.append(float(rec.api_cost_usd))

    total_docs = len(gold_doc_ids)
    return EfficiencyMetrics(
        latency_mean_ms=statistics.mean(latencies) if latencies else None,
        latency_median_ms=statistics.median(latencies) if latencies else None,
        latency_available_count=len(latencies),
        latency_missing_count=total_docs - len(latencies),
        api_cost_total_usd=sum(costs) if costs else None,
        api_cost_mean_usd=statistics.mean(costs) if costs else None,
        cost_available_count=len(costs),
        cost_missing_count=total_docs - len(costs),
    )


def evaluate_extraction(
    gold_records: list[EvaluationRecordInput],
    pred_records: list[EvaluationRecordInput],
    evidence_annotations: list[EvidenceAnnotation] | None = None,
) -> ValidationReport:
    """Evalúa un conjunto de registros extraídos frente al gold standard alineado por doc_id."""

    gold_by_id: dict[str, EvaluationRecordInput] = {}
    for rec in gold_records:
        if rec.doc_id in gold_by_id:
            raise ValueError(f"doc_id duplicado en gold_records: {rec.doc_id}")
        gold_by_id[rec.doc_id] = rec

    pred_by_id: dict[str, EvaluationRecordInput] = {}
    duplicate_doc_ids: list[str] = []
    for rec in pred_records:
        if rec.doc_id in pred_by_id:
            duplicate_doc_ids.append(rec.doc_id)
            continue
        pred_by_id[rec.doc_id] = rec

    gold_doc_ids = list(gold_by_id.keys())
    missing_docs = [doc_id for doc_id in gold_doc_ids if doc_id not in pred_by_id]
    extra_doc_ids = [doc_id for doc_id in pred_by_id if doc_id not in gold_by_id]

    execution_error_count = sum(
        1
        for doc_id in gold_doc_ids
        if doc_id in pred_by_id and pred_by_id[doc_id].execution_error is not None
    )

    total_correct = 0
    total_omissions = 0
    total_wrong = 0
    total_invented = 0
    total_invalid = 0
    total_present_in_gold = 0
    total_present_correct = 0
    total_present_delivered = 0

    field_metrics: dict[str, FieldMetrics] = {}

    for field in EVALUATED_FIELDS:
        f_correct = 0
        f_omissions = 0
        f_wrong = 0
        f_invented = 0
        f_invalid = 0
        f_present_in_gold = 0
        f_present_correct = 0
        f_present_delivered = 0

        for doc_id in gold_doc_ids:
            gold_raw = gold_by_id[doc_id].fields.get(field)
            pred_rec = pred_by_id.get(doc_id)
            pred_raw = pred_rec.fields.get(field) if pred_rec is not None else None

            gold_norm, gold_valid = normalize_field_value(field, gold_raw)
            if not gold_valid:
                raise ValueError(
                    f"Valor inválido en gold_records para {doc_id}.{field}: {gold_raw!r}"
                )

            pred_norm, pred_valid = normalize_field_value(field, pred_raw)

            if gold_norm is not None:
                f_present_in_gold += 1

            if not pred_valid:
                f_invalid += 1
                if gold_norm is None:
                    f_invented += 1
                else:
                    f_wrong += 1
                    f_present_delivered += 1
                continue

            if gold_norm is None and pred_norm is None:
                f_correct += 1
            elif gold_norm is not None and pred_norm is None:
                f_omissions += 1
            elif gold_norm is None and pred_norm is not None:
                f_invented += 1
            else:
                f_present_delivered += 1
                if gold_norm == pred_norm:
                    f_correct += 1
                    f_present_correct += 1
                else:
                    f_wrong += 1

        total_docs = len(gold_doc_ids)
        field_metrics[field] = FieldMetrics(
            correct=f_correct,
            omissions=f_omissions,
            wrong_values=f_wrong,
            invented_values=f_invented,
            invalid_values=f_invalid,
            present_in_gold=f_present_in_gold,
            accuracy=_safe_div(f_correct, total_docs),
            present_accuracy=_safe_div(f_present_correct, f_present_in_gold),
            completeness=_safe_div(f_present_delivered, f_present_in_gold),
        )

        total_correct += f_correct
        total_omissions += f_omissions
        total_wrong += f_wrong
        total_invented += f_invented
        total_invalid += f_invalid
        total_present_in_gold += f_present_in_gold
        total_present_correct += f_present_correct
        total_present_delivered += f_present_delivered

    total_docs = len(gold_doc_ids)
    total_comparisons = total_docs * len(EVALUATED_FIELDS)

    return ValidationReport(
        total_docs=total_docs,
        total_comparisons=total_comparisons,
        correct=total_correct,
        omissions=total_omissions,
        wrong_values=total_wrong,
        invented_values=total_invented,
        invalid_values=total_invalid,
        execution_error_count=execution_error_count,
        missing_docs=missing_docs,
        duplicate_doc_ids=duplicate_doc_ids,
        extra_doc_ids=extra_doc_ids,
        overall_accuracy=_safe_div(total_correct, total_comparisons),
        present_accuracy=_safe_div(total_present_correct, total_present_in_gold),
        completeness=_safe_div(total_present_delivered, total_present_in_gold),
        field_metrics=field_metrics,
        evidence_metrics=_compute_evidence_metrics(gold_doc_ids, evidence_annotations),
        efficiency_metrics=_compute_efficiency_metrics(gold_doc_ids, pred_by_id),
    )


def evaluate_robustness(
    gold_records: list[EvaluationRecordInput],
    original_records: list[EvaluationRecordInput],
    modified_records: list[EvaluationRecordInput],
) -> RobustnessReport:
    """Compara la exactitud sobre el mismo conjunto de doc_id originales y modificados."""

    gold_ids = [rec.doc_id for rec in gold_records]
    gold_id_set = set(gold_ids)
    original_id_set = {rec.doc_id for rec in original_records}
    modified_id_set = {rec.doc_id for rec in modified_records}

    if original_id_set != gold_id_set or modified_id_set != gold_id_set:
        raise ValueError(
            "Los conjuntos de doc_id de referencia, original y modificado deben coincidir."
        )

    original_report = evaluate_extraction(gold_records, original_records)
    modified_report = evaluate_extraction(gold_records, modified_records)

    delta_accuracy: float | None = None
    if (
        original_report.overall_accuracy is not None
        and modified_report.overall_accuracy is not None
    ):
        delta_accuracy = (
            modified_report.overall_accuracy - original_report.overall_accuracy
        )

    return RobustnessReport(
        doc_ids=gold_ids,
        original_accuracy=original_report.overall_accuracy,
        modified_accuracy=modified_report.overall_accuracy,
        delta_accuracy=delta_accuracy,
        original_report=original_report,
        modified_report=modified_report,
    )
