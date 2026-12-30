from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import re
import time
from urllib.parse import urljoin, urlsplit, urlunsplit
import csv
import json
from pathlib import Path
from dataclasses import asdict

from bs4 import BeautifulSoup
import requests


BASE_URL = "https://books.toscrape.com/"
ALLOWED_DOMAIN = "books.toscrape.com"

BOOK_SELECTOR = "article.product_pod h3 a[href]"
NEXT_SELECTOR = "ul.pager li.next a[href]"

REQUEST_TIMEOUT = 15
MIN_DELAY_SECONDS = 1.0
MAX_RETRIES = 3
BACKOFF_BASE_SECONDS = 1.0
MAX_RETRY_AFTER_SECONDS = 60.0
MAX_REDIRECTS = 5

TRANSIENT_STATUS_CODES = {429, 500, 502, 503, 504}
REDIRECT_STATUS_CODES = {301, 302, 303, 307, 308}
HTML_CONTENT_TYPES = {"text/html", "application/xhtml+xml"}


@dataclass(frozen=True)
class BookRecord:
    """Registro de una ficha de libro descubierta en el catálogo."""

    doc_id: str
    source_url: str
    catalogue_url: str
    discovered_at: str


@dataclass(frozen=True)
class CataloguePage:
    """Página del catálogo adquirida con su contenido HTML original."""

    url: str
    content: bytes


@dataclass(frozen=True)
class CrawlError:
    """Error registrado durante la adquisición o validación."""

    url: str
    error_type: str
    message: str
    status_code: int | None = None


@dataclass(frozen=True)
class LinkExtraction:
    """Resultado detallado de la extracción de enlaces de una página."""

    book_urls: list[str]
    next_url: str | None
    has_next_element: bool
    invalid_or_external_count: int
    has_invalid_next: bool


@dataclass
class CrawlResult:
    """Estructura de salida del recorrido del catálogo para la siguiente etapa."""

    records: list[BookRecord]
    pages: list[CataloguePage]
    pages_crawled: int
    unique_urls: int
    duplicates_discarded: int
    invalid_or_external_links: int
    cycles_detected: int
    errors: list[CrawlError]
    status: str
    termination_reason: str


def normalize_url(base_url, href):
    """Convierte una URL relativa en una URL absoluta válida."""

    if not href or not href.strip():
        return None

    try:
        absolute_url = urljoin(base_url, href.strip())
        parsed = urlsplit(absolute_url)

        if parsed.scheme != "https":
            return None

        if parsed.hostname != ALLOWED_DOMAIN:
            return None

        if parsed.username or parsed.password:
            return None

        if parsed.port not in (None, 443):
            return None

        return urlunsplit((
            "https",
            ALLOWED_DOMAIN,
            parsed.path or "/",
            parsed.query,
            ""
        ))

    except ValueError:
        return None


def is_book_url(url):
    """Comprueba que la URL corresponda a una ficha de libro."""

    if not url:
        return False

    path = urlsplit(url).path

    return bool(
        re.fullmatch(r"/catalogue/[^/]+/index\.html", path)
    )


def is_catalogue_url(url):
    """Comprueba que la URL corresponda al catálogo general."""

    if not url:
        return False

    path = urlsplit(url).path

    return (
        path in ("/", "/index.html")
        or bool(
            re.fullmatch(r"/catalogue/page-\d+\.html", path)
        )
    )


def generate_doc_id(url):
    """Genera un identificador estable mediante SHA-256."""

    return hashlib.sha256(
        url.encode("utf-8")
    ).hexdigest()


