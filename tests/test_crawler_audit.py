from datetime import datetime, timezone
from unittest.mock import MagicMock

from src.crawler import (
    ALLOWED_DOMAIN,
    BASE_URL,
    BookRecord,
    CataloguePage,
    CrawlResult,
    crawl_catalogue,
    extract_links,
    generate_doc_id,
    is_book_url,
    is_catalogue_url,
    normalize_url,
    parse_retry_after,
)


def _make_response(status_code=200, content=b"", headers=None):
    response = MagicMock()
    response.status_code = status_code
    response.content = content if isinstance(content, bytes) else content.encode("utf-8")
    response.headers = (
        headers
        if headers is not None
        else {"Content-Type": "text/html; charset=utf-8"}
    )
    return response


def _build_catalogue_html(book_hrefs, next_href=None):
    articles = "\n".join(
        f'<article class="product_pod"><h3><a href="{href}">Book</a></h3></article>'
        for href in book_hrefs
    )
    pager = ""
    if next_href is not None:
        pager = (
            f'<ul class="pager"><li class="next">'
            f'<a href="{next_href}">next</a></li></ul>'
        )
    return f"<html><body>{articles}{pager}</body></html>".encode("utf-8")


def _fixed_now():
    return datetime(2026, 12, 30, 15, 30, 0, tzinfo=timezone.utc)


def test_audit_normalize_preserves_query_and_strips_fragment():
    url = normalize_url(
        BASE_URL + "catalogue/page-2.html",
        "../catalogue/book_1/index.html?edition=2&lang=en#reviews",
    )
    assert url == (
        "https://books.toscrape.com/catalogue/book_1/index.html?edition=2&lang=en"
    )
    assert is_book_url(url) is True


def test_audit_doc_id_distinguishes_query_params_and_ignores_fragment():
    u1 = normalize_url(BASE_URL, "catalogue/book_1/index.html?v=1#top")
    u2 = normalize_url(BASE_URL, "catalogue/book_1/index.html?v=1#bottom")
    u3 = normalize_url(BASE_URL, "catalogue/book_1/index.html?v=2")

    assert generate_doc_id(u1) == generate_doc_id(u2)
    assert generate_doc_id(u1) != generate_doc_id(u3)


def test_audit_domain_and_scope_restrictions():
    # Protocolo HTTP inseguro, subdominio, credenciales y puerto no estándar
    assert normalize_url(BASE_URL, "http://books.toscrape.com/catalogue/a/index.html") is None
    assert normalize_url(BASE_URL, "https://sub.books.toscrape.com/catalogue/a/index.html") is None
    assert normalize_url(BASE_URL, f"https://user@{ALLOWED_DOMAIN}/catalogue/a/index.html") is None
    assert normalize_url(BASE_URL, f"https://{ALLOWED_DOMAIN}:8443/catalogue/a/index.html") is None

    # Categorías y paginación de categorías fuera de alcance
    assert is_book_url("https://books.toscrape.com/catalogue/category/books_1/index.html") is False
    assert is_catalogue_url("https://books.toscrape.com/catalogue/category/books/mystery_3/page-2.html") is False


def test_audit_preserves_original_html_bytes():
    raw_bytes = (
        b'<html><head><meta charset="latin-1"></head><body>'
        b'<article class="product_pod"><h3><a href="catalogue/caf\xe9_1/index.html">Caf\xe9</a></h3></article>'
        b"</body></html>"
    )
    session = MagicMock()
    session.get.side_effect = [_make_response(200, raw_bytes)]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert isinstance(result, CrawlResult)
    assert result.pages_crawled == 1
    assert isinstance(result.pages[0], CataloguePage)
    assert result.pages[0].content == raw_bytes


def test_audit_minimum_delay_enforced_between_sequential_pages():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href="catalogue/page-2.html",
    )
    page2_html = _build_catalogue_html(
        ["book-2_2/index.html"],
        next_href=None,
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        _make_response(200, page2_html),
    ]
    sleep_mock = MagicMock()
    # Simula que solo pasaron 0.25s entre el fin de la solicitud 1 y el inicio de la 2
    clock_values = iter([10.0, 10.25, 11.0])

    result = crawl_catalogue(
        session=session,
        sleep_func=sleep_mock,
        clock_func=lambda: next(clock_values),
        now_func=_fixed_now,
    )

    assert result.status == "completed"
    sleep_mock.assert_called_once()
    assert abs(sleep_mock.call_args.args[0] - 0.75) < 1e-9


def test_audit_retry_after_past_date_and_invalid_value():
    now = datetime(2026, 12, 30, 15, 0, 0, tzinfo=timezone.utc)
    assert parse_retry_after("Wed, 30 Dec 2026 14:59:50 GMT", now=now) == 0.0
    assert parse_retry_after("not-a-valid-date-or-number", now=now) is None


def test_audit_accepts_xhtml_and_rejects_missing_content_type():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href="catalogue/page-2.html",
    )
    page2_html = _build_catalogue_html(
        ["book-2_2/index.html"],
        next_href=None,
    )

    session_xhtml = MagicMock()
    session_xhtml.get.side_effect = [
        _make_response(200, page1_html, headers={"Content-Type": "application/xhtml+xml"}),
        _make_response(200, page2_html, headers={"Content-Type": "text/html"}),
    ]
    res_ok = crawl_catalogue(
        session=session_xhtml,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )
    assert res_ok.status == "completed"
    assert res_ok.pages_crawled == 2

    session_missing_ct = MagicMock()
    session_missing_ct.get.side_effect = [_make_response(200, page1_html, headers={})]
    res_fail = crawl_catalogue(
        session=session_missing_ct,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )
    assert res_fail.status == "incomplete"
    assert res_fail.termination_reason == "fetch_error"
    assert res_fail.errors[0].error_type == "invalid_content_type"


def test_audit_m2_interface_compatibility():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href=None,
    )
    session = MagicMock()
    session.get.side_effect = [_make_response(200, page1_html)]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert len(result.records) == 1
    record = result.records[0]
    assert isinstance(record, BookRecord)
    assert len(record.doc_id) == 64
    assert record.source_url == BASE_URL + "catalogue/book-1_1/index.html"
    assert record.catalogue_url == BASE_URL
    parsed_dt = datetime.fromisoformat(record.discovered_at)
    assert parsed_dt.tzinfo == timezone.utc


def test_audit_redirect_within_domain_but_outside_catalogue_scope():
    session = MagicMock()
    session.get.side_effect = [
        _make_response(
            302,
            b"",
            headers={
                "Content-Type": "text/html",
                "Location": "/about.html",
            },
        ),
        _make_response(200, b"<html><body>About</body></html>"),
    ]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "fetch_error"
    assert len(result.errors) == 1


def test_audit_redirect_changes_base_url_for_relative_links():
    page_redirected_html = _build_catalogue_html(
        ["in-her-wake_980/index.html"],
        next_href=None,
    )
    session = MagicMock()
    session.get.side_effect = [
        _make_response(
            302,
            b"",
            headers={
                "Content-Type": "text/html",
                "Location": "/catalogue/page-2.html",
            },
        ),
        _make_response(200, page_redirected_html),
    ]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.unique_urls == 1
    assert result.records[0].source_url == (
        BASE_URL + "catalogue/in-her-wake_980/index.html"
    )
