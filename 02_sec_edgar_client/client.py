import time, argparse, os
from datetime import date
from typing import Any
from types import TracebackType

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel



class SECEdgarError(Exception):
    """Base Exception — lets callers catch any client error.
    Raised when anything fails while calling the client"""

class InvalidCIKError(SECEdgarError):
    """Input validation failure — raised before any HTTP call"""

class SECAuthError(SECEdgarError):
    """HTTP 403 — missing/rejected User-Agent; fail fast"""

class SECNotFoundError(SECEdgarError):
    """HTTP 404 — CIK not found; fail fast"""

class SECPermanentError(SECEdgarError):
    """Other HTTP 4xx errors — fail fast"""

class SECTransientError(SECEdgarError):
    """Retries exhausted after 429, 5xx, or timeout/network errors"""


class Filing(BaseModel):
    accession_number: str
    filing_date: date
    form: str
    primary_document: str

class CompanySubmissions(BaseModel):
    cik: str
    name: str
    tickers: list[str]
    filings: list[Filing]

def normalize_cik(cik: str) -> str:
    cik = cik.strip()
    if not cik or not (cik.isascii() and cik.isdigit()) or len(cik) > 10:
        raise InvalidCIKError(f"Invalid CIK: {cik!r}")

    return cik.zfill(10)

class SECEdgarClient:
    def __init__(
            self,
            user_agent: str,
            timeout: float = 10.0,
            max_retries: int = 3,
            base_delay: float = 0.5,
            transport: httpx.BaseTransport | None = None
    ) -> None:
        user_agent = user_agent.strip()
        if not user_agent:
            raise ValueError("User agent is empty.")

        if max_retries < 0 or base_delay < 0 or timeout <= 0:
            raise ValueError("Max retries or base delay cannot be < 0, or timeout cannot be <= 0.")

        self._max_retries = max_retries
        self._base_delay = base_delay

        self._client = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=timeout,
            transport=transport
        )

    def __enter__(self) -> "SECEdgarClient":
        return self

    def __exit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: TracebackType | None
    ) -> None:
        self._client.close()

    def _get_json(self, url: str) -> dict[str, Any]:
        for attempt in range(self._max_retries + 1):
            try:
                resp = self._client.get(url)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < self._max_retries:
                    time.sleep(self._base_delay * (2 ** attempt))
                    continue
                raise SECTransientError(f"Network error after retries: {exc}") from exc

            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError as e:
                    raise SECPermanentError(f"Invalid JSON: {e}") from e

            if resp.status_code == 403:
                raise SECAuthError(f"HTTP 403 — missing/rejected User-Agent: {resp.status_code}")

            if resp.status_code == 404:
                raise SECNotFoundError(f"HTTP 404 — CIK not found: {resp.status_code}")

            if resp.status_code == 429 or (500 <= resp.status_code < 600):
                if attempt < self._max_retries:
                    time.sleep(self._base_delay * (2 ** attempt))
                    continue
                raise SECTransientError(f"Server error {resp.status_code} after retries.")

            raise SECPermanentError(f"Unexpected HTTP: {resp.status_code}")

        raise SECTransientError("Unreachable retry loop exit.")

    def get_submissions(
            self,
            cik: str,
            form: str | None=None,
            limit: int | None=None,
            since: date | None = None
    ) -> CompanySubmissions:
        if limit is not None and limit <=0:
            raise ValueError("limit cannot be <=0")

        padded_cik = normalize_cik(cik)

        url = f"https://data.sec.gov/submissions/CIK{padded_cik}.json"
        payload = self._get_json(url)

        recent = payload.get("filings", {}).get("recent", {})

        filing_list: list[Filing] = []

        for acc_no, f_date, f_form, doc in zip(
            recent.get("accessionNumber", []),
            recent.get("filingDate", []),
            recent.get("form", []),
            recent.get("primaryDocument", [])
        ):
            new_filing = Filing(accession_number=acc_no, filing_date=f_date, form=f_form, primary_document=doc)

            filing_list.append(new_filing)

        if form and form.strip():
            form_filtered_filings: list[Filing] = []
            target_form = form.strip().upper()
            for filing in filing_list:
                if filing.form.strip().upper() == target_form:
                    form_filtered_filings.append(filing)

            filing_list = form_filtered_filings

        if since:
            since_date_filtered_filings: list[Filing] = []
            for filing in filing_list:
                if filing.filing_date >= since:
                    since_date_filtered_filings.append(filing)

            filing_list = since_date_filtered_filings

        if limit is not None:
            filing_list = filing_list[:limit]

        return CompanySubmissions(
            cik=padded_cik,
            name=payload.get("name", ""),
            tickers=payload.get("tickers", []),
            filings=filing_list
        )


def main() -> None:
    load_dotenv()
    user_agent = os.getenv("SEC_USER_AGENT")
    if not user_agent:
        raise SystemExit("SEC_USER_AGENT environment variable is required.")

    cli = argparse.ArgumentParser(description="SECEdgar filings & company submissions.")
    cli.add_argument("--cik", type=str, required=True , help="CIK number to get SECEdgar filings & company submissions.")
    cli.add_argument("--form", type=str, default=None, help="Specific form number to filter filings.")
    cli.add_argument("--limit", type=int, default=None, help="Limit on number of filings.")
    cli.add_argument("--since", type=str, default=None, help="Specific date since to filter filings.")

    args = cli.parse_args()
    if args.since:
        args.since = date.fromisoformat(args.since)

    with SECEdgarClient(user_agent=user_agent) as client:
        submission = client.get_submissions(args.cik, args.form, args.limit, args.since)

    print(f"Company name: {submission.name}")
    print(f"Tickers: {submission.tickers}")
    print(f"CIK: {submission.cik}")
    for index, filing in enumerate(submission.filings, start=1):
        print(f"\nfiling: {index}")
        print(f"Accession Number: {filing.accession_number}")
        print(f"Filing Date: {filing.filing_date}")
        print(f"Form: {filing.form}")
        print(f"Primary Document: {filing.primary_document}\n")


if __name__ == "__main__":
    main()


