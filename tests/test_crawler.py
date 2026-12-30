from datetime import datetime, timezone
from unittest.mock import MagicMock

import requests

import pytest
from types import SimpleNamespace


from src.crawler import (
    extract_links_with_stats,
    _compute_retry_delay,
    BASE_URL,
    MAX_RETRIES,
    REQUEST_TIMEOUT,
    crawl_catalogue,
    extract_links,
    generate_doc_id,
    normalize_url,
    parse_retry_after,
)


def test_relative_url():

    result = normalize_url(
        BASE_URL,
        "catalogue/page-2.html"
    )

    assert result == (
        "https://books.toscrape.com/catalogue/page-2.html"
    )


def test_relative_url_second_page():

    result = normalize_url(
        BASE_URL + "catalogue/page-2.html",
        "in-her-wake_980/index.html"
    )

    assert result == (
        BASE_URL + "catalogue/in-her-wake_980/index.html"
    )


def test_external_url():

    result = normalize_url(
        BASE_URL,
        "https://example.com/book.html"
    )

    assert result is None


def test_stable_doc_id():

    url = BASE_URL + "catalogue/book_1/index.html"

    assert generate_doc_id(url) == generate_doc_id(url)
    assert len(generate_doc_id(url)) == 64


def test_extract_links():

    html = """
    <article class="product_pod">
        <h3>
            <a href="catalogue/book_1/index.html">Book</a>
        </h3>
    </article>

    <ul class="pager">
        <li class="next">
            <a href="catalogue/page-2.html">next</a>
        </li>
    </ul>
    """

    books, next_url = extract_links(html, BASE_URL)

    assert len(books) == 1
    assert books[0] == BASE_URL + "catalogue/book_1/index.html"
    assert next_url == BASE_URL + "catalogue/page-2.html"


def test_last_page():

    html = """
    <ul class="pager">
        <li class="previous">
            <a href="page-49.html">previous</a>
        </li>
        <li class="current">Page 50 of 50</li>
    </ul>
    """

    books, next_url = extract_links(
        html,
        BASE_URL + "catalogue/page-50.html"
    )

    assert next_url is None


def _make_response(
    status_code=200,
    content=b"",
    headers=None,
):
    response = MagicMock()
    response.status_code = status_code
    response.content = content if isinstance(content, bytes) else content.encode("utf-8")
    response.headers = headers if headers is not None else {"Content-Type": "text/html; charset=utf-8"}
    return response


def _build_catalogue_html(book_hrefs, next_href=None):
    articles = "\n".join(
        f'<article class="product_pod"><h3><a href="{href}">Book</a></h3></article>'
        for href in book_hrefs
    )
    pager = ""
    if next_href is not None:
        pager = f'<ul class="pager"><li class="next"><a href="{next_href}">next</a></li></ul>'
    return f"<html><body>{articles}{pager}</body></html>".encode("utf-8")


def _fixed_now():
    return datetime(2026, 12, 30, 15, 0, 0, tzinfo=timezone.utc)


