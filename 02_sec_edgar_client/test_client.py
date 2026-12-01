import pytest
from datetime import date
import httpx

from client import InvalidCIKError, normalize_cik, SECEdgarClient, SECTransientError, SECAuthError, SECNotFoundError, SECPermanentError

def sample_payload() -> dict:
    return {
        "cik": "320193",
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000320193-25-000010",
                    "0000320193-25-000020",
                    "0000320193-25-000030",
                    "0000320193-24-000040",
                ],
                "filingDate": [
                    "2025-11-01",
                    "2025-10-15",
                    "2025-09-30",
                    "2024-09-30",
                ],
                "form": ["10-Q", "8-K", "10-K", "10-K"],
                "primaryDocument": [
                    "aapl-q3.htm",
                    "aapl-8k.htm",
                    "aapl-2025-10k.htm",
                    "aapl-2024-10k.htm",
                ],
            }
        },
    }

def sample_payload_since() -> dict:
    return {
        "cik": "320193",
        "name": "Apple Inc.",
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "accessionNumber": [
                    "0000320193-25-000001",
                    "0000320193-25-000002",
                    "0000320193-25-000003",
                    "0000320193-25-000004",
                    "0000320193-24-000005",
                ],
                "filingDate": [
                    "2025-11-01",  # after boundary, different form (10-Q)
                    "2025-10-01",  # 1 day after boundary (10-K)
                    "2025-09-30",  # exact boundary date (10-K)
                    "2025-09-29",  # 1 day before boundary (10-K)
                    "2024-09-30",  # much older (8-K)
                ],
                "form": ["10-Q", "10-K", "10-K", "10-K", "8-K"],
                "primaryDocument": [
                    "aapl-q3.htm",
                    "aapl-oct-10k.htm",
                    "aapl-sep30-10k.htm",
                    "aapl-sep29-10k.htm",
                    "aapl-2024-8k.htm",
                ],
            }
        },
    }


def test_normalize_cik_valid() -> None:
    cik = normalize_cik("  320193    ")

    assert cik == "0000320193"

@pytest.mark.parametrize("bad_cik", ["", "   ", "abcde", "12345678901"])
def test_normalize_cik_invalid(bad_cik: str) -> None:
    with pytest.raises(InvalidCIKError) as exc_info:
        normalize_cik(bad_cik)

    assert "invalid" in str(exc_info.value).strip().lower()

def test_get_submissions_happy_path() -> None:
    # 1. Arrange: capture what the client sends, and return a fake 200 JSON response
    captured_user_agent: str | None=None
    captured_url: str | None=None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_user_agent, captured_url

        captured_user_agent = request.headers.get("User-Agent")
        captured_url = str(request.url)

        return httpx.Response(
            200,
            json = sample_payload()
        )

    transport = httpx.MockTransport(handler)

    # 2. Act: inject the mock transport and call the real client method
    with SECEdgarClient(user_agent="user_agent", base_delay=0.0, transport=transport) as client:
        submission = client.get_submissions("320193")

    # 3. Assert: verify BOTH what was sent AND what came back parsed
    assert captured_user_agent == "user_agent"
    assert captured_url == "https://data.sec.gov/submissions/CIK0000320193.json"
    assert submission.name == "Apple Inc."
    assert submission.tickers == ["AAPL"]
    assert submission.cik == "0000320193"
    assert len(submission.filings) == 4
    assert submission.filings[0].filing_date == date(2025, 11, 1)
    assert submission.filings[0].form == "10-Q"

def test_form_filter_before_limit() -> None:
    # 1. Arrange: capture what the client sends, and return a fake 200 JSON response

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=sample_payload()
        )

    transport = httpx.MockTransport(handler)

    # 2. Act
    with SECEdgarClient(user_agent="user_agent", base_delay=0.0, transport=transport) as client:
        submission = client.get_submissions("320193", form="   10-k  ", limit=1)

    # 3. Assert
    assert len(submission.filings) == 1
    assert submission.filings[0].form == "10-K"
    assert submission.cik == "0000320193"
    assert submission.filings[0].accession_number == "0000320193-25-000030"

def test_retry_then_succeed() -> None:
    # 1. Arrange
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls < 3:
            return httpx.Response(429)
        return httpx.Response(200, json=sample_payload())

    transport = httpx.MockTransport(handler)

    # 2. Act
    with SECEdgarClient(user_agent="user_agent", max_retries=3, base_delay=0.0, transport=transport) as client:
        submission = client.get_submissions("320193")

    # 3. Assert
    assert submission.name == "Apple Inc."
    assert calls == 3

def test_retries_exhausted() -> None:
    calls = 0
    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(503)

    transport = httpx.MockTransport(handler)

    # 2. Act
    with SECEdgarClient(user_agent="user_agent", max_retries=3, base_delay=0.0, transport=transport) as client:
        with pytest.raises(SECTransientError) as exc_info:
            client.get_submissions("320193")

    assert str(exc_info.value) == "Server error 503 after retries."
    assert calls == 4

def test_read_timeout_error() -> None:
    calls = 0
    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out")

    transport = httpx.MockTransport(handler)

    # 2. Act
    with SECEdgarClient(user_agent="user_agent", max_retries=3, base_delay=0.0, transport=transport) as client:
        with pytest.raises(SECTransientError) as exc_info:
            client.get_submissions("320193")

    assert "timed out" in str(exc_info.value).strip().lower()
    assert calls == 4

@pytest.mark.parametrize("status_code, expected_exc", [(403, SECAuthError), (404, SECNotFoundError), (400, SECPermanentError)])
def test_fail_fast(status_code: int, expected_exc: type[Exception]) -> None:
    calls = 0
    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code)

    transport = httpx.MockTransport(handler)

    with SECEdgarClient(user_agent="user_agent", base_delay=0.0, transport=transport) as client:
        with pytest.raises(expected_exc) as exc_info:
            client.get_submissions("320193")

    assert calls == 1

def test_invalid_config_inputs() -> None:
    calls = 0
    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(429)

    transport = httpx.MockTransport(handler)

    with pytest.raises(ValueError):
        SECEdgarClient(user_agent=" ")

    with pytest.raises(ValueError):
        SECEdgarClient(user_agent="user_agent", max_retries=-1)

    with pytest.raises(ValueError):
        SECEdgarClient(user_agent="user_agent", base_delay=-0.5)

    with SECEdgarClient(user_agent="user_agent", transport=transport) as client:
        with pytest.raises(ValueError):
            client.get_submissions("320193", limit=0)

    assert calls == 0

def test_invalid_json() -> None:
    def handler(request: httpx.Request) ->httpx.Response:
        return httpx.Response(200, text="<html>Not JSON</html>")

    transport = httpx.MockTransport(handler)

    with SECEdgarClient(user_agent="user_agent", transport=transport) as client:
        with pytest.raises(SECPermanentError):
            client.get_submissions("320193")

@pytest.mark.parametrize(
    "since, result, form, limit",
    [
        (date(2025, 9, 30), 3, None, None),
        (date(2025, 9, 30), 2, "10-K", 2),
        (date(2025, 9, 30), 1, "10-K", 1),
        (date(2026, 1, 1), 0, None, None)
    ]
)
def test_since(since: date, result: int, form: str | None, limit: int | None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=sample_payload_since())

    transport = httpx.MockTransport(handler)

    with SECEdgarClient(user_agent="user_agent", transport=transport) as client:
        submission = client.get_submissions("320193", form=form, limit=limit, since=since)

    assert len(submission.filings) == result