def extract_links_with_stats(html, current_url):
    """Extrae enlaces y contabiliza enlaces inválidos o externos."""

    soup = BeautifulSoup(html, "html.parser")

    book_urls = []
    invalid_or_external_count = 0

    for element in soup.select(BOOK_SELECTOR):
        url = normalize_url(current_url, element.get("href"))
        if is_book_url(url):
            book_urls.append(url)
        else:
            invalid_or_external_count += 1

    next_container = soup.select_one("ul.pager li.next")
    next_url = None
    has_next_element = next_container is not None
    has_invalid_next = False

    if next_container is not None:
        next_element = next_container.select_one("a[href]")
        if next_element is None:
            invalid_or_external_count += 1
            has_invalid_next = True
        else:
            candidate = normalize_url(current_url, next_element.get("href"))
            if is_catalogue_url(candidate):
                next_url = candidate
            else:
                invalid_or_external_count += 1
                has_invalid_next = True

    return LinkExtraction(
        book_urls=book_urls,
        next_url=next_url,
        has_next_element=has_next_element,
        invalid_or_external_count=invalid_or_external_count,
        has_invalid_next=has_invalid_next,
    )


def extract_links(html, current_url):
    """Extrae enlaces a libros y a la siguiente página."""

    extraction = extract_links_with_stats(html, current_url)
    return extraction.book_urls, extraction.next_url


def _get_header(headers, name):
    """Obtiene un encabezado HTTP sin distinguir mayúsculas/minúsculas."""

    if not headers:
        return None
    target = name.lower()
    for key, value in headers.items():
        if str(key).lower() == target:
            return value
    return None


def _is_html_content_type(headers):
    """Valida que el Content-Type corresponda a un documento HTML."""

    content_type = _get_header(headers, "Content-Type")
    if not content_type:
        return False
    media_type = str(content_type).split(";")[0].strip().lower()
    return media_type in HTML_CONTENT_TYPES


def parse_retry_after(header_value, now=None):
    """Interpreta Retry-After en segundos o como fecha HTTP en UTC."""

    if header_value is None:
        return None

    raw = str(header_value).strip()
    if not raw:
        return None

    try:
        seconds = float(raw)
        return max(0.0, seconds)
    except ValueError:
        pass

    try:
        retry_dt = parsedate_to_datetime(raw)
    except (TypeError, ValueError):
        return None

    if retry_dt is None:
        return None

    if retry_dt.tzinfo is None:
        retry_dt = retry_dt.replace(tzinfo=timezone.utc)

    current_dt = now or datetime.now(timezone.utc)
    if current_dt.tzinfo is None:
        current_dt = current_dt.replace(tzinfo=timezone.utc)

    return max(0.0, (retry_dt - current_dt).total_seconds())


def _enforce_min_delay(last_request_time, min_delay, sleep_func, clock_func):
    """Asegura la pausa mínima entre solicitudes HTTP secuenciales."""

    if last_request_time is not None:
        elapsed = clock_func() - last_request_time
        remaining = min_delay - elapsed
        if remaining > 0:
            sleep_func(remaining)
    return clock_func()


def _fetch_with_redirects(
    session,
    url,
    timeout,
    min_delay,
    sleep_func,
    clock_func,
    last_request_time,
    skip_initial_delay=False,
):
    """Ejecuta GET sin seguir redirecciones fuera del alcance autorizado."""

    current_url = url
    for redirect_step in range(MAX_REDIRECTS + 1):
        if redirect_step == 0 and skip_initial_delay:
            last_request_time = clock_func()
        else:
            last_request_time = _enforce_min_delay(
                last_request_time, min_delay, sleep_func, clock_func
            )

        response = session.get(
            current_url,
            timeout=timeout,
            allow_redirects=False,
        )

        if response.status_code not in REDIRECT_STATUS_CODES:
            return response, current_url, None, last_request_time

        location = _get_header(response.headers, "Location")
        target_url = normalize_url(current_url, location)
        if not target_url or not is_catalogue_url(target_url):
            error = CrawlError(
                url=current_url,
                error_type="redirect_out_of_scope",
                message=f"Redirección fuera del alcance autorizado: {location}",
                status_code=response.status_code,
            )
            return None, current_url, error, last_request_time

        current_url = target_url

    error = CrawlError(
        url=url,
        error_type="too_many_redirects",
        message=f"Se superó el límite de {MAX_REDIRECTS} redirecciones.",
    )
    return None, current_url, error, last_request_time


