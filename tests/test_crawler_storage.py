import csv
import json
import hashlib

from src.crawler import (
    BookRecord,
    CataloguePage,
    CrawlResult,
    CrawlError,
    generate_doc_id,
    save_crawl_result
)


def test_save_crawl_result(tmp_path):

    catalogue_url = "https://books.toscrape.com/"
    book_url = catalogue_url + "catalogue/book_1/index.html"

    html = b"<html><body>Test catalogue</body></html>"

    result = CrawlResult(
        records=[
            BookRecord(
                doc_id=generate_doc_id(book_url),
                source_url=book_url,
                catalogue_url=catalogue_url,
                discovered_at="2026-12-30T12:00:00+00:00"
            )
        ],
        pages=[
            CataloguePage(
                url=catalogue_url,
                content=html
            )
        ],
        pages_crawled=1,
        unique_urls=1,
        duplicates_discarded=0,
        invalid_or_external_links=0,
        cycles_detected=0,
        errors=[],
        status="completed",
        termination_reason="normal_end"
    )

    report = save_crawl_result(result, tmp_path)

    # Verificar HTML original
    html_path = tmp_path / report["catalogue_pages"][0]["html_path"]

    assert html_path.exists()
    assert html_path.read_bytes() == html

    # Verificar integridad mediante SHA-256
    assert report["catalogue_pages"][0]["sha256"] == (
        hashlib.sha256(html).hexdigest()
    )

    # Verificar CSV
    csv_path = tmp_path / "processed" / "urls.csv"

    with csv_path.open(encoding="utf-8", newline="") as file:
        rows = list(csv.DictReader(file))

    assert len(rows) == 1
    assert rows[0]["source_url"] == book_url
    assert rows[0]["doc_id"] == generate_doc_id(book_url)

    # Verificar reporte JSON
    report_path = tmp_path / "processed" / "crawler_report.json"

    with report_path.open(encoding="utf-8") as file:
        saved_report = json.load(file)

    assert saved_report["pages_crawled"] == 1
    assert saved_report["unique_urls"] == 1
    assert saved_report["status"] == "completed"


def test_save_incomplete_result(tmp_path):

    result = CrawlResult(
        records=[],
        pages=[],
        pages_crawled=0,
        unique_urls=0,
        duplicates_discarded=0,
        invalid_or_external_links=0,
        cycles_detected=0,
        errors=[
            CrawlError(
                url="https://books.toscrape.com/",
                error_type="timeout",
                message="Timeout simulado"
            )
        ],
        status="incomplete",
        termination_reason="fetch_error"
    )

    report = save_crawl_result(result, tmp_path)

    assert report["status"] == "incomplete"
    assert len(report["errors"]) == 1
    assert report["errors"][0]["error_type"] == "timeout"

    assert (tmp_path / "processed" / "urls.csv").exists()
    assert (tmp_path / "processed" / "crawler_report.json").exists()