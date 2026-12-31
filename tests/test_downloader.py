import csv
import hashlib
from types import SimpleNamespace

import requests

from src.downloader import download_manifest


class FakeClock:
    def __init__(self):
        self.current = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.current

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.current += seconds


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.closed = False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def close(self):
        self.closed = True


def response(status, content=b"<html>book</html>", headers=None):
    return SimpleNamespace(
        status_code=status,
        content=content,
        headers=headers or {"Content-Type": "text/html; charset=utf-8"},
    )


def manifest(tmp_path):
    doc_id = hashlib.sha256(b"book-url").hexdigest()
    tmp_path.mkdir(parents=True, exist_ok=True)
    path = tmp_path / "urls.csv"
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=["doc_id", "source_url"])
        writer.writeheader()
        writer.writerow(
            {
                "doc_id": doc_id,
                "source_url": (
                    "https://books.toscrape.com/catalogue/book_1/index.html"
                ),
            }
        )
    return path, doc_id


def run_download(tmp_path, session, **kwargs):
    manifest_path, doc_id = manifest(tmp_path)
    clock = FakeClock()
    result = download_manifest(
        manifest_path,
        tmp_path / "data",
        session=session,
        min_delay=1,
        sleep_func=clock.sleep,
        clock_func=clock.monotonic,
        **kwargs,
    )
    return result, doc_id, clock


def test_download_writes_original_bytes_and_hash(tmp_path):
    body = b"<html>\xe2\x98\x83</html>"
    session = FakeSession([response(200, body)])

    result, doc_id, _ = run_download(tmp_path, session)

    html_path = tmp_path / "data" / "raw" / "books" / f"{doc_id}.html"
    assert html_path.read_bytes() == body
    assert result["coverage"] == 1.0
    with (tmp_path / "data" / "processed" / "crawl_log.csv").open(
        encoding="utf-8", newline=""
    ) as file:
        log_row = next(csv.DictReader(file))
    assert log_row["status"] == "downloaded"
    assert log_row["sha256"] == hashlib.sha256(body).hexdigest()
    assert log_row["bytes"] == str(len(body))


def test_retry_after_is_respected_and_resumed_download_is_cached(tmp_path):
    session = FakeSession(
        [
            response(429, headers={"Retry-After": "3"}),
            response(200),
        ]
    )

    result, _, clock = run_download(tmp_path, session)

    assert result["downloaded"] == 1
    assert clock.sleeps == [3.0]

    resumed_session = FakeSession([])
    resumed, _, _ = run_download(tmp_path, resumed_session)
    assert resumed["cached"] == 1
    assert resumed_session.calls == []


def test_http_404_is_logged_as_failure_without_saving_html(tmp_path):
    session = FakeSession([response(404)])

    result, doc_id, _ = run_download(tmp_path, session)

    assert result["failed"] == 1
    assert result["coverage"] == 0.0
    assert not (
        tmp_path / "data" / "raw" / "books" / f"{doc_id}.html"
    ).exists()
    with (tmp_path / "data" / "processed" / "crawl_log.csv").open(
        encoding="utf-8", newline=""
    ) as file:
        log_row = next(csv.DictReader(file))
    assert log_row["http_status"] == "404"
    assert "HTTP inesperado" in log_row["error"]


def test_non_html_content_and_write_failure_are_not_marked_success(
    tmp_path, monkeypatch
):
    non_html_session = FakeSession(
        [response(200, headers={"Content-Type": "application/json"})]
    )
    result, _, _ = run_download(tmp_path / "non-html", non_html_session)
    assert result["failed"] == 1

    import src.downloader as downloader

    monkeypatch.setattr(
        downloader,
        "_atomic_write",
        lambda *_: (_ for _ in ()).throw(OSError("disk full")),
    )
    write_session = FakeSession([response(200)])
    write_result, doc_id, _ = run_download(tmp_path / "write-failure", write_session)
    assert write_result["failed"] == 1
    with (
        tmp_path
        / "write-failure"
        / "data"
        / "processed"
        / "crawl_log.csv"
    ).open(encoding="utf-8", newline="") as file:
        log_row = next(csv.DictReader(file))
    assert "Error de escritura" in log_row["error"]
    assert not (
        tmp_path
        / "write-failure"
        / "data"
        / "raw"
        / "books"
        / f"{doc_id}.html"
    ).exists()


def test_network_timeout_is_retried(tmp_path):
    session = FakeSession(
        [requests.Timeout("timeout"), response(200)]
    )

    result, _, clock = run_download(tmp_path, session)

    assert result["downloaded"] == 1
    assert len(session.calls) == 2
    assert clock.sleeps == [1]
