"""
Page Pulse - a small tool that audits a URL and reports basic SEO/health signals.

Design decisions (see README.md for the full reasoning):
1. Non-HTML responses are NOT treated as errors - they're a valid audit result.
2. Network/DNS failures -> 502, timeouts -> 504, malformed input -> 400.
   Anything the caller did wrong is 4xx; anything the target server/network
   did wrong is 5xx. The endpoint itself never crashes or returns a raw 500.
3. Parsing logic (extract_report) is a pure function, separated from the
   network call, so it can be unit tested without hitting the network.
"""

import re
import time
from typing import Optional
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel

app = FastAPI(title="Page Pulse", version="1.0.0")

# Wide-open CORS: this is a small public audit tool with no auth/user data,
# and the frontend may be served from a different origin than the API.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

REQUEST_TIMEOUT_SECONDS = 10.0
MAX_REDIRECTS = 5


class AuditReport(BaseModel):
    url: str
    final_url: Optional[str] = None
    status_code: Optional[int] = None
    response_time_ms: Optional[float] = None
    content_type: Optional[str] = None
    is_html: bool = False
    title: Optional[str] = None
    meta_description: Optional[str] = None
    h1_count: Optional[int] = None
    total_images: Optional[int] = None
    images_missing_alt: Optional[int] = None
    word_count: Optional[int] = None
    note: Optional[str] = None


def validate_url(raw_url: str) -> str:
    """Validate the shape of a URL. Raises HTTPException(400) if malformed."""
    raw_url = raw_url.strip()
    if not raw_url:
        raise HTTPException(status_code=400, detail="URL must not be empty.")

    parsed = urlparse(raw_url)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status_code=400,
            detail="URL must start with http:// or https://.",
        )
    if not parsed.netloc:
        raise HTTPException(status_code=400, detail="URL is missing a host.")

    # basic sanity check on the host itself
    host_pattern = re.compile(
        r"^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}$|^localhost$|^(\d{1,3}\.){3}\d{1,3}$"
    )
    hostname = parsed.hostname or ""
    if not host_pattern.match(hostname):
        raise HTTPException(status_code=400, detail=f"'{hostname}' is not a valid host.")

    return raw_url


def extract_report(html: str) -> dict:
    """
    Pure parsing function: given raw HTML, return the structured signals.
    Kept separate from network code so it's trivially unit-testable.
    """
    soup = BeautifulSoup(html, "html.parser")

    title_tag = soup.title
    title = title_tag.get_text(strip=True) if title_tag and title_tag.string else None

    meta_tag = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    meta_description = meta_tag.get("content", "").strip() if meta_tag else None
    if meta_description == "":
        meta_description = None

    h1_count = len(soup.find_all("h1"))

    images = soup.find_all("img")
    total_images = len(images)
    images_missing_alt = sum(
        1 for img in images if not img.get("alt") or not img.get("alt").strip()
    )

    # Strip non-visible content before counting words
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text(separator=" ")
    words = re.findall(r"\b[\w'-]+\b", text)
    word_count = len(words)

    return {
        "title": title,
        "meta_description": meta_description,
        "h1_count": h1_count,
        "total_images": total_images,
        "images_missing_alt": images_missing_alt,
        "word_count": word_count,
    }


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.get("/api/audit", response_model=AuditReport)
async def audit(url: str = Query(..., description="The URL to audit, including http:// or https://")):
    validated_url = validate_url(url)

    start = time.perf_counter()
    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=True,
            max_redirects=MAX_REDIRECTS,
            headers={"User-Agent": "PagePulse-Auditor/1.0 (+https://digitalheroesco.com)"},
        ) as client:
            response = await client.get(validated_url)
    except httpx.TimeoutException:
        raise HTTPException(
            status_code=504,
            detail=f"Timed out after {REQUEST_TIMEOUT_SECONDS:.0f}s waiting for {validated_url}.",
        )
    except httpx.TooManyRedirects:
        raise HTTPException(status_code=502, detail="Too many redirects.")
    except httpx.ConnectError:
        raise HTTPException(
            status_code=502,
            detail=f"Could not connect to {validated_url}. Check the URL and try again.",
        )
    except httpx.RequestError as exc:
        raise HTTPException(status_code=502, detail=f"Network error while fetching URL: {exc}")

    elapsed_ms = round((time.perf_counter() - start) * 1000, 1)

    content_type = response.headers.get("content-type", "")
    is_html = "text/html" in content_type.lower()

    report = {
        "url": validated_url,
        "final_url": str(response.url),
        "status_code": response.status_code,
        "response_time_ms": elapsed_ms,
        "content_type": content_type or None,
        "is_html": is_html,
    }

    if not is_html:
        report["note"] = (
            f"Response content-type was '{content_type or 'unknown'}', not HTML. "
            "Skipped page-content analysis (title, headings, images, word count)."
        )
        return AuditReport(**report)

    try:
        parsed = extract_report(response.text)
    except Exception as exc:  # never let a parsing edge case crash the endpoint
        report["note"] = f"Page was HTML but could not be fully parsed: {exc}"
        return AuditReport(**report)

    report.update(parsed)
    return AuditReport(**report)


# Serve the frontend as static files, so the whole app is one deployable unit.
app.mount("/", StaticFiles(directory="app/static", html=True), name="static")
