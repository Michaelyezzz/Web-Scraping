from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from src.classical_scraper import (
    BookExtractionRecord,
    DownloadedPageInput,
    ExtractionResult,
    extract_book,
    extract_book_from_html,
)


FIXTURES_DIR = Path(__file__).parent / "fixtures" / "classical"
SAMPLE_DOC_ID = "a" * 64
SAMPLE_SOURCE_URL = (
    "https://books.toscrape.com/catalogue/synthetic-book_1000/index.html"
)
SAMPLE_FINAL_URL = (
    "https://books.toscrape.com/catalogue/redirected/synthetic-book_1000/index.html"
)


def _fixed_now():
    return datetime(2026, 12, 30, 16, 55, 0, tzinfo=timezone.utc)


def _read_fixture(filename):
    return (FIXTURES_DIR / filename).read_bytes()


def test_complete_synthetic_fixture_extracts_all_fields():
    html_bytes = _read_fixture("synthetic_complete.html")

    result = extract_book_from_html(
        html_bytes=html_bytes,
        doc_id=SAMPLE_DOC_ID,
        source_url=SAMPLE_SOURCE_URL,
        final_url=SAMPLE_FINAL_URL,
        now_func=_fixed_now,
    )

    assert isinstance(result, ExtractionResult)
    assert result.errors == []

    record = result.record
    assert isinstance(record, BookExtractionRecord)
    assert record.doc_id == SAMPLE_DOC_ID
    assert record.source_url == SAMPLE_SOURCE_URL
    assert record.book_id == "000123456789abcd"
    assert isinstance(record.book_id, str)
    assert record.title == (
        "Crónica de una Edición Sintética muy Larga con Espacios Múltiples y "
        "Caracteres Unicode: áéíóú ñ — «Prueba»"
    )
    assert record.category == "Ficción & Clásicos"
    assert record.description == (
        "Descripción sintética con texto Unicode: café, naïve, € y — guiones."
    )
    assert record.price == Decimal("24.99")
    assert isinstance(record.price, Decimal)
    assert record.currency == "GBP"
    assert record.rating == 4
    assert record.available_stock == 15
    assert record.number_of_reviews == 0
    assert record.image_url == (
        "https://books.toscrape.com/catalogue/media/cache/ab/cd/synthetic_cover.jpg"
    )
    parsed_dt = datetime.fromisoformat(record.scraped_at)
    assert parsed_dt.tzinfo == timezone.utc


def test_missing_description_zero_stock_and_reordered_table():
    html_bytes = _read_fixture("synthetic_missing_desc_reordered.html")

    result = extract_book_from_html(
        html_bytes=html_bytes,
        doc_id=SAMPLE_DOC_ID,
        source_url=SAMPLE_SOURCE_URL,
        now_func=_fixed_now,
    )

    record = result.record
    assert record.doc_id == SAMPLE_DOC_ID
    assert record.source_url == SAMPLE_SOURCE_URL
    assert record.book_id == "0099887766554433"
    assert record.title == "Poemario Sintético"
    assert record.category == "Poetry"
    assert record.description is None
    assert record.price == Decimal("9.50")
    assert record.currency == "GBP"
    assert record.rating == 1
    assert record.available_stock == 0
    assert record.number_of_reviews == 7
    assert record.image_url == (
        "https://books.toscrape.com/catalogue/media/cache/00/11/reordered.jpg"
    )
    assert len(result.errors) == 1
    assert result.errors[0].field == "description"
    assert result.errors[0].error_type == "missing_field"


def test_malformed_fields_changed_classes_and_field_error_logging():
    html_bytes = _read_fixture("synthetic_malformed.html")

    result = extract_book_from_html(
        html_bytes=html_bytes,
        doc_id=SAMPLE_DOC_ID,
        source_url=SAMPLE_SOURCE_URL,
        now_func=_fixed_now,
    )

    record = result.record
    assert record.doc_id == SAMPLE_DOC_ID
    assert record.source_url == SAMPLE_SOURCE_URL
    assert record.book_id == "0000000000000001"
    assert record.title is None
    assert record.category is None
    assert record.description is None
    assert record.price is None
    assert record.currency == "GBP"
    assert record.rating is None
    assert record.available_stock is None
    assert record.number_of_reviews is None
    assert record.image_url is None

    error_fields = {err.field for err in result.errors}
    assert error_fields == {
        "title",
        "category",
        "description",
        "price",
        "rating",
        "available_stock",
        "number_of_reviews",
        "image_url",
    }