def _compute_retry_delay(response, attempt, now_func, min_delay):
    """Calcula el tiempo de espera para reintento y valida Retry-After."""

    backoff_delay = BACKOFF_BASE_SECONDS * (2 ** attempt)
    retry_after_raw = (
        _get_header(response.headers, "Retry-After")
        if response is not None
        else None
    )
    retry_after_seconds = parse_retry_after(
        retry_after_raw,
        now=now_func(),
    )

    if retry_after_seconds is not None:
        if retry_after_seconds > MAX_RETRY_AFTER_SECONDS:
            return None, retry_after_seconds
        return max(min_delay, backoff_delay, retry_after_seconds), retry_after_seconds

    return max(min_delay, backoff_delay), None


def _fetch_page(
    session,
    url,
    sleep_func,
    clock_func,
    now_func,
    last_request_time,
):
    """Adquiere una página HTML con reintentos, backoff y validación."""

    skip_initial_delay = False

    for attempt in range(MAX_RETRIES + 1):
        try:
            response, final_url, redirect_error, last_request_time = (
                _fetch_with_redirects(
                    session=session,
                    url=url,
                    timeout=REQUEST_TIMEOUT,
                    min_delay=MIN_DELAY_SECONDS,
                    sleep_func=sleep_func,
                    clock_func=clock_func,
                    last_request_time=last_request_time,
                    skip_initial_delay=skip_initial_delay,
                )
            )
            skip_initial_delay = False
        except (requests.Timeout, requests.ConnectionError) as exc:
            if attempt < MAX_RETRIES:
                wait_time, _ = _compute_retry_delay(
                    None, attempt, now_func, MIN_DELAY_SECONDS
                )
                sleep_func(wait_time)
                skip_initial_delay = True
                continue
            error = CrawlError(
                url=url,
                error_type=type(exc).__name__.lower(),
                message=f"Error de red tras {MAX_RETRIES + 1} intentos: {exc}",
            )
            return None, url, error, last_request_time
        except requests.RequestException as exc:
            error = CrawlError(
                url=url,
                error_type="request_error",
                message=f"Error de solicitud no recuperable: {exc}",
            )
            return None, url, error, last_request_time

        if redirect_error is not None:
            return None, final_url, redirect_error, last_request_time

        if response.status_code in TRANSIENT_STATUS_CODES:
            wait_time, retry_after_seconds = _compute_retry_delay(
                response, attempt, now_func, MIN_DELAY_SECONDS
            )
            if wait_time is None:
                error = CrawlError(
                    url=final_url,
                    error_type="excessive_retry_after",
                    message=(
                        f"Retry-After excesivo ({retry_after_seconds:.1f}s > "
                        f"{MAX_RETRY_AFTER_SECONDS:.1f}s); adquisición detenida."
                    ),
                    status_code=response.status_code,
                )
                return None, final_url, error, last_request_time

            if attempt < MAX_RETRIES:
                sleep_func(wait_time)
                skip_initial_delay = True
                continue

            error = CrawlError(
                url=final_url,
                error_type="http_error",
                message=(
                    f"HTTP {response.status_code} persistente tras "
                    f"{MAX_RETRIES + 1} intentos."
                ),
                status_code=response.status_code,
            )
            return None, final_url, error, last_request_time

        if response.status_code != 200:
            error = CrawlError(
                url=final_url,
                error_type="http_error",
                message=f"Respuesta HTTP inesperada: {response.status_code}.",
                status_code=response.status_code,
            )
            return None, final_url, error, last_request_time

        if not _is_html_content_type(response.headers):
            content_type = _get_header(response.headers, "Content-Type")
            error = CrawlError(
                url=final_url,
                error_type="invalid_content_type",
                message=f"Content-Type no HTML rechazado: {content_type!r}.",
                status_code=response.status_code,
            )
            return None, final_url, error, last_request_time

        return response.content, final_url, None, last_request_time

    error = CrawlError(
        url=url,
        error_type="fetch_failed",
        message="No se pudo adquirir la página.",
    )
    return None, url, error, last_request_time


