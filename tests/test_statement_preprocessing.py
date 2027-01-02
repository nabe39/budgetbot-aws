"""Test suite for Vietnamese bank statement preprocessing and normalization."""
import io
import os
import tempfile
from pathlib import Path
import openpyxl

os.environ.setdefault("AI_BACKEND", "local")
os.environ.setdefault("STORAGE_BACKEND", "local")
os.environ.setdefault("USERSTORE_BACKEND", "sqlite")
_tmp = tempfile.mkdtemp(prefix="budgetbot-statement-test-")
os.environ["STORAGE_LOCAL_DIR"] = str(Path(_tmp) / "uploads")
os.environ["USERSTORE_SQLITE_PATH"] = str(Path(_tmp) / "transactions.db")

from fastapi.testclient import TestClient
from src.app import app

client = TestClient(app)


def test_api_upload_vietnamese_csv_end_to_end():
    """Test POST /upload with Vietnamese bank CSV, verifying end-to-end NLP categorization and storage."""
    vcb_csv = """NGAN HANG TMCP NGOAI THUONG VIET NAM
CHU TAI KHOAN: NGUYEN VAN TEST
SO TAI KHOAN: 1234567890

Ngay giao dich,Noi dung chi tiet,Ghi no,Ghi co
01/05/2026,Highlands Coffee Ben Thanh,65.000,
02/05/2026,Salary deposit payroll,,28.000.000
03/05/2026,Netflix subscription,260.000,
04/05/2026,Xanh SM taxi,120.000,

Tong cong,,445.000,28.000.000
""".encode("utf-8")

    r = client.post(
        "/upload",
        files={"file": ("vcb_statement.csv", vcb_csv, "text/csv")},
        headers={"X-User-Id": "vn-user-1"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows_parsed"] == 4
    assert body["rows_inserted"] == 4

    # Verify transactions in userstore
    r_txns = client.get("/transactions", headers={"X-User-Id": "vn-user-1"})
    assert r_txns.status_code == 200
    txns = r_txns.json()["transactions"]
    assert len(txns) == 4

    cats = {t["description"]: (t["category"], t["amount"]) for t in txns}
    assert cats["Highlands Coffee Ben Thanh"][0] == "Food"
    assert cats["Highlands Coffee Ben Thanh"][1] == -65000.0

    assert cats["Salary deposit payroll"][0] == "Income"
    assert cats["Salary deposit payroll"][1] == 28000000.0

    assert cats["Netflix subscription"][0] == "Subscriptions"
    assert cats["Netflix subscription"][1] == -260000.0

    assert cats["Xanh SM taxi"][0] == "Transport"
    assert cats["Xanh SM taxi"][1] == -120000.0


def test_api_upload_excel_end_to_end():
    """Test POST /upload with Excel (.xlsx) bank statement file."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Statement"

    ws.append(["NGAN HANG MB BANK"])
    ws.append(["Kỳ sao kê: Tháng 05/2026"])
    ws.append([])

    ws.append(["Ngày", "Diễn giải", "Số tiền"])
    ws.append(["05/05/2026", "Shopee mall order", "-350.000 đ"])
    ws.append(["08/05/2026", "Tien dien EVN", "-750.000"])

    buf = io.BytesIO()
    wb.save(buf)
    excel_bytes = buf.getvalue()

    r = client.post(
        "/upload",
        files={"file": ("mbbank.xlsx", excel_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        headers={"X-User-Id": "vn-excel-user"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows_parsed"] == 2
    assert body["rows_inserted"] == 2

    r_txns = client.get("/transactions", headers={"X-User-Id": "vn-excel-user"})
    txns = r_txns.json()["transactions"]
    assert len(txns) == 2
    cats = {t["description"]: (t["category"], t["amount"]) for t in txns}
    assert cats["Shopee mall order"][0] == "Shopping"
    assert cats["Shopee mall order"][1] == -350000.0
    assert cats["Tien dien EVN"][0] == "Utilities"
    assert cats["Tien dien EVN"][1] == -750000.0


def test_upload_with_low_confidence_and_hitl_batch_review():
    """
    Verify end-to-end Human-In-The-Loop review flow (KAN-27):
    1. Upload statement containing a low-confidence opaque transaction code.
    2. Low-confidence transaction is segregated into needs_review and NOT auto-inserted into DB.
    3. User reviews and updates category via POST /transactions/batch.
    4. Transaction is persisted to DB with verified category and user_confirmed engine.
    """
    csv_data = (
        "Ngày GD,Nội dung,Số tiền\n"
        "10/06/2026,Highlands Coffee,-55.000\n"
        "11/06/2026,FT261390492819 Unknown Opaque Wire Transfer,-250.000\n"
    ).encode("utf-8")

    user_headers = {"X-User-Id": "hitl-test-user"}

    # 1. Upload statement
    resp = client.post(
        "/upload",
        files={"file": ("statement.csv", csv_data, "text/csv")},
        headers=user_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["rows_parsed"] == 2
    assert body["rows_inserted"] == 1
    assert len(body["needs_review"]) == 1

    suspect_txn = body["needs_review"][0]
    assert suspect_txn["description"] == "FT261390492819 Unknown Opaque Wire Transfer"
    assert suspect_txn["confidence"] == "low"

    # 2. Verify only 1 high-confidence transaction is currently in DB
    txns_resp = client.get("/transactions", headers=user_headers)
    assert txns_resp.status_code == 200
    db_txns = txns_resp.json()["transactions"]
    assert len(db_txns) == 1
    assert db_txns[0]["description"] == "Highlands Coffee"

    # 3. Simulate Human-In-The-Loop review: user selects 'Shopping' category
    batch_payload = {
        "transactions": [
            {
                "date": suspect_txn["date"],
                "description": suspect_txn["description"],
                "amount": -abs(suspect_txn["amount"]),
                "category": "Shopping",
                "confidence": "high",
                "engine": "user_confirmed",
            }
        ]
    }
    batch_resp = client.post("/transactions/batch", json=batch_payload, headers=user_headers)
    assert batch_resp.status_code == 200
    assert batch_resp.json()["count"] == 1

    # 4. Verify DB now contains both transactions
    final_txns_resp = client.get("/transactions", headers=user_headers)
    final_txns = final_txns_resp.json()["transactions"]
    assert len(final_txns) == 2

    reviewed = next(t for t in final_txns if t["description"] == suspect_txn["description"])
    assert reviewed["category"] == "Shopping"
    assert reviewed["confidence"] == "high"
    assert reviewed["amount"] == -250000.0


def test_upload_staging_review_with_auto_commit_false():
    """
    Verify full staging review flow (auto_commit=false):
    1. Upload statement with auto_commit=false.
    2. Zero rows are auto-inserted into DB, all transactions returned in all_transactions.
    3. User reviews and confirms entire statement via POST /transactions/batch.
    4. All transactions now exist in DB.
    """
    csv_data = (
        "Ngày GD,Nội dung,Số tiền\n"
        "01/05/2026,Highlands Coffee,-65.000\n"
        "02/05/2026,Salary deposit payroll,28.000.000\n"
        "03/05/2026,Unknown Opaque Core Banking Wire,-150.000\n"
    ).encode("utf-8")

    user_headers = {"X-User-Id": "staging-review-user"}

    # 1. Upload statement with auto_commit=false
    resp = client.post(
        "/upload?auto_commit=false",
        files={"file": ("staging_statement.csv", csv_data, "text/csv")},
        headers=user_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["rows_parsed"] == 3
    assert body["rows_inserted"] == 0
    assert len(body["all_transactions"]) == 3

    # 2. Verify database is currently empty
    txns_resp = client.get("/transactions", headers=user_headers)
    assert txns_resp.status_code == 200
    assert len(txns_resp.json()["transactions"]) == 0

    # 3. Simulate user review: update category of the unknown transaction and confirm all
    staged_txns = body["all_transactions"]
    for t in staged_txns:
        if "Unknown" in t["description"]:
            t["category"] = "Shopping"
            t["confidence"] = "high"
            t["engine"] = "user_confirmed"

    batch_resp = client.post(
        "/transactions/batch",
        json={"transactions": staged_txns},
        headers=user_headers,
    )
    assert batch_resp.status_code == 200
    assert batch_resp.json()["count"] == 3

    # 4. Verify all transactions now persisted in DB
    final_txns_resp = client.get("/transactions", headers=user_headers)
    assert final_txns_resp.status_code == 200
    assert len(final_txns_resp.json()["transactions"]) == 3