def test_rating_mapping_all_values_and_missing_rating():
    for label, expected in [
        ("One", 1),
        ("Two", 2),
        ("Three", 3),
        ("Four", 4),
        ("Five", 5),
    ]:
        html = f'<div class="product_main"><p class="star-rating {label}"></p></div>'.encode("utf-8")
        res = extract_book_from_html(html, SAMPLE_DOC_ID, SAMPLE_SOURCE_URL, now_func=_fixed_now)
        assert res.record.rating == expected

    res_missing = extract_book_from_html(
        '<div class="product_main"><h1>Solo Título</h1></div>'.encode("utf-8"),
        SAMPLE_DOC_ID,
        SAMPLE_SOURCE_URL,
        now_func=_fixed_now,
    )
    assert res_missing.record.title == "Solo Título"
    assert res_missing.record.rating is None
    assert any(e.field == "rating" and e.error_type == "missing_field" for e in res_missing.errors)


def test_stock_out_of_stock_vs_unknown_and_missing_price():
    html_out = (
        b'<div class="product_main"><p class="availability">Out of stock</p></div>'
    )
    res_out = extract_book_from_html(
        html_out, SAMPLE_DOC_ID, SAMPLE_SOURCE_URL, now_func=_fixed_now
    )
    assert res_out.record.available_stock == 0
    assert not any(e.field == "available_stock" for e in res_out.errors)

    html_unknown = (
        b'<div class="product_main"><p class="availability">In stock</p></div>'
    )
    res_unknown = extract_book_from_html(
        html_unknown, SAMPLE_DOC_ID, SAMPLE_SOURCE_URL, now_func=_fixed_now
    )
    assert res_unknown.record.available_stock is None
    assert any(
        e.field == "available_stock" and e.error_type == "invalid_value"
        for e in res_unknown.errors
    )
    assert res_unknown.record.price is None
    assert any(
        e.field == "price" and e.error_type == "missing_field"
        for e in res_unknown.errors
    )


def test_extract_book_uses_final_url_when_available_via_dataclass():
    html = (
        b'<div id="product_gallery"><img src="cover.jpg"/></div>'
        b'<div class="product_main"><h1>Libro</h1></div>'
    )
    page = DownloadedPageInput(
        doc_id=SAMPLE_DOC_ID,
        source_url="https://books.toscrape.com/old/index.html",
        final_url="https://books.toscrape.com/catalogue/new-location/index.html",
        html_bytes=html,
    )
    result = extract_book(page, now_func=_fixed_now)
    assert result.record.doc_id == SAMPLE_DOC_ID
    assert result.record.source_url == "https://books.toscrape.com/old/index.html"
    assert result.record.image_url == (
        "https://books.toscrape.com/catalogue/new-location/cover.jpg"
    )


def test_negative_and_decimal_stock_return_none_with_error():
    for raw_availability in ["In stock (-5 available)", "In stock (3.5 available)"]:
        html = (
            f'<div class="product_main">'
            f'<p class="availability">{raw_availability}</p>'
            f"</div>"
        ).encode("utf-8")
        result = extract_book_from_html(
            html, SAMPLE_DOC_ID, SAMPLE_SOURCE_URL, now_func=_fixed_now
        )
        assert result.record.available_stock is None
        assert any(
            e.field == "available_stock" and e.error_type == "invalid_value"
            for e in result.errors
        )


def test_malformed_image_url_returns_none_and_preserves_other_fields():
    html = (
        b'<div id="product_gallery"><img src="https://[invalid-ipv6/cover.jpg"/></div>'
        b'<div class="product_main">'
        b"<h1>Libro con Imagen Malformada</h1>"
        b'<p class="star-rating Five"></p>'
        b'<p class="availability">In stock (4 available)</p>'
        b"</div>"
        b"<table><tr><th>UPC</th><td>0011223344</td></tr></table>"
    )
    result = extract_book_from_html(
        html, SAMPLE_DOC_ID, SAMPLE_SOURCE_URL, now_func=_fixed_now
    )

    assert result.record.image_url is None
    assert any(
        e.field == "image_url" and e.error_type == "invalid_value"
        for e in result.errors
    )
    assert result.record.title == "Libro con Imagen Malformada"
    assert result.record.rating == 5
    assert result.record.available_stock == 4
    assert result.record.book_id == "0011223344"
