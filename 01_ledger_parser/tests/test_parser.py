import pytest
import json

from parser import Transaction, RejectedRow, LedgerValidationError, parse_txn, partition_ledger, compute_category_totals, find_anomalies, build_report, process_ledger_file, user_category_filter
from datetime import date
from decimal import Decimal

def test_parse_txn_valid():
    raw = {"tx_id": "   TX001   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "49.99", "description": "AWS EC2 monthly bill"}
    result = parse_txn(raw)
    assert result == Transaction(tx_id="TX001", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("49.99"), description="AWS EC2 monthly bill")

def test_parse_txn_bad_date():
    raw = {"tx_id": "   TX001   ", "date": "2026-02-30", "category": "  Cloud Infra ", "amount": "1250.50",
           "description": "AWS EC2 monthly bill"}
    with pytest.raises(LedgerValidationError):
        parse_txn(raw)

def test_parse_txn_bad_amount_int():
    raw = {"tx_id": "   TX001   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "-1250.50",
           "description": "AWS EC2 monthly bill"}
    with pytest.raises(LedgerValidationError):
        parse_txn(raw)

def test_parse_txn_bad_amount_str():
    raw = {"tx_id": "   TX001   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "abc",
           "description": "AWS EC2 monthly bill"}
    with pytest.raises(LedgerValidationError):
        parse_txn(raw)

def test_mixed_batch_and_duplicate():
    rows = [
        {"tx_id": "   TX001   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "49.99",
         "description": "AWS EC2 monthly bill"},
        {"tx_id": "   TX002   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "abc",
         "description": "AWS EC2 monthly bill"},
        {"tx_id": "   TX001   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "59.99",
         "description": "AWS EC2 monthly bill"}
    ]

    valid, rejected = partition_ledger(rows)

    assert len(valid) == 1
    assert len(rejected) == 2
    assert rejected[0].row_number == 3
    assert rejected[1].row_number == 4
    assert "duplicate" in rejected[1].reason.lower()

def test_invalid_then_valid_same():
    rows = [
        {"tx_id": "   TX002   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "abc",
            "description": "AWS EC2 monthly bill"},
        {"tx_id": "   TX002   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "59.99",
            "description": "AWS EC2 monthly bill"}
        ]

    valid, rejected = partition_ledger(rows)

    assert len(valid) == 1
    assert len(rejected) == 1
    assert rejected[0].row_number == 2
    assert valid[0].tx_id ==  "TX002"
    assert valid[0].amount == Decimal("59.99")

def test_compute_category_totals():
    txns = [
        Transaction(tx_id="TX001", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("1250.50"),
                    description="AWS EC2 monthly bill"),
        Transaction(tx_id="TX002", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("2750.25"),
                    description = "AWS EC2 monthly bill"),
        Transaction(tx_id="TX003", txn_date=date(2026, 1, 15), category="software", amount=Decimal("49.99"),
                    description="AWS EC2 monthly bill")
    ]

    assert compute_category_totals(txns) == {"cloud infra": Decimal("4000.75"), "software": Decimal("49.99")}

def test_find_anomalies_strict_boundary():
    txns = [
        Transaction(tx_id="TX001", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("9999.99"),
         description="AWS EC2 monthly bill"),
        Transaction(tx_id="TX002", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("10000.00"),
         description="AWS EC2 monthly bill"),
        Transaction(tx_id="TX003", txn_date=date(2026, 1, 15), category="software", amount=Decimal("14500.50"),
         description="AWS EC2 monthly bill")
    ]

    anomalies = find_anomalies(txns, threshold=Decimal("10000.00"))

    assert len(anomalies) == 1
    assert anomalies[0].tx_id == "TX003"

def test_user_category_filter():
    txns = [
        Transaction(tx_id="TX001", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("9999.99"),
         description="AWS EC2 monthly bill"),
        Transaction(tx_id="TX002", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("10000.00"),
         description="AWS EC2 monthly bill"),
        Transaction(tx_id="TX003", txn_date=date(2026, 1, 15), category="software", amount=Decimal("14500.50"),
         description="AWS EC2 monthly bill")
    ]

    filtered1 = user_category_filter(txns, user_category="cloud infra")
    filtered2 = user_category_filter(txns, user_category="  Cloud Infra ")
    filtered3 = user_category_filter(txns, user_category=None)

    assert len(filtered1) == 2
    assert filtered1[0].tx_id == "TX001"
    assert filtered1[1].tx_id == "TX002"

    assert len(filtered2) == 2
    assert filtered2[0].tx_id == "TX001"
    assert filtered2[1].tx_id == "TX002"

    assert len(filtered3) == 3
    assert filtered3[0].tx_id == "TX001"
    assert filtered3[1].tx_id == "TX002"
    assert filtered3[2].tx_id == "TX003"


def test_build_report_is_JSON_serializable():
    valid_txns = [
        Transaction(tx_id="TX001", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("9999.99"),
                    description="AWS EC2 monthly bill"),
        Transaction(tx_id="TX002", txn_date=date(2026, 1, 15), category="cloud infra", amount=Decimal("14500.50"),
                    description="AWS EC2 monthly bill"),
    ]

    rejected_row = [
        RejectedRow(row_number=4, raw_row={"tx_id": "   TX001   ", "date": "2026-01-15", "category": "  Cloud Infra ", "amount": "49.99", "description": "AWS EC2 monthly bill"}, reason="Duplicate tx_id")
    ]

    report = build_report(valid_txns, rejected_row, user_category="cloud infra", threshold=Decimal("10000.00"))
    assert report["summary"]["total_rows"] == 3
    assert report["summary"]["valid_count"] == 2
    assert report["summary"]["rejected_count"] == 1
    assert report["summary"]["total_spend"] == "24500.49"

    serialized = json.dumps(report)

    assert isinstance(serialized, str)

def test_process_ledger_file_end_to_end(tmp_path):
    # 1: Build filee paths inside pytest's tmp folder
    csv_file = tmp_path / "sample.csv"
    out_file = tmp_path / "report.json"

    # 2: Write a fake CSV to disk
    csv_content = "\n".join([
        "tx_id,date,category,amount,description",
        "TX001,2026-01-15,  Cloud Infra ,1250.50,AWS EC2 monthly bill",
        "TX002,2026-01-16,software,49.99,PyCharm license",
        "TX003,2026-02-30,Travel,320.00,Invalid calendar date",
        "TX004,2026-01-15,  Cloud Infra ,12500.50,AWS EC2 monthly bill"
    ])

    csv_file.write_text(csv_content, encoding="utf-8")

    # 3: Runt the real file-to-file function
    process_ledger_file(csv_file, out_file)

    # 4: Verify the JSON file was actually created on disk and read it back
    assert out_file.exists()
    saved = json.loads(out_file.read_text(encoding="utf-8"))

    assert saved["summary"]["valid_count"] == 3
    assert saved["summary"]["rejected_count"] == 1
    assert len(saved["anomalies"]) == 1