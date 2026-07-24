"""
Tests for Page Pulse.

- extract_report() is pure/offline: tested directly with sample HTML strings.
- The /api/audit endpoint's network calls are mocked with respx, so tests
  run fast and don't depend on the internet being available.
"""

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.main import app, extract_report, validate_url
from fastapi import HTTPException

client = TestClient(app)


# ---------------------------------------------------------------------------
# Unit tests for the pure parsing logic
# ---------------------------------------------------------------------------

def test_extract_report_happy_path():
    html = """
    <html>
      <head>
        <title>My Great Page</title>
        <meta name="description" content="A page about testing.">
      </head>
      <body>
        <h1>Welcome</h1>
        <h1>Second heading (unusual but valid HTML)</h1>
        <img src="a.png" alt="a picture">
        <img src="b.png">
        <p>Some words here for the word counter to count up nicely.</p>
      </body>
    </html>
    """
    report = extract_report(html)

    assert report["title"] == "My Great Page"
    assert report["meta_description"] == "A page about testing."
    assert report["h1_count"] == 2
    assert report["total_images"] == 2
    assert report["images_missing_alt"] == 1
    assert report["word_count"] > 0


def test_extract_report_missing_title_and_meta():
    """Failure-adjacent case: page has none of the optional signals."""
    html = "<html><body><p>Just some text, no head tags at all.</p></body></html>"
    report = extract_report(html)

    assert report["title"] is None
    assert report["meta_description"] is None
    assert report["h1_count"] == 0
    assert report["total_images"] == 0
    assert report["images_missing_alt"] == 0
    assert report["word_count"] > 0


def test_extract_report_empty_alt_counts_as_missing():
    html = '<html><body><img src="x.png" alt=""><img src="y.png" alt="   "></body></html>'
    report = extract_report(html)
    assert report["total_images"] == 2
    assert report["images_missing_alt"] == 2  # empty/whitespace alt is not real alt text


# ---------------------------------------------------------------------------
# Unit tests for URL validation
# ---------------------------------------------------------------------------

def test_validate_url_rejects_missing_scheme():
    with pytest.raises(HTTPException) as exc_info:
        validate_url("example.com")
    assert exc_info.value.status_code == 400


def test_validate_url_rejects_empty_string():
    with pytest.raises(HTTPException) as exc_info:
        validate_url("   ")
    assert exc_info.value.status_code == 400


def test_validate_url_accepts_valid_url():
    assert validate_url("https://example.com/page") == "https://example.com/page"


# ---------------------------------------------------------------------------
# API-level tests (happy path + failure cases), network mocked with respx
# ---------------------------------------------------------------------------

def test_api_happy_path():
    with respx.mock:
        respx.get("https://example.com/").mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text="<html><head><title>Example</title></head><body><h1>Hi</h1></body></html>",
            )
        )
        response = client.get("/api/audit", params={"url": "https://example.com/"})

    assert response.status_code == 200
    data = response.json()
    assert data["status_code"] == 200
    assert data["is_html"] is True
    assert data["title"] == "Example"
    assert data["h1_count"] == 1


def test_api_failure_invalid_url_format():
    """Failure case 1: malformed URL should be a clean 400, not a crash."""
    response = client.get("/api/audit", params={"url": "not-a-url"})
    assert response.status_code == 400
    assert "detail" in response.json()


def test_api_failure_connection_error():
    """Failure case 2: unreachable host should be a clean 502, not a crash."""
    with respx.mock:
        respx.get("https://unreachable-example.test/").mock(
            side_effect=httpx.ConnectError("connection refused")
        )
        response = client.get(
            "/api/audit", params={"url": "https://unreachable-example.test/"}
        )

    assert response.status_code == 502
    assert "detail" in response.json()


def test_api_failure_timeout():
    """Extra failure case: timeouts are reported cleanly as 504."""
    with respx.mock:
        respx.get("https://slow-example.test/").mock(
            side_effect=httpx.TimeoutException("timed out")
        )
        response = client.get("/api/audit", params={"url": "https://slow-example.test/"})

    assert response.status_code == 504


def test_api_non_html_response_does_not_crash():
    """Non-HTML content-type is handled gracefully, not treated as an error."""
    with respx.mock:
        respx.get("https://example.com/file.json").mock(
            return_value=httpx.Response(
                200,
                headers={"content-type": "application/json"},
                text='{"key": "value"}',
            )
        )
        response = client.get(
            "/api/audit", params={"url": "https://example.com/file.json"}
        )

    assert response.status_code == 200
    data = response.json()
    assert data["is_html"] is False
    assert data["note"] is not None
    assert data["title"] is None
