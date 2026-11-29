from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from collections.abc import Iterable
from typing import Any
import argparse
import json
import csv
from pathlib import Path


# The alarm bell
class LedgerValidationError(ValueError):
    """Raised when a ledger transaction fails validation."""

# The clean container
@dataclass(frozen=True)
class Transaction:
    tx_id: str
    txn_date: date
    category: str
    amount: Decimal
    description: str

@dataclass(frozen=True)
class RejectedRow:
    row_number: int
    raw_row: dict[str, str | None]
    reason: str

# The inspector
def parse_txn(raw: dict[str, str | None]) -> Transaction:
    tx_id = (raw.get("tx_id") or "").strip()
    if not tx_id:
        raise LedgerValidationError("Missing tx_id.")

    raw_date = (raw.get("date") or "").strip()
    if not raw_date:
        raise LedgerValidationError("Missing date.")
    try:
        txn_date = date.fromisoformat(raw_date)
    except ValueError:
        raise LedgerValidationError(f"Invalid date: {raw_date}")

    category = (raw.get("category") or "").strip().lower()
    if not category:
        raise LedgerValidationError("Missing Category.")

    raw_amount = (raw.get("amount") or "").strip()
    if not raw_amount:
        raise LedgerValidationError("Missing amount.")
    try:
        amount = Decimal(raw_amount)
    except InvalidOperation:
        raise LedgerValidationError(f"Invalid amount: {raw_amount}")

    if not amount.is_finite() or amount <=0:
        raise LedgerValidationError("Amount is infinite or not greater than 0.")

    desc = (raw.get("description") or "").strip()

    return Transaction(
        tx_id = tx_id,
        txn_date = txn_date,
        category = category,
        amount = amount,
        description = desc
    )

def partition_ledger(raw_rows: Iterable[dict[str, str | None]]) -> tuple[list[Transaction], list[RejectedRow]]:
    valid_txns: list[Transaction] = []
    rejected_rows: list[RejectedRow] = []
    seen_tx_ids: set[str] = set()

    for row_number, raw_row in enumerate(raw_rows, start=2):
        try:
            txn = parse_txn(raw_row)
            if txn.tx_id in seen_tx_ids:
                raise LedgerValidationError("Duplicate tx_id.")

            seen_tx_ids.add(txn.tx_id)
            valid_txns.append(txn)
        except LedgerValidationError as exc:
            rejected_rows.append(RejectedRow(row_number=row_number, raw_row=raw_row, reason=str(exc)))

    return valid_txns, rejected_rows

def compute_category_totals(valid_txns: Iterable[Transaction]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = {}

    for txn in valid_txns:
        totals[txn.category] = totals.get(txn.category, Decimal("0")) + txn.amount

    return dict(sorted(totals.items()))

def find_anomalies(valid_txns: Iterable[Transaction], threshold: Decimal = Decimal("10000")) -> list[Transaction]:
    return [txn for txn in valid_txns if txn.amount > threshold]

def user_category_filter(valid_txns: Iterable[Transaction], user_category: str | None=None) -> list[Transaction]:
    if user_category is None:
        return list(valid_txns)

    target = user_category.strip().lower()
    return [txn for txn in valid_txns if txn.category == target]

def build_report(valid_txns: list[Transaction], rejected_rows: list[RejectedRow], user_category: str | None=None, threshold: Decimal = Decimal("10000.00")) -> dict[str, Any]:
    filtered_txns = user_category_filter(valid_txns, user_category)

    totals = compute_category_totals(filtered_txns)

    anomalies = find_anomalies(filtered_txns, threshold=threshold)

    total_spend = sum(totals.values(), Decimal("0"))

    report = {
        "summary": {
            "total_rows": (len(valid_txns) + len(rejected_rows)),
            "valid_count": len(valid_txns),
            "filtered_count": len(filtered_txns),
            "rejected_count": len(rejected_rows),
            "total_spend": str(total_spend)
        },
        "category_totals": {
            cat: str(amount) for cat, amount in totals.items()
        },
        "anomalies": [
            {
                "tx_id": txn.tx_id,
                "date": txn.txn_date.isoformat(),
                "category": txn.category,
                "amount": str(txn.amount),
                "description": txn.description
            }
            for txn in anomalies
        ],
        "rejected_rows": [
            {
                "row_number": row.row_number,
                "raw_row": row.raw_row,
                "reason": row.reason
            }
            for row in rejected_rows
        ]
    }

    return report

def process_ledger_file(input_path: Path, output_path: Path, user_category: str | None=None, threshold: Decimal=Decimal("10000.00")) -> dict[str, Any]:
    with input_path.open("r", encoding="utf-8", newline="") as in_file:
        reader = csv.DictReader(in_file)
        valid_txns, rejected_rows = partition_ledger(reader)

    report = build_report(valid_txns, rejected_rows, threshold=threshold, user_category=user_category)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as out_file:
        json.dump(report, out_file, indent=2)

    return report

if __name__ == "__main__":
    cli = argparse.ArgumentParser(description="Validate ledger transactions CSV and write JSON report.")
    cli.add_argument("input_csv", type=Path, help="Path to input CSV file.")
    cli.add_argument("output_json", type=Path, help="Path to output JSON report.")
    cli.add_argument("--threshold", type=Decimal, default=Decimal("10000.00"), help="Anomaly threshold amount.")
    cli.add_argument("--category", type=str, default=None, help="User category filter.")


    args = cli.parse_args()
    report = process_ledger_file(args.input_csv, args.output_json, user_category=args.category, threshold=args.threshold)

    summary = report["summary"]
    print(
        f"Done: {summary["valid_count"]} valid, "
        f"{summary["rejected_count"]} rejected -> {args.output_json}"
    )



