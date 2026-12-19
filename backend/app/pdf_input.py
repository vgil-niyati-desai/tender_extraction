from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path

import pymupdf


class PDFInputError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PDFPage:
    page_number: int
    text_layer: str
    image_data_url: str
    text_layer_present: bool


def inspect_pdf(data: bytes, max_pages: int) -> tuple[pymupdf.Document, int]:
    if not data.startswith(b"%PDF-"):
        raise PDFInputError("INVALID_PDF", "The uploaded file is not a valid PDF.")
    try:
        document = pymupdf.open(stream=data, filetype="pdf")
    except (pymupdf.FileDataError, ValueError, RuntimeError) as error:
        raise PDFInputError("INVALID_PDF", "The PDF could not be opened.") from error
    if document.needs_pass:
        document.close()
        raise PDFInputError("ENCRYPTED_PDF", "Password-protected PDFs are not supported.")
    page_count = document.page_count
    if page_count < 1:
        document.close()
        raise PDFInputError("EMPTY_PDF", "The PDF contains no pages.")
    if page_count > max_pages:
        document.close()
        raise PDFInputError(
            "PAGE_LIMIT_EXCEEDED",
            f"The PDF has {page_count} pages; this application accepts at most {max_pages}.",
        )
    return document, page_count


def page_image_data_url(
    page: pymupdf.Page,
    max_side: int = 1800,
    clip: pymupdf.Rect | None = None,
) -> str:
    rect = clip or page.rect
    if rect.width <= 0 or rect.height <= 0:
        raise PDFInputError("INVALID_PAGE_DIMENSIONS", "A PDF page has invalid dimensions.")
    scale = min(3.0, max_side / max(rect.width, rect.height))
    pixmap = page.get_pixmap(
        matrix=pymupdf.Matrix(scale, scale),
        clip=rect if clip is not None else None,
        alpha=False,
    )
    image = pixmap.tobytes("jpeg", jpg_quality=88)
    encoded = base64.b64encode(image).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def split_page_region(rect: pymupdf.Rect) -> list[pymupdf.Rect]:
    mid_y = rect.y0 + rect.height / 2
    overlap_y = rect.height * 0.12
    return [
        pymupdf.Rect(rect.x0, rect.y0, rect.x1, mid_y + overlap_y),
        pymupdf.Rect(rect.x0, mid_y - overlap_y, rect.x1, rect.y1),
    ]


def page_image_tiles(
    page: pymupdf.Page,
    max_side: int = 1400,
    clip: pymupdf.Rect | None = None,
) -> list[str]:
    parent = clip or page.rect
    return [
        page_image_data_url(page, max_side=max_side, clip=region)
        for region in split_page_region(parent)
    ]


def read_page(
    document: pymupdf.Document,
    page_number: int,
    image_max_side: int = 1800,
) -> PDFPage:
    page = document.load_page(page_number - 1)
    text = page.get_text("text", sort=True).strip()
    return PDFPage(
        page_number=page_number,
        text_layer=text,
        image_data_url=page_image_data_url(page, max_side=image_max_side),
        text_layer_present=bool(text),
    )


def save_page_image(document: pymupdf.Document, page_number: int, target: Path) -> None:
    page = document.load_page(page_number - 1)
    data_url = page_image_data_url(page)
    encoded = data_url.split(",", 1)[1]
    target.write_bytes(base64.b64decode(encoded))
