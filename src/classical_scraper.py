from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup


TITLE_SELECTOR = ".product_main h1"
CATEGORY_SELECTOR = "ul.breadcrumb li:nth-child(3) a"
DESCRIPTION_SELECTOR = "#product_description + p"
RATING_SELECTOR = ".product_main .star-rating"
AVAILABILITY_SELECTOR = ".product_main .availability"
IMAGE_SELECTOR = "#product_gallery img[src]"

RATING_MAP = {
    "One": 1,
    "Two": 2,
    "Three": 3,
    "Four": 4,
    "Five": 5,
}

CURRENCY_MAP = {
    "£": "GBP",
    "$": "USD",
    "€": "EUR",
}


@dataclass(frozen=True)
class DownloadedPageInput:
    """Contrato de entrada por ficha proveniente de M2."""

    doc_id: str
    source_url: str
    final_url: str | None
    html_bytes: bytes


@dataclass(frozen=True)
class FieldExtractionError:
    """Error granular registrado al extraer o normalizar un campo."""

    field: str
    error_type: str
    message: str
    raw_value: str | None = None


@dataclass(frozen=True)
class BookExtractionRecord:
    """Registro de los trece atributos del contrato de datos."""

    doc_id: str
    book_id: str | None
    title: str | None
    category: str | None
    description: str | None
    price: Decimal | None
    currency: str | None
    rating: int | None
    available_stock: int | None
    number_of_reviews: int | None
    image_url: str | None
    source_url: str
    scraped_at: str


@dataclass(frozen=True)
class ExtractionResult:
    """Resultado completo de la extracción de una ficha individual."""

    record: BookExtractionRecord
    errors: list[FieldExtractionError]


def _normalize_whitespace(text):
    """Colapsa espacios y saltos de línea preservando el contenido sustantivo."""

    if text is None:
        return None
    normalized = " ".join(str(text).split())
    return normalized if normalized else None


def _extract_simple_text(soup, selector, field_name, errors):
    """Extrae texto normalizado para un selector CSS único."""

    element = soup.select_one(selector)
    if element is None:
        errors.append(
            FieldExtractionError(
                field=field_name,
                error_type="missing_field",
                message=f"No se encontró el selector '{selector}'.",
            )
        )
        return None

    value = _normalize_whitespace(element.get_text())
    if value is None:
        errors.append(
            FieldExtractionError(
                field=field_name,
                error_type="empty_field",
                message=f"El elemento '{selector}' no contiene texto.",
            )
        )
        return None

    return value


def _extract_rating(soup, errors):
    """Convierte la clase CSS de valoración en un entero de 1 a 5."""

    element = soup.select_one(RATING_SELECTOR)
    if element is None:
        errors.append(
            FieldExtractionError(
                field="rating",
                error_type="missing_field",
                message=f"No se encontró el selector '{RATING_SELECTOR}'.",
            )
        )
        return None

    classes = element.get("class") or []
    matched = [RATING_MAP[cls] for cls in classes if cls in RATING_MAP]
    if len(matched) != 1:
        errors.append(
            FieldExtractionError(
                field="rating",
                error_type="invalid_value",
                message="No se pudo interpretar la clase de valoración.",
                raw_value=" ".join(classes),
            )
        )
        return None

    return matched[0]


def _extract_available_stock(soup, errors):
    """Extrae la cantidad de stock diferenciando cero de desconocido."""

    element = soup.select_one(AVAILABILITY_SELECTOR)
    if element is None:
        errors.append(
            FieldExtractionError(
                field="available_stock",
                error_type="missing_field",
                message=f"No se encontró el selector '{AVAILABILITY_SELECTOR}'.",
            )
        )
        return None

    text = _normalize_whitespace(element.get_text())
    if text is None:
        errors.append(
            FieldExtractionError(
                field="available_stock",
                error_type="empty_field",
                message="El texto de disponibilidad está vacío.",
            )
        )
        return None

    match = re.fullmatch(
        r"(?:in\s+stock\s*\(\s*(\d+)\s+available\s*\)|(\d+)\s+available)",
        text,
        flags=re.IGNORECASE,
    )
    if match:
        quantity = match.group(1) or match.group(2)
        return int(quantity)

    if re.fullmatch(r"out\s+of\s+stock", text, flags=re.IGNORECASE):
        return 0

    errors.append(
        FieldExtractionError(
            field="available_stock",
            error_type="invalid_value",
            message="El texto de disponibilidad no indica cantidad ni agotado.",
            raw_value=text,
        )
    )
    return None


def _extract_image_url(soup, base_url, errors):
    """Resuelve la URL de portada respecto a la URL base sin descargarla."""

    element = soup.select_one(IMAGE_SELECTOR)
    if element is None:
        errors.append(
            FieldExtractionError(
                field="image_url",
                error_type="missing_field",
                message=f"No se encontró el selector '{IMAGE_SELECTOR}'.",
            )
        )
        return None

    raw_src = _normalize_whitespace(element.get("src"))
    if raw_src is None:
        errors.append(
            FieldExtractionError(
                field="image_url",
                error_type="empty_field",
                message="El atributo src de la imagen está vacío.",
            )
        )
        return None

    try:
        resolved = urljoin(base_url, raw_src)
        parsed = urlsplit(resolved)
        _ = parsed.port
    except ValueError:
        errors.append(
            FieldExtractionError(
                field="image_url",
                error_type="invalid_value",
                message="La URL de la imagen está malformada.",
                raw_value=raw_src,
            )
        )
        return None

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        errors.append(
            FieldExtractionError(
                field="image_url",
                error_type="invalid_value",
                message="La URL resuelta de la imagen no es válida.",
                raw_value=raw_src,
            )
        )
        return None

    return resolved


