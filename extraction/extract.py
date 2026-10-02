import base64
import logging
import os
from dotenv import load_dotenv
import pymupdf as fitz
import pdfplumber
from openai import OpenAI
logger = logging.getLogger(__name__)

MIN_TEXT_LENGTH = 50
VISION_MODEL = "gpt-4o"
RENDER_DPI = 200
X_TOLERANCE = 5
load_dotenv(override=True)

def _extract_digital_text(pdf_path: str) -> str:
    parts = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text(x_tolerance=X_TOLERANCE)
            if page_text:
                parts.append(page_text)
    return "\n".join(parts).strip()


def _render_pdf_to_images(pdf_path: str) -> list[bytes]:
    images = []
    doc = fitz.open(pdf_path)
    try:
        zoom = RENDER_DPI / 72
        matrix = fitz.Matrix(zoom, zoom)
        for page in doc:
            pix = page.get_pixmap(matrix=matrix)
            images.append(pix.tobytes("png"))
    finally:
        doc.close()
    return images


def _extract_via_vision(pdf_path: str, client: OpenAI) -> str:
    images = _render_pdf_to_images(pdf_path)

    content = [
        {
            "type": "text",
            "text": (
                "Extract all text from this document exactly as it appears, "
                "preserving layout and reading order as best you can. "
                "Return only the extracted text, no commentary."
            ),
        }
    ]
    for image_bytes in images:
        b64 = base64.b64encode(image_bytes).decode("utf-8")
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{b64}"},
            }
        )

    response = client.chat.completions.create(
        model=VISION_MODEL,
        messages=[{"role": "user", "content": content}],
    )
    return (response.choices[0].message.content or "").strip()


def extract_text(pdf_path: str, client: OpenAI | None = None) -> dict:
    """Extract raw text from a PDF.

    Tries pdfplumber first. If the extracted text is empty or below
    MIN_TEXT_LENGTH (indicating a scanned document), falls back to
    OpenAI's vision API on rasterized page images.

    Returns {"text": str, "source": "digital"|"vision"}.
    """
    digital_text = _extract_digital_text(pdf_path)
    if len(digital_text) >= MIN_TEXT_LENGTH:
        return {"text": digital_text, "source": "digital"}

    logger.info(
        "Digital text below threshold (%d chars) for %s, falling back to vision",
        len(digital_text),
        pdf_path,
    )

    client = client or OpenAI(api_key=os.environ["OPENAI_API_KEY"])
    vision_text = _extract_via_vision(pdf_path, client)
    return {"text": vision_text, "source": "vision"}
