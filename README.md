# Page Pulse

A small tool that audits any URL: fetches the page and reports HTTP status,
response time, title, meta description, H1 count, images missing alt text,
and word count.

Built for Digital Heroes Training Task.

---

## Setup

Requires Python 3.10+.

```bash
git clone <your-repo-url>
cd page-pulse
pip install -r requirements.txt

# run the app (serves both the API and the frontend at http://localhost:8000)
uvicorn app.main:app --reload

# run the tests
pytest tests/ -v
```

Open `http://localhost:8000` in a browser, paste a URL, click **Audit**.

---

## API Contract

### `GET /api/audit?url=<url>`

Fetches `<url>` and returns a JSON report.

**Query parameter**

| Name | Type   | Required | Description                                |
|------|--------|----------|--------------------------------------------|
| url  | string | yes      | Full URL to audit, including `http(s)://`  |

**Successful response — `200 OK`**

```json
{
  "url": "https://example.com",
  "final_url": "https://example.com/",
  "status_code": 200,
  "response_time_ms": 184.3,
  "content_type": "text/html; charset=utf-8",
  "is_html": true,
  "title": "Example Domain",
  "meta_description": "An example page.",
  "h1_count": 1,
  "total_images": 3,
  "images_missing_alt": 1,
  "word_count": 210,
  "note": null
}
```

If the target URL returns a non-HTML response (e.g. a JSON API, an image, a
PDF), the endpoint still returns `200 OK` — that's a valid audit result, not
a failure. Content fields (`title`, `h1_count`, etc.) are `null` and `note`
explains why:

```json
{
  "url": "https://example.com/data.json",
  "final_url": "https://example.com/data.json",
  "status_code": 200,
  "response_time_ms": 92.1,
  "content_type": "application/json",
  "is_html": false,
  "title": null,
  "meta_description": null,
  "h1_count": null,
  "total_images": null,
  "images_missing_alt": null,
  "word_count": null,
  "note": "Response content-type was 'application/json', not HTML. Skipped page-content analysis (title, headings, images, word count)."
}
```

**Error responses**

| Status | When                                              | Body                                  |
|--------|---------------------------------------------------|----------------------------------------|
| 400    | Malformed URL (no scheme, no host, empty string)   | `{"detail": "<reason>"}`               |
| 502    | DNS/connection failure reaching the target host    | `{"detail": "<reason>"}`               |
| 504    | Target host did not respond within 10 seconds      | `{"detail": "<reason>"}`               |

The endpoint never returns a raw `500` or crashes — every failure mode is
caught and translated into one of the above.

### `GET /api/health`

Returns `{"status": "ok"}`. Useful for uptime checks on free-tier hosts that
spin down idle instances.

---

## Three design decisions

**1. Non-HTML responses are a valid result, not an error.**
Early on I treated any non-HTML content-type as a failure and returned a 4xx.
But an auditor tool asked to check `https://api.example.com/data.json` isn't
being misused — it's doing its job by reporting "this isn't a webpage."
So `is_html: false` with a `note` explaining what happened felt more honest
than an error status, and it means the frontend never has to special-case
an "error" that isn't really an error.

**2. Status codes are split by whose fault the failure is.**
`400` is used only for things the *caller* got wrong (malformed URL).
`502`/`504` are used for things the *target site or network* did (unreachable,
too slow). This mirrors how proxies/gateways are conventionally expected to
report failures, and it makes the frontend's error handling simple: anything
`>= 500` is "the site had a problem," anything `>= 400` is "check your input."

**3. Parsing logic is a pure function, separated from the network call.**
`extract_report(html: str) -> dict` takes an HTML string and returns the
report, with no `httpx` or FastAPI involved. This is why the test suite
doesn't need real network access at all — the parsing tests just call it
directly, and the API-level tests mock the network boundary with `respx`.
If I had another day, this is also the piece I'd most want to expand test
coverage for (see below).

---

## What I'd change with another day

- **Word count is naive.** It splits on whitespace/word characters after
  stripping `<script>`/`<style>`, so it doesn't handle things like code
  blocks or `<pre>` content specially. A production version would probably
  let the caller choose "readable text only" vs "everything visible."
- **No caching / rate limiting.** Right now every audit hits the target URL
  fresh. For a public tool, I'd add a short-lived cache per URL and basic
  rate limiting to avoid it being used to hammer arbitrary third-party sites.
- **Single-page frontend only.** It's intentionally minimal (one input, one
  result panel) to match the scope of the task; a real version would keep
  audit history and let you compare two runs of the same URL over time.

---

## Project structure

```
page-pulse/
├── app/
│   ├── main.py          # FastAPI app: validation, fetch, parsing, routes
│   └── static/
│       └── index.html   # Frontend: input + result rendering
├── tests/
│   └── test_audit.py    # Unit tests (parsing) + API tests (mocked network)
├── requirements.txt
└── README.md
```
