from decimal import Decimal
import pytest

from src.validation import (
    EVALUATED_FIELDS,
    EvaluationRecordInput,
    EvidenceAnnotation,
    evaluate_extraction,
    evaluate_robustness,
)


def _full_fields(**overrides):
    base = {
        "book_id": "001",
        "title": "Alpha",
        "category": "Poetry",
        "description": "A book",
        "price": Decimal("10.00"),
        "currency": "GBP",
        "rating": 3,
        "available_stock": 5,
        "number_of_reviews": 0,
        "image_url": "https://books.toscrape.com/media/a.jpg",
    }
    base.update(overrides)
    return base


def test_manual_verification_case():
    gold = [
        EvaluationRecordInput(
            doc_id="doc_1",
            fields={
                "book_id": "001",
                "title": "Alpha",
                "category": "Poetry",
                "description": "A book",
                "price": Decimal("10.00"),
                "currency": "GBP",
                "rating": 3,
                "available_stock": None,
                "number_of_reviews": None,
                "image_url": None,
            },
        )
    ]
    pred = [
        EvaluationRecordInput(
            doc_id="doc_1",
            fields={
                "book_id": "001",
                "title": "Alpha",
                "category": "Fiction",
                "description": None,
                "price": Decimal("10.00"),
                "currency": "USD",
                "rating": 3,
                "available_stock": 2,
                "number_of_reviews": None,
                "image_url": None,
            },
        )
    ]

    report = evaluate_extraction(gold, pred)

    assert report.total_docs == 1
    assert report.total_comparisons == 10
    assert report.correct == 6
    assert report.omissions == 1
    assert report.wrong_values == 2
    assert report.invented_values == 1
    assert report.invalid_values == 0
    assert report.overall_accuracy == pytest.approx(6 / 10)
    assert report.present_accuracy == pytest.approx(4 / 7)
    assert report.completeness == pytest.approx(6 / 7)


def test_null_comparisons():
    gold = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(description=None, image_url=None),
        )
    ]
    pred = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(description=None, image_url="https://books.toscrape.com/x.jpg"),
        )
    ]

    report = evaluate_extraction(gold, pred)
    assert report.field_metrics["description"].correct == 1
    assert report.field_metrics["image_url"].invented_values == 1
    assert report.correct == 9
    assert report.invented_values == 1


def test_zero_vs_missing_value():
    gold = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(available_stock=0, number_of_reviews=0),
        )
    ]
    pred = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(available_stock=0, number_of_reviews=None),
        )
    ]

    report = evaluate_extraction(gold, pred)
    assert report.field_metrics["available_stock"].correct == 1
    assert report.field_metrics["number_of_reviews"].omissions == 1
    assert report.field_metrics["number_of_reviews"].correct == 0


def test_equivalent_decimal_prices_and_upc_leading_zeros():
    gold = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(book_id="000123", price=Decimal("10.00")),
        ),
        EvaluationRecordInput(
            doc_id="d2",
            fields=_full_fields(book_id="000123", price=Decimal("10.00")),
        ),
    ]
    pred = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(book_id="000123", price="10.0"),
        ),
        EvaluationRecordInput(
            doc_id="d2",
            fields=_full_fields(book_id="123", price=Decimal("10.000")),
        ),
    ]

    report = evaluate_extraction(gold, pred)
    assert report.field_metrics["price"].correct == 2
    assert report.field_metrics["book_id"].correct == 1
    assert report.field_metrics["book_id"].wrong_values == 1


def test_malformed_values_not_converted_to_null():
    gold = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(description=None),
        )
    ]
    pred = [
        EvaluationRecordInput(
            doc_id="d1",
            fields={
                "book_id": "001",
                "title": "Alpha",
                "category": "Poetry",
                "description": None,
                "price": "not-a-price",
                "currency": "INVALID_CURR",
                "rating": 9,
                "available_stock": -1,
                "number_of_reviews": -2,
                "image_url": "relative/path.jpg",
            },
        )
    ]

    report = evaluate_extraction(gold, pred)
    assert report.invalid_values == 6
    assert report.wrong_values == 6
    assert report.omissions == 0
    assert report.completeness == pytest.approx(1.0)
    assert report.present_accuracy == pytest.approx(3 / 9)


def test_missing_documents_and_execution_errors():
    gold = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields()),
    ]
    pred = [
        EvaluationRecordInput(
            doc_id="d1",
            fields=_full_fields(),
            execution_error="timeout_recovered_partial",
        )
    ]

    report = evaluate_extraction(gold, pred)
    assert report.total_docs == 2
    assert report.total_comparisons == 20
    assert report.missing_docs == ["d2"]
    assert report.execution_error_count == 1
    assert report.correct == 10
    assert report.omissions == 10
    assert report.overall_accuracy == pytest.approx(0.5)


