"""Extract page-addressable OCR text using the configured Marker service."""

import re
from pathlib import Path

import httpx

from .config import settings

PAGE_BATCH_SIZE = 4
PAGE_MARKER = re.compile(r"^\{(\d+)\}-{48}[ \t]*\r?$", re.MULTILINE)
GENERATED_IMAGE_LINK = re.compile(r"^!\[\]\(_page_\d+_[^\s)]+\)[ \t]*\r?$", re.MULTILINE)


async def ocr_pdf(path, page_count):
    if not settings.marker_api_url:
        raise ValueError("برای پردازش PDF اسکن‌شده، نشانی سرویس Marker را در تنظیمات سرور وارد کنید.")

    data = Path(path).read_bytes()
    key = settings.marker_api_key.get_secret_value()
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    pages = []
    async with httpx.AsyncClient(
        timeout=settings.marker_timeout_seconds, headers=headers, follow_redirects=False
    ) as client:
        for start in range(0, page_count, PAGE_BATCH_SIZE):
            end = min(start + PAGE_BATCH_SIZE, page_count) - 1
            try:
                response = await client.post(
                    settings.marker_api_url,
                    files={"file": ("document.pdf", data, "application/pdf")},
                    data={
                        "mode": "fast",
                        "force_ocr": "true",
                        "paginate_output": "true",
                        "output_format": "markdown",
                        "page_range": str(start) if start == end else f"{start}-{end}",
                    },
                )
                response.raise_for_status()
            except httpx.HTTPError as exc:
                raise ValueError("ارتباط با سرویس OCR برقرار نشد. سرویس Marker را بررسی کنید و دوباره تلاش کنید.") from exc

            try:
                result = response.json()
            except ValueError as exc:
                raise ValueError("پاسخ سرویس OCR معتبر نیست.") from exc
            if not isinstance(result, dict) or result.get("success") is False or not isinstance(result.get("output"), str):
                raise ValueError("پاسخ سرویس OCR معتبر نیست.")
            markdown = result["output"]
            markers = list(PAGE_MARKER.finditer(markdown))
            if [int(marker[1]) for marker in markers] != list(range(start, end + 1)):
                raise ValueError("شمارهٔ صفحه‌ها در خروجی سرویس OCR با PDF یکسان نیست.")
            for index, marker in enumerate(markers):
                end_pos = markers[index + 1].start() if index + 1 < len(markers) else len(markdown)
                text = GENERATED_IMAGE_LINK.sub("", markdown[marker.end():end_pos]).strip()
                pages.append((int(marker[1]) + 1, text))
    if not any(text for _, text in pages):
        raise ValueError("متن قابل استخراج در خروجی OCR پیدا نشد.")
    return pages