def _canonical_catalogue_url(url):
    """Unifica /index.html con / para evitar ciclos sobre la portada."""

    parsed = urlsplit(url)
    if parsed.path == "/index.html":
        return urlunsplit((parsed.scheme, parsed.netloc, "/", parsed.query, ""))
    return url


def crawl_catalogue(
    session=None,
    sleep_func=time.sleep,
    clock_func=time.monotonic,
    now_func=None,
):
    """Recorre secuencialmente el catálogo desde BASE_URL y retorna los resultados."""

    utc_now = now_func or (lambda: datetime.now(timezone.utc))
    active_session = session or requests.Session()
    owns_session = session is None

    pending_queue = deque([BASE_URL])
    queued_pages = {_canonical_catalogue_url(BASE_URL)}
    visited_pages = set()
    seen_book_urls = set()

    records = []
    pages = []
    errors = []

    duplicates_discarded = 0
    invalid_or_external_links = 0
    cycles_detected = 0
    last_request_time = None
    status = "completed"
    termination_reason = "normal_end"

    try:
        while pending_queue:
            current_url = pending_queue.popleft()
            canonical_current = _canonical_catalogue_url(current_url)
            if canonical_current in visited_pages:
                continue
            visited_pages.add(canonical_current)

            content, final_url, fetch_error, last_request_time = _fetch_page(
                session=active_session,
                url=current_url,
                sleep_func=sleep_func,
                clock_func=clock_func,
                now_func=utc_now,
                last_request_time=last_request_time,
            )

            if fetch_error is not None:
                errors.append(fetch_error)
                status = "incomplete"
                termination_reason = "fetch_error"
                break

            canonical_final = _canonical_catalogue_url(final_url)
            if canonical_final != canonical_current:
                if canonical_final in visited_pages:
                    cycles_detected += 1
                    errors.append(
                        CrawlError(
                            url=final_url,
                            error_type="pagination_cycle",
                            message=(
                                "Redirección hacia página ya visitada: "
                                f"{final_url}."
                            ),
                        )
                    )
                    status = "incomplete"
                    termination_reason = "cycle_detected"
                    break
                visited_pages.add(canonical_final)
                queued_pages.add(canonical_final)

            pages.append(CataloguePage(url=final_url, content=content))
            extraction = extract_links_with_stats(content, final_url)
            invalid_or_external_links += extraction.invalid_or_external_count

            discovered_at = utc_now().isoformat()
            for book_url in extraction.book_urls:
                if book_url in seen_book_urls:
                    duplicates_discarded += 1
                    continue
                seen_book_urls.add(book_url)
                records.append(
                    BookRecord(
                        doc_id=generate_doc_id(book_url),
                        source_url=book_url,
                        catalogue_url=final_url,
                        discovered_at=discovered_at,
                    )
                )

            if extraction.has_invalid_next:
                errors.append(
                    CrawlError(
                        url=final_url,
                        error_type="invalid_next_link",
                        message="El enlace 'next' del catálogo es inválido o externo.",
                    )
                )
                status = "incomplete"
                termination_reason = "invalid_next_link"
                break

            if extraction.next_url:
                canonical_next = _canonical_catalogue_url(extraction.next_url)
                if (
                    canonical_next in visited_pages
                    or canonical_next in queued_pages
                ):
                    cycles_detected += 1
                    errors.append(
                        CrawlError(
                            url=extraction.next_url,
                            error_type="pagination_cycle",
                            message=(
                                "Ciclo de paginación detectado hacia "
                                f"{extraction.next_url}."
                            ),
                        )
                    )
                    status = "incomplete"
                    termination_reason = "cycle_detected"
                    break

                pending_queue.append(extraction.next_url)
                queued_pages.add(canonical_next)
    finally:
        if owns_session:
            active_session.close()

    return CrawlResult(
        records=records,
        pages=pages,
        pages_crawled=len(pages),
        unique_urls=len(records),
        duplicates_discarded=duplicates_discarded,
        invalid_or_external_links=invalid_or_external_links,
        cycles_detected=cycles_detected,
        errors=errors,
        status=status,
        termination_reason=termination_reason,
    )