def test_crawl_multiple_pages_and_normal_end():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html", "catalogue/book-2_2/index.html"],
        next_href="catalogue/page-2.html",
    )
    page2_html = _build_catalogue_html(
        ["book-3_3/index.html"],
        next_href="page-3.html",
    )
    page3_html = _build_catalogue_html(
        ["book-4_4/index.html"],
        next_href=None,
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        _make_response(200, page2_html),
        _make_response(200, page3_html),
    ]
    sleep_mock = MagicMock()
    clock_values = iter([0.0, 0.0, 1.0, 1.0, 2.0, 2.0])

    result = crawl_catalogue(
        session=session,
        sleep_func=sleep_mock,
        clock_func=lambda: next(clock_values),
        now_func=_fixed_now,
    )

    assert result.status == "completed"
    assert result.termination_reason == "normal_end"
    assert result.pages_crawled == 3
    assert result.unique_urls == 4
    assert result.duplicates_discarded == 0
    assert result.invalid_or_external_links == 0
    assert result.cycles_detected == 0
    assert result.errors == []
    assert [p.url for p in result.pages] == [
        BASE_URL,
        BASE_URL + "catalogue/page-2.html",
        BASE_URL + "catalogue/page-3.html",
    ]
    assert all(isinstance(p.content, bytes) for p in result.pages)
    assert result.records[0].doc_id == generate_doc_id(
        BASE_URL + "catalogue/book-1_1/index.html"
    )
    assert result.records[0].discovered_at == "2026-12-30T15:00:00+00:00"
    assert result.records[2].source_url == BASE_URL + "catalogue/book-3_3/index.html"
    assert result.records[2].catalogue_url == BASE_URL + "catalogue/page-2.html"
    assert session.get.call_count == 3
    for call in session.get.call_args_list:
        assert call.kwargs["timeout"] == REQUEST_TIMEOUT
        assert call.kwargs["allow_redirects"] is False


def test_crawl_pagination_cycle():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href="catalogue/page-2.html",
    )
    page2_html = _build_catalogue_html(
        ["book-2_2/index.html"],
        next_href="../index.html",
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        _make_response(200, page2_html),
    ]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "cycle_detected"
    assert result.cycles_detected == 1
    assert result.pages_crawled == 2
    assert result.unique_urls == 2
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "pagination_cycle"
    assert session.get.call_count == 2


def test_crawl_duplicate_links():
    page1_html = _build_catalogue_html(
        [
            "catalogue/book-1_1/index.html",
            "catalogue/book-1_1/index.html",
        ],
        next_href="catalogue/page-2.html",
    )
    page2_html = _build_catalogue_html(
        [
            "book-1_1/index.html",
            "book-2_2/index.html",
        ],
        next_href=None,
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        _make_response(200, page2_html),
    ]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "completed"
    assert result.unique_urls == 2
    assert result.duplicates_discarded == 2
    assert [r.source_url for r in result.records] == [
        BASE_URL + "catalogue/book-1_1/index.html",
        BASE_URL + "catalogue/book-2_2/index.html",
    ]


def test_crawl_timeout_exhausts_retries_and_preserves_partial():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href="catalogue/page-2.html",
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        requests.Timeout("read timed out"),
        requests.Timeout("read timed out"),
        requests.Timeout("read timed out"),
        requests.Timeout("read timed out"),
    ]
    sleep_mock = MagicMock()

    result = crawl_catalogue(
        session=session,
        sleep_func=sleep_mock,
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "fetch_error"
    assert result.pages_crawled == 1
    assert result.unique_urls == 1
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "timeout"
    assert session.get.call_count == 1 + (1 + MAX_RETRIES)
    sleep_delays = [call.args[0] for call in sleep_mock.call_args_list]
    assert sleep_delays == [1.0, 1.0, 2.0, 4.0]


def test_crawl_http_404_no_retry_and_preserves_partial():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href="catalogue/page-2.html",
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        _make_response(404, b"Not Found"),
    ]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "fetch_error"
    assert result.pages_crawled == 1
    assert result.unique_urls == 1
    assert len(result.errors) == 1
    assert result.errors[0].status_code == 404
    assert result.errors[0].error_type == "http_error"
    assert session.get.call_count == 2