def test_duplicate_and_extra_doc_ids():
    gold = [EvaluationRecordInput(doc_id="d1", fields=_full_fields())]
    pred = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d1", fields=_full_fields(title="Duplicate")),
        EvaluationRecordInput(doc_id="d_extra", fields=_full_fields()),
    ]

    report = evaluate_extraction(gold, pred)
    assert report.total_comparisons == 10
    assert report.duplicate_doc_ids == ["d1"]
    assert report.extra_doc_ids == ["d_extra"]
    assert report.overall_accuracy == pytest.approx(1.0)


def test_zero_denominators_return_none():
    empty_report = evaluate_extraction([], [])
    assert empty_report.total_comparisons == 0
    assert empty_report.overall_accuracy is None
    assert empty_report.present_accuracy is None
    assert empty_report.completeness is None
    assert empty_report.evidence_metrics.no_evidence_rate is None
    assert empty_report.evidence_metrics.coverage is None
    assert empty_report.efficiency_metrics.latency_mean_ms is None

    all_null_gold = [
        EvaluationRecordInput(
            doc_id="d1",
            fields={f: None for f in EVALUATED_FIELDS},
        )
    ]
    all_null_pred = [
        EvaluationRecordInput(
            doc_id="d1",
            fields={f: None for f in EVALUATED_FIELDS},
        )
    ]
    null_report = evaluate_extraction(all_null_gold, all_null_pred)
    assert null_report.overall_accuracy == pytest.approx(1.0)
    assert null_report.present_accuracy is None
    assert null_report.completeness is None


def test_per_field_metrics():
    gold = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields()),
    ]
    pred = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields(title="Wrong")),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields(title=None)),
    ]

    report = evaluate_extraction(gold, pred)
    title_m = report.field_metrics["title"]
    assert title_m.correct == 0
    assert title_m.wrong_values == 1
    assert title_m.omissions == 1
    assert title_m.accuracy == pytest.approx(0.0)
    assert title_m.completeness == pytest.approx(0.5)
    assert report.field_metrics["price"].accuracy == pytest.approx(1.0)


def test_evidence_metrics_not_evaluated_and_no_evidence():
    gold = [EvaluationRecordInput(doc_id="d1", fields=_full_fields())]
    pred = [EvaluationRecordInput(doc_id="d1", fields=_full_fields())]
    annotations = [
        EvidenceAnnotation(doc_id="d1", field="book_id", status="valid_evidence"),
        EvidenceAnnotation(doc_id="d1", field="title", status="valid_evidence"),
        EvidenceAnnotation(doc_id="d1", field="category", status="no_evidence"),
        EvidenceAnnotation(doc_id="d1", field="description", status="not_evaluated"),
    ]

    report = evaluate_extraction(gold, pred, evidence_annotations=annotations)
    ev = report.evidence_metrics
    assert ev.valid_evidence_count == 2
    assert ev.no_evidence_count == 1
    assert ev.not_evaluated_count == 7
    assert ev.evaluated_count == 3
    assert ev.total_cells == 10
    assert ev.no_evidence_rate == pytest.approx(1 / 3)
    assert ev.coverage == pytest.approx(3 / 10)


def test_efficiency_metrics_with_missing_measurements():
    gold = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d3", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d4", fields=_full_fields()),
    ]
    pred = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields(), latency_ms=100.0, api_cost_usd=0.01),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields(), latency_ms=200.0, api_cost_usd=None),
        EvaluationRecordInput(doc_id="d3", fields=_full_fields(), latency_ms=600.0, api_cost_usd=0.03),
        EvaluationRecordInput(doc_id="d4", fields=_full_fields(), latency_ms=None, api_cost_usd=None),
    ]

    report = evaluate_extraction(gold, pred)
    eff = report.efficiency_metrics
    assert eff.latency_available_count == 3
    assert eff.latency_missing_count == 1
    assert eff.latency_mean_ms == pytest.approx(300.0)
    assert eff.latency_median_ms == pytest.approx(200.0)
    assert eff.cost_available_count == 2
    assert eff.cost_missing_count == 2
    assert eff.api_cost_total_usd == pytest.approx(0.04)
    assert eff.api_cost_mean_usd == pytest.approx(0.02)


def test_robustness_comparison_matched_ids_and_mismatch_rejection():
    gold = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields()),
    ]
    original = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields()),
    ]
    modified = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields(title=None, price=None)),
        EvaluationRecordInput(doc_id="d2", fields=_full_fields()),
    ]

    rob = evaluate_robustness(gold, original, modified)
    assert rob.doc_ids == ["d1", "d2"]
    assert rob.original_accuracy == pytest.approx(1.0)
    assert rob.modified_accuracy == pytest.approx(18 / 20)
    assert rob.delta_accuracy == pytest.approx(-0.10)

    mismatched = [
        EvaluationRecordInput(doc_id="d1", fields=_full_fields()),
        EvaluationRecordInput(doc_id="d_other", fields=_full_fields()),
    ]
    with pytest.raises(ValueError):
        evaluate_robustness(gold, original, mismatched)