def save_crawl_result(result, data_dir="data"):
    """Almacena los resultados obtenidos por el crawler."""

    data_dir = Path(data_dir)

    catalogue_dir = data_dir / "raw" / "catalogue"
    processed_dir = data_dir / "processed"

    catalogue_dir.mkdir(parents=True, exist_ok=True)
    processed_dir.mkdir(parents=True, exist_ok=True)

    # 1. Guardar HTML originales
    page_metadata = []

    for page in result.pages:

        content_hash = hashlib.sha256(page.content).hexdigest()

        file_id = hashlib.sha256(
            page.url.encode("utf-8") + b"\0" + page.content
        ).hexdigest()

        html_path = catalogue_dir / f"{file_id}.html"

        html_path.write_bytes(page.content)

        page_metadata.append({
            "url": page.url,
            "html_path": html_path.relative_to(data_dir).as_posix(),
            "bytes": len(page.content),
            "sha256": content_hash
        })

    # 2. Generar manifiesto CSV
    csv_path = processed_dir / "urls.csv"

    fields = [
        "doc_id",
        "source_url",
        "catalogue_url",
        "discovered_at"
    ]

    with csv_path.open(
        "w",
        encoding="utf-8",
        newline=""
    ) as file:

        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()

        for record in result.records:
            writer.writerow(asdict(record))

    # 3. Generar reporte JSON
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "status": result.status,
        "termination_reason": result.termination_reason,
        "expected_pages": 50,
        "pages_crawled": result.pages_crawled,
        "expected_books": 1000,
        "unique_urls": result.unique_urls,
        "difference_from_expected": result.unique_urls - 1000,
        "duplicates_discarded": result.duplicates_discarded,
        "invalid_or_external_links": result.invalid_or_external_links,
        "cycles_detected": result.cycles_detected,
        "errors": [asdict(error) for error in result.errors],
        "catalogue_pages": page_metadata
    }

    report_path = processed_dir / "crawler_report.json"

    with report_path.open("w", encoding="utf-8") as file:
        json.dump(report, file, indent=4, ensure_ascii=False)

    return report

def main():

    print("Iniciando crawler de Books to Scrape...")

    result = crawl_catalogue()

    try:
        report = save_crawl_result(result)

    except OSError as error:
        print(f"Error de almacenamiento: {error}")
        return 1

    print("\n========== REPORTE DEL CRAWLER ==========")
    print("Estado:", report["status"])
    print("Páginas recorridas:", report["pages_crawled"])
    print("URLs únicas:", report["unique_urls"])
    print("Duplicados:", report["duplicates_discarded"])
    print("Enlaces inválidos:", report["invalid_or_external_links"])
    print("Ciclos detectados:", report["cycles_detected"])
    print("Errores:", len(report["errors"]))
    print("Finalización:", report["termination_reason"])

    print("\nArchivos generados:")
    print("- data/raw/catalogue/")
    print("- data/processed/urls.csv")
    print("- data/processed/crawler_report.json")

    if report["unique_urls"] != report["expected_books"]:
        print("Advertencia: diferencia frente al catálogo anunciado.")

    return 0 if (
        report["status"] == "completed"
        and report["unique_urls"] == report["expected_books"]
    ) else 1


if __name__ == "__main__":
    raise SystemExit(main())