def test_crawl_http_429_respects_retry_after_seconds():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href=None,
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(429, b"Too Many Requests", headers={"Retry-After": "3"}),
        _make_response(200, page1_html),
    ]
    sleep_mock = MagicMock()

    result = crawl_catalogue(
        session=session,
        sleep_func=sleep_mock,
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "completed"
    assert result.pages_crawled == 1
    assert result.unique_urls == 1
    sleep_mock.assert_called_once_with(3.0)


def test_crawl_http_429_excessive_retry_after_stops():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href="catalogue/page-2.html",
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        _make_response(429, b"Too Many Requests", headers={"Retry-After": "300"}),
    ]
    sleep_mock = MagicMock()

    result = crawl_catalogue(
        session=session,
        sleep_func=sleep_mock,
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "fetch_error"
    assert result.pages_crawled == 1
    assert result.unique_urls == 1
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "excessive_retry_after"
    assert result.errors[0].status_code == 429
    assert session.get.call_count == 2


def test_parse_retry_after_http_date():
    now = datetime(2026, 12, 30, 15, 0, 0, tzinfo=timezone.utc)
    seconds = parse_retry_after("Wed, 30 Dec 2026 15:00:12 GMT", now=now)
    assert seconds == 12.0


def test_crawl_http_500_recovers_with_retries():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href=None,
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(500, b"Server Error"),
        _make_response(500, b"Server Error"),
        _make_response(200, page1_html),
    ]
    sleep_mock = MagicMock()

    result = crawl_catalogue(
        session=session,
        sleep_func=sleep_mock,
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "completed"
    assert result.termination_reason == "normal_end"
    assert result.pages_crawled == 1
    assert result.unique_urls == 1
    assert result.errors == []
    assert [call.args[0] for call in sleep_mock.call_args_list] == [1.0, 2.0]


def test_crawl_non_html_response_rejected():
    page1_html = _build_catalogue_html(
        ["catalogue/book-1_1/index.html"],
        next_href="catalogue/page-2.html",
    )

    session = MagicMock()
    session.get.side_effect = [
        _make_response(200, page1_html),
        _make_response(
            200,
            b'{"error": "unexpected"}',
            headers={"Content-Type": "application/json"},
        ),
    ]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "fetch_error"
    assert result.pages_crawled == 1
    assert result.unique_urls == 1
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "invalid_content_type"


def test_crawl_invalid_or_external_next_link():
    page1_html = _build_catalogue_html(
        [
            "catalogue/book-1_1/index.html",
            "https://external.example.com/book-x/index.html",
        ],
        next_href="https://external.example.com/page-2.html",
    )

    session = MagicMock()
    session.get.side_effect = [_make_response(200, page1_html)]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "invalid_next_link"
    assert result.pages_crawled == 1
    assert result.unique_urls == 1
    assert result.invalid_or_external_links == 2
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "invalid_next_link"


def test_crawl_blocks_redirect_outside_scope():
    session = MagicMock()
    session.get.side_effect = [
        _make_response(
            302,
            b"",
            headers={
                "Content-Type": "text/html",
                "Location": "https://other-domain.com/login",
            },
        )
    ]

    result = crawl_catalogue(
        session=session,
        sleep_func=MagicMock(),
        clock_func=lambda: 0.0,
        now_func=_fixed_now,
    )

    assert result.status == "incomplete"
    assert result.termination_reason == "fetch_error"
    assert result.pages_crawled == 0
    assert len(result.errors) == 1
    assert result.errors[0].error_type == "redirect_out_of_scope"
    assert session.get.call_count == 1

@pytest.mark.parametrize("html", [
    '<ul class="pager"><li class="next"><a>next</a></li></ul>',
    '<ul class="pager"><li class="next"><a href="">next</a></li></ul>',
    '<ul class="pager"><li class="next"></li></ul>'
])
def test_next_without_valid_href(html):

    result = extract_links_with_stats(
        html,
        "https://books.toscrape.com/"
    )

    assert result.has_next_element is True
    assert result.has_invalid_next is True
    assert result.next_url is None


def test_retry_after_preserves_exponential_backoff():

    response = SimpleNamespace(
        headers={"Retry-After": "1"}
    )

    delay, retry_after = _compute_retry_delay(
        response=response,
        attempt=2,
        now_func=lambda: datetime.now(timezone.utc),
        min_delay=1.0
    )

    assert retry_after == 1
    assert delay == 4