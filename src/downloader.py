"""Sequential, resumable downloader for the Books to Scrape book pages."""

import csv
from datetime import datetime, timezone
import hashlib
from email.utils import parsedate_to_datetime
import os
from pathlib import Path
import re
import time
from urllib.parse import urljoin, urlsplit

import requests


LOG_FIELDS = [
    "doc_id",
    "source_url",
    "final_url",
    "status",
    "http_status",
    "fetched_at",
    "elapsed_ms",
    "bytes",
    "html_path",
    "sha256",
    "error",
]
MANIFEST_FIELDS = {"doc_id", "source_url"}
TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}
HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}
MAX_REDIRECTS = 5
MAX_RETRY_AFTER_SECONDS = 60.0


def _utc_now():
    return datetime.now(timezone.utc).isoformat()


def _normalize_url(url):
    try:
        parsed = urlsplit(url)
        valid_port = parsed.port in (None, 443)
    except ValueError:
        return None

    if (
        parsed.scheme != "https"
        or parsed.hostname != "books.toscrape.com"
        or parsed.username
        or parsed.password
        or not valid_port
        or not re.fullmatch(r"/catalogue/[^/]+/index\.html", parsed.path)
    ):
        return None

    return url


def _header(headers, name):
    target = name.lower()
    return next(
        (value for key, value in headers.items() if str(key).lower() == target),
        None,
    )


def _retry_after_seconds(value, now):
    if value is None:
        return None
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        pass

    try:
        retry_at = parsedate_to_datetime(str(value))
    except (TypeError, ValueError, OverflowError):
        return None

    if retry_at.tzinfo is None:
        retry_at = retry_at.replace(tzinfo=timezone.utc)
    return max(0.0, (retry_at - now).total_seconds())


def _wait_for_request(last_request_time, min_delay, sleep_func, clock_func):
    if last_request_time is not None:
        remaining = min_delay - (clock_func() - last_request_time)
        if remaining > 0:
            sleep_func(remaining)
    return clock_func()


def _request_with_redirects(
    session,
    url,
    timeout,
    min_delay,
    sleep_func,
    clock_func,
    last_request_time,
):
    current_url = url
    for _ in range(MAX_REDIRECTS + 1):
        last_request_time = _wait_for_request(
            last_request_time, min_delay, sleep_func, clock_func
        )
        response = session.get(
            current_url,
            timeout=timeout,
            allow_redirects=False,
        )
        if response.status_code not in {301, 302, 303, 307, 308}:
            return response, current_url, None, last_request_time

        location = _header(response.headers, "Location")
        target_url = _normalize_url(urljoin(current_url, location or ""))
        if target_url is None:
            return (
                response,
                current_url,
                f"Redirección fuera del alcance autorizado: {location!r}",
                last_request_time,
            )
        current_url = target_url

    return (
        response,
        current_url,
        f"Se superó el límite de {MAX_REDIRECTS} redirecciones.",
        last_request_time,
    )


def _load_latest_log(log_path):
    if not log_path.exists():
        return {}
    latest = {}
    with log_path.open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            if row.get("doc_id"):
                latest[row["doc_id"]] = row
    return latest


def _is_cached(row, source_url, html_path, relative_html_path):
    if (
        not row
        or row.get("source_url") != source_url
        or row.get("status") not in {"downloaded", "cached"}
        or row.get("html_path") != relative_html_path
        or not html_path.is_file()
    ):
        return False

    content = html_path.read_bytes()
    return (
        len(content) == int(row.get("bytes") or -1)
        and hashlib.sha256(content).hexdigest() == row.get("sha256")
    )