def _extract_product_info_table(soup):
    """Construye un mapa encabezado -> valor desde las filas de Product Information."""

    info = {}
    for row in soup.select("table tr"):
        th = row.find("th")
        td = row.find("td")
        if th is None or td is None:
            continue
        header = _normalize_whitespace(th.get_text())
        if header is None:
            continue
        key = header.lower()
        if key not in info:
            info[key] = _normalize_whitespace(td.get_text())
    return info


def _extract_upc(product_info, errors):
    """Extrae el UPC preservándolo como cadena."""

    if "upc" not in product_info:
        errors.append(
            FieldExtractionError(
                field="book_id",
                error_type="missing_field",
                message="No se encontró la fila 'UPC' en Product Information.",
            )
        )
        return None

    value = product_info["upc"]
    if value is None:
        errors.append(
            FieldExtractionError(
                field="book_id",
                error_type="empty_field",
                message="La fila 'UPC' está vacía.",
            )
        )
        return None

    return str(value)


def _extract_price_and_currency(product_info, errors):
    """Extrae el precio como Decimal y la moneda ISO a partir del símbolo."""

    if "price (incl. tax)" not in product_info:
        errors.append(
            FieldExtractionError(
                field="price",
                error_type="missing_field",
                message="No se encontró la fila 'Price (incl. tax)'.",
            )
        )
        errors.append(
            FieldExtractionError(
                field="currency",
                error_type="missing_field",
                message="No se encontró la fila 'Price (incl. tax)'.",
            )
        )
        return None, None

    raw_price = product_info["price (incl. tax)"]
    if raw_price is None:
        errors.append(
            FieldExtractionError(
                field="price",
                error_type="empty_field",
                message="La fila 'Price (incl. tax)' está vacía.",
            )
        )
        errors.append(
            FieldExtractionError(
                field="currency",
                error_type="empty_field",
                message="La fila 'Price (incl. tax)' está vacía.",
            )
        )
        return None, None

    currency = None
    for symbol, iso_code in CURRENCY_MAP.items():
        if symbol in raw_price:
            currency = iso_code
            break

    if currency is None:
        errors.append(
            FieldExtractionError(
                field="currency",
                error_type="invalid_value",
                message="No se reconoció el símbolo monetario del precio.",
                raw_value=raw_price,
            )
        )

    match = re.match(r"^\s*[£$€]?\s*([0-9]+(?:\.[0-9]+)?)\s*$", raw_price)
    if not match:
        errors.append(
            FieldExtractionError(
                field="price",
                error_type="invalid_value",
                message="No se pudo convertir el precio a Decimal.",
                raw_value=raw_price,
            )
        )
        return None, currency

    try:
        price = Decimal(match.group(1))
    except InvalidOperation:
        errors.append(
            FieldExtractionError(
                field="price",
                error_type="invalid_value",
                message="Error al construir Decimal para el precio.",
                raw_value=raw_price,
            )
        )
        return None, currency

    return price, currency


def _extract_number_of_reviews(product_info, errors):
    """Extrae el número de reseñas como entero no negativo."""

    if "number of reviews" not in product_info:
        errors.append(
            FieldExtractionError(
                field="number_of_reviews",
                error_type="missing_field",
                message="No se encontró la fila 'Number of reviews'.",
            )
        )
        return None

    raw_reviews = product_info["number of reviews"]
    if raw_reviews is None:
        errors.append(
            FieldExtractionError(
                field="number_of_reviews",
                error_type="empty_field",
                message="La fila 'Number of reviews' está vacía.",
            )
        )
        return None

    if not re.fullmatch(r"\d+", raw_reviews):
        errors.append(
            FieldExtractionError(
                field="number_of_reviews",
                error_type="invalid_value",
                message="El valor de 'Number of reviews' no es un entero válido.",
                raw_value=raw_reviews,
            )
        )
        return None

    return int(raw_reviews)


def extract_book_from_html(
    html_bytes,
    doc_id,
    source_url,
    final_url=None,
    now_func=None,
):
    """Extrae los 13 atributos de una ficha HTML en bytes junto con errores por campo."""

    utc_now = now_func or (lambda: datetime.now(timezone.utc))
    scraped_at = utc_now().isoformat()
    base_url = final_url if final_url else source_url

    soup = BeautifulSoup(html_bytes, "html.parser")
    errors = []

    title = _extract_simple_text(soup, TITLE_SELECTOR, "title", errors)
    category = _extract_simple_text(soup, CATEGORY_SELECTOR, "category", errors)
    description = _extract_simple_text(
        soup, DESCRIPTION_SELECTOR, "description", errors
    )
    rating = _extract_rating(soup, errors)
    available_stock = _extract_available_stock(soup, errors)
    image_url = _extract_image_url(soup, base_url, errors)

    product_info = _extract_product_info_table(soup)
    book_id = _extract_upc(product_info, errors)
    price, currency = _extract_price_and_currency(product_info, errors)
    number_of_reviews = _extract_number_of_reviews(product_info, errors)

    record = BookExtractionRecord(
        doc_id=doc_id,
        book_id=book_id,
        title=title,
        category=category,
        description=description,
        price=price,
        currency=currency,
        rating=rating,
        available_stock=available_stock,
        number_of_reviews=number_of_reviews,
        image_url=image_url,
        source_url=source_url,
        scraped_at=scraped_at,
    )

    return ExtractionResult(record=record, errors=errors)


def extract_book(page: DownloadedPageInput, now_func=None):
    """Extrae una ficha recibida mediante el contrato DownloadedPageInput."""

    return extract_book_from_html(
        html_bytes=page.html_bytes,
        doc_id=page.doc_id,
        source_url=page.source_url,
        final_url=page.final_url,
        now_func=now_func,
    )