def _log_row(
    doc_id,
    source_url,
    status,
    *,
    final_url="",
    http_status="",
    fetched_at=None,
    elapsed_ms=0,
    byte_count=0,
    html_path="",
    sha256="",
    error="",
):
    return {
        "doc_id": doc_id,
        "source_url": source_url,
        "final_url": final_url,
        "status": status,
        "http_status": http_status,
        "fetched_at": fetched_at or _utc_now(),
        "elapsed_ms": elapsed_ms,
        "bytes": byte_count,
        "html_path": html_path,
        "sha256": sha256,
        "error": error,
    }


def _atomic_write(path, content):
    temporary_path = path.with_name(f"{path.name}.tmp")
    try:
        with temporary_path.open("wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary_path, path)
    except OSError:
        temporary_path.unlink(missing_ok=True)
        raise


def download_manifest(
    manifest_path="data/processed/urls.csv",
    data_dir="data",
    *,
    session=None,
    timeout=15,
    max_retries=3,
    min_delay=1.0,
    sleep_func=time.sleep,
    clock_func=time.monotonic,
    now_func=lambda: datetime.now(timezone.utc),
):
    """Download manifest URLs sequentially and persist each outcome to a CSV log."""
    manifest_path = Path(manifest_path)
    data_dir = Path(data_dir)
    if timeout <= 0:
        raise ValueError("timeout debe ser mayor que cero.")
    if max_retries < 0:
        raise ValueError("max_retries no puede ser negativo.")
    if min_delay < 0:
        raise ValueError("min_delay no puede ser negativo.")
    books_dir = data_dir / "raw" / "books"
    processed_dir = data_dir / "processed"
    books_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)
    log_path = processed_dir / "crawl_log.csv"

    with manifest_path.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)
        if not reader.fieldnames or not MANIFEST_FIELDS.issubset(reader.fieldnames):
            raise ValueError(
                "El manifiesto debe incluir las columnas doc_id y source_url."
            )
        records = list(reader)

    if len({row["doc_id"] for row in records}) != len(records):
        raise ValueError("El manifiesto contiene doc_id duplicados.")

    latest_log = _load_latest_log(log_path)
    active_session = session or requests.Session()
    owns_session = session is None
    counts = {"downloaded": 0, "cached": 0, "failed": 0}
    last_request_time = None
    stop_reason = "completed"

    try:
        log_exists = log_path.exists() and log_path.stat().st_size > 0
        with log_path.open("a", encoding="utf-8", newline="") as log_file:
            writer = csv.DictWriter(log_file, fieldnames=LOG_FIELDS)
            if not log_exists:
                writer.writeheader()

            for record in records:
                doc_id = record["doc_id"]
                source_url = record["source_url"]
                html_path = books_dir / f"{doc_id}.html"
                relative_html_path = html_path.relative_to(data_dir).as_posix()

                if not re.fullmatch(r"[0-9a-f]{64}", doc_id or ""):
                    row = _log_row(
                        doc_id,
                        source_url,
                        "failed",
                        error="doc_id inválido: se esperaba SHA-256 hexadecimal.",
                    )
                    counts["failed"] += 1
                    writer.writerow(row)
                    log_file.flush()
                    continue

                if _is_cached(
                    latest_log.get(doc_id),
                    source_url,
                    html_path,
                    relative_html_path,
                ):
                    previous = latest_log[doc_id]
                    row = _log_row(
                        doc_id,
                        source_url,
                        "cached",
                        final_url=previous["final_url"],
                        http_status=previous["http_status"],
                        fetched_at=previous["fetched_at"],
                        byte_count=previous["bytes"],
                        html_path=relative_html_path,
                        sha256=previous["sha256"],
                    )
                    counts["cached"] += 1
                    writer.writerow(row)
                    log_file.flush()
                    continue

                validated_url = _normalize_url(source_url or "")
                if validated_url is None:
                    row = _log_row(
                        doc_id,
                        source_url,
                        "failed",
                        error="URL fuera del dominio/ruta autorizados.",
                    )
                    counts["failed"] += 1
                    writer.writerow(row)
                    log_file.flush()
                    continue

                started_at = clock_func()
                final_url = validated_url
                response = None
                failure = None
                http_status = ""
                for attempt in range(max_retries + 1):
                    try:
                        response, final_url, redirect_error, last_request_time = (
                            _request_with_redirects(
                                active_session,
                                validated_url,
                                timeout,
                                min_delay,
                                sleep_func,
                                clock_func,
                                last_request_time,
                            )
                        )
                    except requests.RequestException as exc:
                        failure = f"{type(exc).__name__}: {exc}"
                        if attempt < max_retries:
                            sleep_func(max(min_delay, 2**attempt))
                            failure = None
                            continue
                        break

                    if response is not None:
                        http_status = response.status_code
                    if redirect_error:
                        failure = redirect_error
                        break
                    if http_status in TRANSIENT_STATUS_CODES:
                        retry_after = _retry_after_seconds(
                            _header(response.headers, "Retry-After"),
                            now_func(),
                        )
                        if retry_after is not None and retry_after > MAX_RETRY_AFTER_SECONDS:
                            failure = (
                                f"Retry-After excede {MAX_RETRY_AFTER_SECONDS:g}s; "
                                "adquisición detenida para respetar la limitación."
                            )
                            stop_reason = "rate_limited"
                            break
                        if attempt < max_retries:
                            delay = max(
                                min_delay,
                                2**attempt,
                                retry_after or 0.0,
                            )
                            sleep_func(delay)
                            continue
                        failure = f"HTTP {http_status} tras {max_retries + 1} intentos."
                        if http_status == 429:
                            stop_reason = "rate_limited"
                        break
                    if http_status != 200:
                        failure = f"HTTP inesperado: {http_status}."
                        break

                    content_type = _header(response.headers, "Content-Type") or ""
                    media_type = content_type.split(";", 1)[0].strip().lower()
                    if media_type not in HTML_CONTENT_TYPES:
                        failure = f"Content-Type no HTML rechazado: {content_type!r}."
                        break
                    if not response.content:
                        failure = "La respuesta HTML está vacía."
                        break
                    break

                elapsed_ms = max(0, round((clock_func() - started_at) * 1000))
                if failure is None and response is not None:
                    try:
                        _atomic_write(html_path, response.content)
                    except OSError as exc:
                        failure = f"Error de escritura: {exc}"

                if failure:
                    counts["failed"] += 1
                    row = _log_row(
                        doc_id,
                        source_url,
                        "failed",
                        final_url=final_url,
                        http_status=http_status,
                        elapsed_ms=elapsed_ms,
                        error=failure,
                    )
                else:
                    content_hash = hashlib.sha256(response.content).hexdigest()
                    counts["downloaded"] += 1
                    row = _log_row(
                        doc_id,
                        source_url,
                        "downloaded",
                        final_url=final_url,
                        http_status=http_status,
                        elapsed_ms=elapsed_ms,
                        byte_count=len(response.content),
                        html_path=relative_html_path,
                        sha256=content_hash,
                    )
                    latest_log[doc_id] = row

                writer.writerow(row)
                log_file.flush()
                if stop_reason == "rate_limited":
                    break
    finally:
        if owns_session:
            active_session.close()

    valid_acquired = counts["downloaded"] + counts["cached"]
    return {
        **counts,
        "total": len(records),
        "not_attempted": (
            len(records)
            - counts["downloaded"]
            - counts["cached"]
            - counts["failed"]
        ),
        "valid_acquired": valid_acquired,
        "coverage": valid_acquired / len(records) if records else 0.0,
        "stop_reason": stop_reason,
        "log_path": log_path.as_posix(),
    }


def main():
    report = download_manifest()
    print(
        f"Descargados: {report['downloaded']}; en caché: {report['cached']}; "
        f"fallidos: {report['failed']}; cobertura: {report['coverage']:.1%}; "
        f"estado: {report['stop_reason']}"
    )
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
