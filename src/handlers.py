"""Endpoint business logic for BudgetBot."""
import logging
from typing import Optional
from src.config import config
from src.adapters.statement_parser import parse_statement

logger = logging.getLogger(__name__)
_local_jobs = {}
_MAX_LOCAL_JOBS = 200


def _store_local_job(job_id: str, payload: dict) -> None:
    _local_jobs[job_id] = payload
    while len(_local_jobs) > _MAX_LOCAL_JOBS:
        oldest_key = next(iter(_local_jobs))
        _local_jobs.pop(oldest_key, None)


def categorize_for_user(
    user_id: str | None,
    description: str,
    amount: float,
    date: str,
    ai_client,
    userstore=None,
) -> dict:
    """Categorize a transaction, prioritizing the user's personal correction memory."""
    if user_id and userstore is not None and hasattr(userstore, "lookup_category_override"):
        try:
            override = userstore.lookup_category_override(user_id, description)
            if override and override.get("category"):
                return {
                    "category": override["category"],
                    "confidence": "high",
                    "confidence_level": "high",
                    "confidence_score": 0.99,
                    "engine": "user_memory",
                }
        except Exception as exc:
            logger.warning("lookup_category_override failed for user '%s': %s", user_id, exc)
    return ai_client.categorize(description, amount, date)


def record_category_feedback(
    userstore,
    user_id: str,
    description: str,
    corrected_category: str,
    original_category: str | None = None,
) -> dict | None:
    """Persist a user's manual category correction into personal override memory."""
    if userstore is None or not hasattr(userstore, "save_category_override"):
        return None
    try:
        return userstore.save_category_override(
            user_id=user_id,
            description=description,
            corrected_category=corrected_category,
            original_category=original_category,
        )
    except Exception as exc:
        logger.warning("save_category_override failed for user '%s': %s", user_id, exc)
        return None


def handle_upload(
    user_id: str,
    filename: str,
    data: bytes,
    ai_client,
    storage,
    userstore,
    auto_commit: bool = True,
    rag_service=None,
    receipt_extractor=None,
) -> dict:
    import re
    import uuid
    from datetime import datetime, timezone
    from pathlib import Path
    from src.adapters.receipt_extractor import (
        ReceiptExtractionError,
        get_default_receipt_extractor,
        is_media_file,
    )

    max_bytes = max(1, config.upload_max_file_mb) * 1024 * 1024
    if len(data) > max_bytes:
        return {
            "filename": filename,
            "status": "FAILED",
            "error": f"Tệp vượt quá dung lượng tối đa {config.upload_max_file_mb}MB.",
            "error_message": f"Tệp vượt quá dung lượng tối đa {config.upload_max_file_mb}MB.",
        }

    # Create a unique job ID
    job_id = f"JOB#{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()

    safe_user_id = re.sub(r"[^a-zA-Z0-9._-]", "_", str(user_id or "anonymous")).strip("._") or "anonymous"
    raw_base_name = Path(str(filename or "upload.bin").replace("\\", "/")).name
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", raw_base_name).lstrip(".") or "upload.bin"
    safe_job = re.sub(r"[^a-zA-Z0-9_-]", "_", job_id)
    key = f"{safe_user_id}/{safe_job}_{safe_name}"

    location = storage.put(key, data)

    # Process the uploaded statement synchronously for Web/Local backend
    inserted = 0
    samples = []
    needs_review = []
    all_transactions = []
    inserted_txns = []
    parsed_count = 0
    doc_type = None
    source_mode = None
    upload_warning = None
    upload_truncated = False
    pages_processed = None
    pages_total = None

    if is_media_file(filename):
        extractor = receipt_extractor or get_default_receipt_extractor()
        try:
            extracted = extractor.extract_from_file(filename, data)
        except ReceiptExtractionError as exc:
            err_msg = str(exc)
            _store_local_job(job_id, {
                "job_id": job_id,
                "user_id": user_id,
                "status": "FAILED",
                "filename": filename,
                "created_at": now,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "error": err_msg,
                "error_message": err_msg,
            })
            return {
                "job_id": job_id,
                "filename": filename,
                "stored_at": location,
                "status": "FAILED",
                "error": err_msg,
                "error_message": err_msg,
            }

        doc_type = extracted.get("doc_type")
        source_mode = extracted.get("source_mode")
        upload_warning = extracted.get("warning")
        upload_truncated = bool(extracted.get("truncated", False))
        pages_processed = extracted.get("pages_processed")
        pages_total = extracted.get("pages_total")
        rows = extracted.get("transactions") or []
        if not rows:
            err_msg = "Không tìm thấy giao dịch nào trong tệp ảnh/PDF này. Vui lòng thử ảnh rõ nét hơn."
            _store_local_job(job_id, {
                "job_id": job_id,
                "user_id": user_id,
                "status": "FAILED",
                "filename": filename,
                "created_at": now,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "error": err_msg,
                "error_message": err_msg,
            })
            return {
                "job_id": job_id,
                "filename": filename,
                "stored_at": location,
                "status": "FAILED",
                "error": err_msg,
                "error_message": err_msg,
            }

        parsed_count = len(rows)
        for row in rows:
            cat_result = categorize_for_user(
                user_id=user_id,
                description=row["description"],
                amount=row["amount"],
                date=row["date"],
                ai_client=ai_client,
                userstore=userstore,
            )
            nlp_cat = cat_result["category"]
            conf = cat_result.get("confidence_level", cat_result.get("confidence", "high"))
            engine = cat_result.get("engine", "nlp_ml")

            vision_cat = row.get("suggested_category")
            if (conf == "low" or nlp_cat == "Other") and vision_cat and vision_cat != "Other":
                nlp_cat = vision_cat
                conf = "medium"
                engine = f"{source_mode or 'vision'}_fallback"

            # Flag for human review if date or total was unclear on the receipt
            if not row.get("has_explicit_date", True) or not row.get("has_clear_total", True):
                conf = "low"

            txn = {
                "date": row["date"],
                "description": row["description"],
                "amount": row["amount"],
                "category": nlp_cat,
                "confidence": conf,
                "engine": engine,
                "source_file": filename,
            }
            if "confidence_score" in cat_result:
                txn["confidence_score"] = cat_result["confidence_score"]

            cat_lower = txn["category"].lower()
            if cat_lower == "income":
                txn["amount"] = abs(txn["amount"])
            elif cat_lower in {"food", "transport", "shopping", "utilities", "entertainment", "health", "subscriptions"}:
                if row["amount"] > 0:
                    txn["amount"] = abs(txn["amount"])
                    txn["confidence"] = "low"
                    txn["is_refund"] = True
                else:
                    txn["amount"] = -abs(txn["amount"])
            else:
                txn["amount"] = -abs(txn["amount"]) if row["amount"] < 0 else abs(txn["amount"])

            all_transactions.append(txn)

            if auto_commit:
                if txn.get("confidence") == "high":
                    inserted_txns.append(txn)
                    if len(samples) < 5:
                        samples.append(txn)
                else:
                    needs_review.append(txn)
            else:
                if txn.get("confidence") != "high":
                    needs_review.append(txn)
                if len(samples) < 5:
                    samples.append(txn)
    else:
        allowed_tabular_exts = {".csv", ".xlsx", ".xls", ".tsv"}
        file_ext = Path(str(filename or "")).suffix.lower()
        if file_ext not in allowed_tabular_exts:
            err_msg = (
                f"Định dạng tệp '{file_ext or 'không rõ'}' chưa được hỗ trợ. "
                "Vui lòng tải lên CSV, XLSX, XLS, PDF hoặc ảnh JPG/PNG/WEBP."
            )
            _store_local_job(job_id, {
                "job_id": job_id,
                "user_id": user_id,
                "status": "FAILED",
                "filename": filename,
                "created_at": now,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "error": err_msg,
                "error_message": err_msg,
            })
            return {
                "job_id": job_id,
                "filename": filename,
                "stored_at": location,
                "status": "FAILED",
                "error": err_msg,
                "error_message": err_msg,
            }
        try:
            rows = parse_statement(data, filename)
        except Exception as exc:
            err_msg = str(exc) or "Không thể đọc tệp sao kê. Vui lòng kiểm tra định dạng tệp."
            _store_local_job(job_id, {
                "job_id": job_id,
                "user_id": user_id,
                "status": "FAILED",
                "filename": filename,
                "created_at": now,
                "completed_at": datetime.now(timezone.utc).isoformat(),
                "error": err_msg,
                "error_message": err_msg,
            })
            return {
                "job_id": job_id,
                "filename": filename,
                "stored_at": location,
                "status": "FAILED",
                "error": err_msg,
                "error_message": err_msg,
            }
        parsed_count = len(rows)
        for row in rows:
            cat_result = categorize_for_user(
                user_id=user_id,
                description=row["description"],
                amount=row["amount"],
                date=row["date"],
                ai_client=ai_client,
                userstore=userstore,
            )
            conf = cat_result.get("confidence_level", cat_result.get("confidence", "high"))
            txn = {
                "date": row["date"],
                "description": row["description"],
                "amount": row["amount"],
                "category": cat_result["category"],
                "confidence": conf,
                "engine": cat_result.get("engine", "unknown"),
            }
            if "confidence_score" in cat_result:
                txn["confidence_score"] = cat_result["confidence_score"]
            cat_lower = txn["category"].lower()
            if cat_lower == "income":
                txn["amount"] = abs(txn["amount"])
            elif cat_lower in {"food", "transport", "shopping", "utilities", "entertainment", "health", "subscriptions"}:
                if row["amount"] > 0:
                    txn["amount"] = abs(txn["amount"])
                    txn["confidence"] = "low"
                    txn["is_refund"] = True
                else:
                    txn["amount"] = -abs(txn["amount"])
            else:
                if row["amount"] < 0:
                    txn["amount"] = -abs(txn["amount"])
                else:
                    txn["amount"] = abs(txn["amount"])

            all_transactions.append(txn)

            if auto_commit:
                if txn.get("confidence") == "high":
                    inserted_txns.append(txn)
                    if len(samples) < 5:
                        samples.append(txn)
                else:
                    needs_review.append(txn)
            else:
                if txn.get("confidence") != "high":
                    needs_review.append(txn)
                if len(samples) < 5:
                    samples.append(txn)

    saved_batch: list[dict] = []
    if auto_commit and inserted_txns:
        if hasattr(userstore, "add_transactions_batch"):
            saved_batch = userstore.add_transactions_batch(user_id, inserted_txns)
        else:
            for item in inserted_txns:
                saved = userstore.add_transaction(user_id, item)
                saved_batch.append(saved or item)
        inserted = len(saved_batch)
        if rag_service is not None and saved_batch:
            rag_service.sync_after_batch(user_id, saved_batch)

    # Store completed job status locally (bounded + scoped to user_id)
    job_payload = {
        "job_id": job_id,
        "user_id": user_id,
        "status": "COMPLETED",
        "filename": filename,
        "created_at": now,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "rows_parsed": parsed_count,
        "rows_inserted": inserted,
        "needs_review": needs_review,
        "all_transactions": all_transactions,
        "sample_categorized": samples,
    }
    response_payload = {
        "job_id": job_id,
        "filename": filename,
        "stored_at": location,
        "status": "COMPLETED",
        "message": "File processed successfully.",
        "doc_type": doc_type,
        "source_mode": source_mode,
        "rows_parsed": parsed_count,
        "rows_inserted": inserted,
        "needs_review": needs_review,
        "all_transactions": all_transactions,
        "sample_categorized": samples,
    }
    if upload_warning:
        job_payload["warning"] = upload_warning
        response_payload["warning"] = upload_warning
    if upload_truncated:
        job_payload["truncated"] = True
        response_payload["truncated"] = True
    if pages_processed is not None:
        job_payload["pages_processed"] = pages_processed
        response_payload["pages_processed"] = pages_processed
    if pages_total is not None:
        job_payload["pages_total"] = pages_total
        response_payload["pages_total"] = pages_total

    _store_local_job(job_id, job_payload)
    return response_payload


def handle_upload_status(user_id: str, job_id: str, userstore) -> dict:
    """Check the status of a local upload job (enforces per-user ownership)."""
    job = _local_jobs.get(job_id)
    if not job or job.get("user_id") != user_id:
        return {"status": "NOT_FOUND", "job_id": job_id}
    return job


STANDARD_CATEGORIES = [
    "Food",
    "Transport",
    "Shopping",
    "Utilities",
    "Entertainment",
    "Health",
    "Subscriptions",
    "Income",
    "Transfer",
    "Other",
]

CATEGORY_CANONICAL = {c.lower(): c for c in STANDARD_CATEGORIES}


def handle_summary(user_id: str, month: Optional[str], userstore) -> dict:
    raw_summary = userstore.summary(user_id, month=month)

    # Initialize aggregations for all 10 standard categories
    agg = {cat: {"total": 0.0, "count": 0} for cat in STANDARD_CATEGORIES}
    expense_agg = {cat: 0.0 for cat in STANDARD_CATEGORIES}

    for cat_raw, v in raw_summary.items():
        canonical = CATEGORY_CANONICAL.get(str(cat_raw).strip().lower(), "Other")
        agg[canonical]["total"] += float(v.get("total", 0.0))
        agg[canonical]["count"] += int(v.get("count", 0))

    period_txns = []
    if hasattr(userstore, "list_transactions"):
        try:
            period_txns = userstore.list_transactions(user_id=user_id, month=month) or []
        except Exception as exc:
            logger.warning("handle_summary could not list period transactions for user '%s': %s", user_id, exc)
            period_txns = []

    total_income = 0.0
    total_expense = 0.0
    income_only_total = 0.0
    transfer_in = 0.0
    transfer_out = 0.0

    pure_expense_cats = {
        "Food",
        "Transport",
        "Shopping",
        "Utilities",
        "Entertainment",
        "Health",
        "Subscriptions",
    }

    if period_txns:
        # Aggregate per transaction:
        # - Two-way categories (Transfer/Other): '+' goes to total_income, '-' goes to total_expense without cancelling out.
        # - Pure expense categories: positive amounts are refunds and offset that category's net expense rather than inflating total_income.
        signed_pure_expense = {cat: 0.0 for cat in pure_expense_cats}
        for t in period_txns:
            canonical = CATEGORY_CANONICAL.get(str(t.get("category", "")).strip().lower(), "Other")
            amt = float(t.get("amount") or 0.0)
            if canonical == "Income":
                abs_amt = abs(amt)
                total_income += abs_amt
                income_only_total += abs_amt
            elif canonical in pure_expense_cats:
                # Negative amt adds to spend; positive amt (refund) reduces spend
                signed_pure_expense[canonical] += -amt
            elif amt > 0:
                abs_amt = abs(amt)
                total_income += abs_amt
                if canonical == "Transfer":
                    transfer_in += abs_amt
            elif amt < 0:
                abs_amt = abs(amt)
                total_expense += abs_amt
                expense_agg[canonical] += abs_amt
                if canonical == "Transfer":
                    transfer_out += abs_amt

        for cat, net_spend in signed_pure_expense.items():
            if net_spend > 0:
                expense_agg[cat] = net_spend
                total_expense += net_spend
            elif net_spend < 0:
                # Refund exceeded total spend in this category for the period; clamp expense at 0
                expense_agg[cat] = 0.0
    else:
        for cat, data in agg.items():
            if cat == "Income":
                abs_amt = abs(data["total"])
                total_income += abs_amt
                income_only_total += abs_amt
            elif cat in pure_expense_cats:
                if data["total"] < 0:
                    abs_amt = abs(data["total"])
                    total_expense += abs_amt
                    expense_agg[cat] = abs_amt
            elif data["total"] > 0:
                total_income += data["total"]
                if cat == "Transfer":
                    transfer_in += data["total"]
            elif data["total"] < 0:
                abs_amt = abs(data["total"])
                total_expense += abs_amt
                expense_agg[cat] = abs_amt
                if cat == "Transfer":
                    transfer_out += abs_amt

    total_income = round(total_income, 2)
    total_expense = round(total_expense, 2)
    income_only_total = round(income_only_total, 2)
    transfer_in = round(transfer_in, 2)
    transfer_out = round(transfer_out, 2)
    operating_income = round(max(0.0, total_income - transfer_in), 2)
    operating_expense = round(max(0.0, total_expense - transfer_out), 2)

    # Net savings / balance
    net_savings = round(total_income - total_expense, 2)

    # Savings rate (%)
    if total_income > 0:
        savings_rate = round((net_savings / total_income) * 100, 2)
    else:
        savings_rate = 0.0

    # Spending allocation breakdown for all 10 standard PascalCase categories
    spending_allocation = []
    for cat in STANDARD_CATEGORIES:
        if cat == "Income":
            cat_amount = income_only_total
            cat_percentage = 0.0
        else:
            cat_amount = round(expense_agg[cat], 2)
            cat_percentage = round((cat_amount / total_expense) * 100, 2) if total_expense > 0 else 0.0

        spending_allocation.append({
            "category": cat,
            "amount": cat_amount,
            "percentage": cat_percentage,
            "count": agg[cat]["count"],
        })

    # by_category preserving signed amounts for backward compatibility with frontend
    by_category = {
        cat: {"total": round(agg[cat]["total"], 2), "count": agg[cat]["count"]}
        for cat in STANDARD_CATEGORIES
        if agg[cat]["count"] > 0
    }

    # Top 3 expense drivers
    expense_drivers = [
        {"category": item["category"], "total": item["amount"], "count": item["count"]}
        for item in spending_allocation
        if item["category"] != "Income" and item["amount"] > 0
    ]
    expense_drivers.sort(key=lambda x: -x["total"])
    top_3_drivers = expense_drivers[:3]

    # Calculate multi-month income & expense comparison trends
    monthly_trends = []
    available_months = []
    try:
        target_year = (
            str(month)[:4]
            if (month and len(str(month)) >= 4 and str(month)[:4].isdigit())
            else None
        )
        if hasattr(userstore, "monthly_trends"):
            available_months, monthly_trends = userstore.monthly_trends(user_id=user_id, year=target_year)
        else:
            all_user_txns = userstore.list_transactions(user_id=user_id)
            monthly_map = {}
            for t in all_user_txns:
                d = str(t.get("date", "")).strip()
                if len(d) >= 7 and d[4] == "-":
                    m = d[:7]
                else:
                    continue
                amt = float(t.get("amount") or 0.0)
                canonical = CATEGORY_CANONICAL.get(str(t.get("category", "")).strip().lower(), "Other")
                if m not in monthly_map:
                    monthly_map[m] = {"income": 0.0, "other_exp": 0.0, "pure_signed": {}}
                if canonical == "Income":
                    monthly_map[m]["income"] += abs(amt)
                elif canonical in pure_expense_cats:
                    monthly_map[m]["pure_signed"][canonical] = monthly_map[m]["pure_signed"].get(canonical, 0.0) + (-amt)
                elif amt > 0:
                    monthly_map[m]["income"] += abs(amt)
                elif amt < 0:
                    monthly_map[m]["other_exp"] += abs(amt)

            available_months = sorted(monthly_map.keys())
            if target_year:
                selected_months = [m for m in available_months if m.startswith(f"{target_year}-")]
            else:
                selected_months = available_months[-12:]

            for m in selected_months:
                inc = round(monthly_map[m]["income"], 2)
                pure_net = sum(max(0.0, v) for v in monthly_map[m]["pure_signed"].values())
                exp = round(monthly_map[m]["other_exp"] + pure_net, 2)
                monthly_trends.append({
                    "month": m,
                    "income": inc,
                    "expense": exp,
                    "net": round(inc - exp, 2),
                })
    except Exception as exc:
        logger.warning("handle_summary could not compute monthly trends for user '%s': %s", user_id, exc)
        available_months = []
        monthly_trends = []

    return {
        "user_id": user_id,
        "month": month,
        "total_income": total_income,
        "total_expense": total_expense,
        "transfer_in": transfer_in,
        "transfer_out": transfer_out,
        "operating_income": operating_income,
        "operating_expense": operating_expense,
        "net_savings": net_savings,
        "savings_rate": savings_rate,
        "spending_allocation": spending_allocation,
        "by_category": by_category,
        "top_3_drivers": top_3_drivers,
        "total_spend": -total_expense,
        "monthly_trends": monthly_trends,
        "available_months": available_months,
    }


def handle_list_transactions(
    user_id: str,
    month: Optional[str] = None,
    category: Optional[str] = None,
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    userstore = None,
    search: Optional[str] = None,
) -> dict:
    eff_limit = limit if limit is not None else page_size
    eff_offset = offset

    if page is not None:
        eff_limit = eff_limit or 20
        eff_offset = (page - 1) * eff_limit
    elif eff_limit is not None and eff_offset is None:
        eff_offset = 0

    clean_search = search.strip() if search and search.strip() else None

    import inspect
    list_sig = inspect.signature(userstore.list_transactions)
    supports_search = "search" in list_sig.parameters

    if clean_search and not supports_search:
        all_txns = userstore.list_transactions(user_id=user_id, month=month, category=category)
        q = clean_search.lower()
        filtered = [
            t for t in all_txns
            if q in str(t.get("description", "")).lower() or q in str(t.get("category", "")).lower()
        ]
        total = len(filtered)
        if eff_offset is not None:
            filtered = filtered[eff_offset:]
        if eff_limit is not None:
            filtered = filtered[:eff_limit]
        txns = filtered
    else:
        if hasattr(userstore, "count_transactions"):
            count_kwargs = {"user_id": user_id, "month": month, "category": category}
            if clean_search and "search" in inspect.signature(userstore.count_transactions).parameters:
                count_kwargs["search"] = clean_search
            total = userstore.count_transactions(**count_kwargs)
        else:
            all_txns = userstore.list_transactions(user_id=user_id, month=month, category=category)
            total = len(all_txns)

        list_kwargs = {
            "user_id": user_id,
            "month": month,
            "category": category,
            "limit": eff_limit,
            "offset": eff_offset,
        }
        if clean_search and supports_search:
            list_kwargs["search"] = clean_search
        txns = userstore.list_transactions(**list_kwargs)

    if eff_limit is not None and eff_limit > 0:
        total_pages = (total + eff_limit - 1) // eff_limit if total > 0 else 1
        current_page = page if page is not None else ((eff_offset // eff_limit) + 1 if eff_offset is not None else 1)
        returned_page_size = eff_limit
    else:
        total_pages = 1
        current_page = 1
        returned_page_size = total

    return {
        "user_id": user_id,
        "month": month,
        "category": category,
        "total": total,
        "page": current_page,
        "page_size": returned_page_size,
        "total_pages": total_pages,
        "transactions": txns,
    }


def handle_chat(
    user_id: str,
    message: str,
    ai_client,
    userstore,
    history: list[dict] = None,
    rag_service=None,
) -> dict:
    if rag_service is not None:
        return rag_service.chat(user_id, message, history=history)

    # Fallback: Pass userstore to the AI client so it can autonomously call tools to fetch data
    reply = ai_client.chat(user_id, message, userstore, history=history)

    return {
        "reply": reply
    }

def _norm_vi_text(text: str) -> str:
    """Lowercase and strip Vietnamese diacritics for flexible matching."""
    import unicodedata
    s = str(text or "").strip().lower().replace("đ", "d")
    nfd = unicodedata.normalize("NFD", s)
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn")


def _extract_txn_parts(
    message: str,
    default_today: bool = True,
    fallback_date: Optional[str] = None,
) -> dict:
    """Extract optional date (YYYY-MM-DD), amount (float), explicit_sign, and cleaned description."""
    import re
    import datetime
    from dateutil import parser as date_parser

    msg = message.strip()
    if not msg:
        return {"date": None, "explicit_date": None, "description": "", "amount": None, "explicit_sign": None}

    from pfm_rag.time_utils import today_local

    today = today_local()
    explicit_date: Optional[str] = None
    date_orig_start: Optional[int] = None
    date_iso = fallback_date or (today.isoformat() if default_today else None)

    # 1. Date extraction (explicit date in message overrides default_date)
    rel_days_match = re.search(
        r"\b(\d{1,3})\s*(?:ngày|ngay|hôm|hom|days?)\s*(?:trước|truoc|ago)\b",
        msg,
        re.I,
    )
    vn_word_date_match = re.search(
        r"\b(?:ngày\s+|ngay\s+)?(\d{1,2})\s*(?:tháng|thang)\s*(\d{1,2})(?:\s*(?:năm|nam)?\s*(\d{4}))?\b",
        msg,
        re.I,
    )
    m_homkia = re.search(r"\b(hôm kia|hom kia|day before yesterday)\b", msg, re.I)
    m_homqua = re.search(r"\b(hôm qua|hom qua|yesterday)\b", msg, re.I)
    m_homnay = re.search(r"\b(hôm nay|hom nay|today)\b", msg, re.I)
    m_tuantruoc = re.search(r"\b(tuần trước|tuan truoc|last week)\b", msg, re.I)
    if m_homkia:
        explicit_date = (today - datetime.timedelta(days=2)).isoformat()
        date_orig_start = m_homkia.start()
        msg = msg[:m_homkia.start()] + " " + msg[m_homkia.end():]
    elif m_homqua:
        explicit_date = (today - datetime.timedelta(days=1)).isoformat()
        date_orig_start = m_homqua.start()
        msg = msg[:m_homqua.start()] + " " + msg[m_homqua.end():]
    elif m_homnay:
        explicit_date = today.isoformat()
        date_orig_start = m_homnay.start()
        msg = msg[:m_homnay.start()] + " " + msg[m_homnay.end():]
    elif m_tuantruoc:
        explicit_date = (today - datetime.timedelta(days=7)).isoformat()
        date_orig_start = m_tuantruoc.start()
        msg = msg[:m_tuantruoc.start()] + " " + msg[m_tuantruoc.end():]
    elif rel_days_match:
        try:
            days_ago = int(rel_days_match.group(1))
            explicit_date = (today - datetime.timedelta(days=days_ago)).isoformat()
            date_orig_start = rel_days_match.start()
            msg = msg[:rel_days_match.start()] + " " + msg[rel_days_match.end():]
        except ValueError:
            pass
    elif vn_word_date_match:
        try:
            day_v = int(vn_word_date_match.group(1))
            month_v = int(vn_word_date_match.group(2))
            has_explicit_year = bool(vn_word_date_match.group(3))
            year_v = int(vn_word_date_match.group(3)) if has_explicit_year else today.year
            candidate_d = datetime.date(year_v, month_v, day_v)
            if not has_explicit_year and candidate_d > today + datetime.timedelta(days=7):
                try:
                    candidate_d = datetime.date(year_v - 1, month_v, day_v)
                except ValueError:
                    pass
            explicit_date = candidate_d.isoformat()
            date_orig_start = vn_word_date_match.start()
            msg = msg[:vn_word_date_match.start()] + " " + msg[vn_word_date_match.end():]
        except ValueError:
            pass
    else:
        date_match = re.search(
            r"\b(?:on\s+|ngày\s+|ngay\s+)?(\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}(?:[-/]\d{2,4})?)\b",
            msg,
            re.I,
        )
        if date_match:
            try:
                d_str = date_match.group(1)
                has_year_part = bool(re.match(r"^\d{4}[-/]", d_str) or re.match(r"^\d{1,2}[-/]\d{1,2}[-/]\d{2,4}$", d_str))
                parsed_d = date_parser.parse(d_str, dayfirst=True, default=datetime.datetime(today.year, today.month, today.day))
                candidate_d = parsed_d.date()
                if not has_year_part and candidate_d > today + datetime.timedelta(days=7):
                    try:
                        candidate_d = candidate_d.replace(year=candidate_d.year - 1)
                    except ValueError:
                        pass
                explicit_date = candidate_d.isoformat()
                date_orig_start = date_match.start()
                msg = msg[:date_match.start()] + " " + msg[date_match.end():]
            except Exception:
                pass

    if explicit_date:
        date_iso = explicit_date

    # 2. Amount extraction with Vietnamese slang & currency multipliers
    unit_multipliers = {
        "k": 1000, "nghìn": 1000, "nghin": 1000, "ngàn": 1000, "ngan": 1000,
        "trăm": 100000, "tram": 100000,
        "lit": 100000, "lít": 100000, "loet": 100000, "loét": 100000,
        "củ": 1000000, "cu": 1000000, "triệu": 1000000, "trieu": 1000000,
        "tr": 1000000, "chai": 1000000, "m": 1000000,
    }
    _large_space_units = {"triệu", "trieu", "trăm", "tram", "củ", "cu", "lít", "lit", "tr"}
    _unit_alt = r"triệu|trieu|trăm|tram|nghìn|nghin|ngàn|ngan|loét|loet|chai|lít|lit|củ|cu|tr|k|m"
    _trailing_guard = (
        r"ngày|ngay|tháng|thang|năm|nam|hôm|hom|ly|cốc|coc|phần|phan|suất|suat|"
        r"cái|cai|chiếc|chiec|bộ|bo|người|nguoi|k|tr|triệu|trieu|trăm|tram|củ|cu|lít|lit|chai|m"
    )

    amount = None
    amount_span = None
    explicit_sign: Optional[str] = None

    # 2a0. Compound million + thousand shorthand (e.g. "1tr500k", "1 triệu 500k", "2tr 300 nghìn")
    pattern_compound = re.search(
        r"(?i)(?<![\d/.-])(?P<sign>[+-](?=(?:\$|usd)?\d))?(?:\$|usd)?\s*"
        r"(?P<major>\d+)\s*(?:triệu|trieu|củ|cu|chai|tr|m)\s*"
        r"(?P<minor>\d{1,3})\s*(?:k|nghìn|nghin|ngàn|ngan)"
        r"(?:\s*(?:đ|vnd|đồng|dong))?(?![\w])",
        msg,
    )
    if pattern_compound:
        explicit_sign = pattern_compound.group("sign")
        try:
            major_val = int(pattern_compound.group("major"))
            minor_val = int(pattern_compound.group("minor"))
            amount = float(major_val * 1_000_000 + minor_val * 1_000)
            amount_span = pattern_compound.span()
        except ValueError:
            pass

    # 2a. Attached shorthand ("1tr5", "1tr25", "1trăm5", "1lít5", "1củ5", "1m5", "50k5"),
    #     half-unit ("1 triệu rưỡi", "2 trăm rưỡi"), or space-separated shorthand for large units ("1 triệu 5", "2 trăm 5").
    pattern_shorthand = None
    if amount is None:
        pattern_shorthand = re.search(
            rf"(?i)(?<![\d/.-])(?P<sign>[+-](?=(?:\$|usd)?\d))?(?:\$|usd)?\s*(?P<int>\d+)\s*(?P<unit>{_unit_alt})"
            rf"(?:(?P<frac_attached>\d{{1,3}})(?=\s*(?:đ|vnd|đồng|dong)(?![\w])|(?![\w]))"
            rf"|\s+(?P<half>rưỡi|ruoi)\b"
            rf"|\s+(?P<frac_space>\d{{1,3}})\b(?!\s*(?:{_trailing_guard})\b))"
            rf"(?:\s*(?:đ|vnd|đồng|dong))?(?![\w])",
            msg,
        )
        if pattern_shorthand:
            unit_str = pattern_shorthand.group("unit").lower()
            frac_space = pattern_shorthand.group("frac_space")
            if frac_space is not None and unit_str not in _large_space_units:
                pattern_shorthand = None

    if amount is not None:
        pass
    elif pattern_shorthand:
        explicit_sign = pattern_shorthand.group("sign")
        int_str = pattern_shorthand.group("int")
        unit_str = pattern_shorthand.group("unit").lower()
        mult = unit_multipliers.get(unit_str, 1)
        frac_attached = pattern_shorthand.group("frac_attached")
        frac_space = pattern_shorthand.group("frac_space")
        half = pattern_shorthand.group("half")
        try:
            if frac_attached is not None:
                val = float(f"{int_str}.{frac_attached}")
            elif half is not None:
                val = float(int_str) + 0.5
            else:
                val = float(f"{int_str}.{frac_space}")
            amount = val * mult
            amount_span = pattern_shorthand.span()
        except ValueError:
            pass
    else:
        # 2b. Standard integer/decimal + unit ("1.5tr", "50k", "2 trăm", "2 trăm nghìn", "1 triệu đồng")
        pattern_unit = re.search(
            rf"(?i)(?<![\d/.-])(?P<sign>[+-](?=(?:\$|usd)?\d))?(?:\$|usd)?\s*(?P<num>\d+(?:[.,]\d+)?)\s*(?P<unit>{_unit_alt})"
            rf"(?P<tram_k>\s*(?:nghìn|nghin|ngàn|ngan))?(?:\s*(?:đ|vnd|đồng|dong))?\b",
            msg,
        )
        if pattern_unit:
            unit_str = pattern_unit.group("unit").lower()
            if pattern_unit.group("tram_k") and unit_str not in ("trăm", "tram"):
                span_end = pattern_unit.end("unit")
                raw_span = (pattern_unit.start(), span_end)
            else:
                raw_span = pattern_unit.span()
            explicit_sign = pattern_unit.group("sign")
            raw_num = pattern_unit.group("num").replace(",", ".")
            try:
                val = float(raw_num)
                mult = unit_multipliers.get(unit_str, 1)
                amount = val * mult
                amount_span = raw_span
            except ValueError:
                pass
        else:
            plain_matches = list(
                re.finditer(
                    r"(?i)(?<![\w/.-])(?P<sign>[+-](?=(?:\$|usd)?\d))?(?P<curr_pre>\$|usd)?\s*(?P<num>\d{1,3}(?:[.,]\d{3})+|\d+)\s*(?P<curr_post>đ|vnd|đồng|dong)?\b",
                    msg,
                )
            )
            if plain_matches:
                _qty_unit_re = re.compile(
                    r"(?i)^\s*(?:cái|cai|chiếc|chiec|ly|cốc|coc|phần|phan|suất|suat|bộ|bo|"
                    r"người|nguoi|chai|lon|hộp|hop|gói|goi|tờ|to|cuốn|cuon|quyển|quyen|"
                    r"kg|g|ml|lít|lit|tháng|thang|ngày|ngay|năm|nam|tuần|tuan|giờ|gio|phút|phut|"
                    r"items?|pcs?)\b"
                )
                candidates = [
                    m for m in plain_matches
                    if not (
                        not m.group("curr_pre")
                        and not m.group("curr_post")
                        and _qty_unit_re.match(msg[m.end():])
                    )
                ]
                pool = candidates if candidates else plain_matches

                def _score_plain(m):
                    has_curr = bool(m.group("curr_pre") or m.group("curr_post"))
                    has_sep = bool(re.search(r"[.,]\d{3}", m.group("num")))
                    raw_val = m.group("num").replace(".", "").replace(",", "")
                    try:
                        val = float(raw_val)
                    except ValueError:
                        val = 0.0
                    return (1 if has_curr else 0, 1 if has_sep else 0, val, m.start())

                best_match = max(pool, key=_score_plain)
                explicit_sign = best_match.group("sign")
                raw_s = best_match.group("num").replace(".", "").replace(",", "")
                try:
                    amount = float(raw_s)
                    amount_span = best_match.span()
                except ValueError:
                    pass

    if amount is not None and amount_span is not None:
        msg = msg[:amount_span[0]] + " " + msg[amount_span[1]:]

    # 3. Clean filler words and leading entry command verbs from description
    msg_norm = re.sub(r"\s+", " ", msg)
    cleaned_desc = re.sub(
        r"(?i)(?:\b(?:on|ngày|ngay|hôm nay|hom nay|hôm qua|hom qua|yesterday|today|tầm|khoảng|khoang|giao dịch|giao dich)\b|(?<!chuyển\s)(?<!chuyen\s)\b(?:khoản|khoan)\b)",
        " ",
        msg_norm,
    )
    cleaned_desc = re.sub(r"\s+", " ", cleaned_desc).strip(" .,-:\"'")
    cleaned_desc = re.sub(
        r"(?i)^(?:hãy\s+|hay\s+|giúp tôi\s+|giup toi\s+)?(?:add|log|record|thêm|them|ghi\s+nhận|ghi\s+nhan|ghi|nhập|nhap)\s+(?=\S)",
        "",
        cleaned_desc,
    ).strip(" .,-:\"'")

    date_is_trailing = bool(
        explicit_date
        and date_orig_start is not None
        and (amount_span is None or amount_span[0] < date_orig_start)
    )

    return {
        "date": date_iso,
        "explicit_date": explicit_date,
        "date_is_trailing": date_is_trailing,
        "description": cleaned_desc,
        "amount": amount,
        "explicit_sign": explicit_sign,
    }


def _is_valid_chat_amount(amount) -> bool:
    import math

    if amount is None:
        return False
    try:
        val = float(amount)
    except (TypeError, ValueError):
        return False
    return math.isfinite(val) and 0 < abs(val) <= 999_999_999_999.99


def _parse_chat_txn(message: str, fallback_date: Optional[str] = None) -> dict:
    """Natural‑language parser for Vietnamese & English transaction sentences."""
    parts = _extract_txn_parts(message, default_today=True, fallback_date=fallback_date)
    if not parts["description"] or not _is_valid_chat_amount(parts["amount"]):
        return {}
    return parts


def _parse_chat_batch_items(raw_msg: str) -> list[dict]:
    """Split a multi-line / delimited chat message into individual parsed transaction drafts.

    Supports:
    - Forward date inheritance ('Hôm qua: ăn phở 50k, cà phê 35k')
    - Single trailing shared date ('ăn cơm gà 55k, cá viên chiên55k, uống trà sữa 55k ngày 1/1/2027'
      or 'ăn cơm gà 55k, cá viên chiên 55k, ngày 1/1/2027')
    - Items starting with digits or dates after commas (', 1 Ăn lẩu 800k', ', 1/1 ăn cá viên chiên 50k')
      while preserving thousands/decimal commas with no spaces ('1,500,000', '1,5tr').
    """
    import re
    from pfm_rag.time_utils import today_local

    primary_chunks = [c.strip() for c in re.split(r"[\r\n;]+", raw_msg) if c.strip()]
    expanded_chunks: list[str] = []
    for chunk in primary_chunks:
        comma_parts = [
            p.strip()
            for p in re.split(r"(?:\s+,\s*|\s*,\s+|(?<!\d),\s*|\s*,(?!\d)|,(?=\d{1,2}[/-]\d{1,2}))", chunk)
            if p.strip()
        ]
        if len(comma_parts) > 1:
            valid_count = sum(
                1 for p in comma_parts
                if (_extract_txn_parts(p, default_today=False)["amount"] is not None)
            )
            if valid_count >= 2:
                expanded_chunks.extend(comma_parts)
                continue
        expanded_chunks.append(chunk)

    probes = [_extract_txn_parts(chunk, default_today=False) for chunk in expanded_chunks]
    dated_indices = [i for i, p in enumerate(probes) if p["explicit_date"]]
    shared_trailing_date: Optional[str] = None
    if (
        len(dated_indices) == 1
        and dated_indices[0] == len(probes) - 1
        and probes[-1].get("date_is_trailing")
    ):
        shared_trailing_date = probes[-1]["explicit_date"]

    today_iso = today_local().isoformat()
    items: list[dict] = []
    inherited_date: Optional[str] = None
    for probe in probes:
        if probe["explicit_date"]:
            inherited_date = probe["explicit_date"]
            resolved_date = probe["explicit_date"]
        elif shared_trailing_date:
            resolved_date = shared_trailing_date
        else:
            resolved_date = inherited_date or today_iso

        if probe["amount"] is None:
            # Pure date header/trailer like "Hôm qua:" or "ngày 1/1/2027"
            continue
        if not _is_valid_chat_amount(probe["amount"]):
            continue
        if probe["description"]:
            item = dict(probe)
            item["date"] = resolved_date
            items.append(item)

    return items


def _classify_chat_draft(
    parts: dict,
    user_id: str,
    ai_engine,
    userstore,
) -> dict:
    """Categorize a parsed chat draft and detect whether cashflow direction needs user clarification."""
    from src.nlp.predictor import detect_cashflow_intent

    abs_amt = abs(float(parts["amount"]))
    explicit_sign = parts.get("explicit_sign")
    signed_hint = abs_amt if explicit_sign == "+" else (-abs_amt if explicit_sign == "-" else None)

    cat_result = categorize_for_user(
        user_id=user_id,
        description=parts["description"],
        amount=signed_hint,
        date=parts["date"],
        ai_client=ai_engine,
        userstore=userstore,
    )
    engine = cat_result.get("engine", "unknown")
    category = cat_result.get("category", "Other")
    confidence = cat_result.get("confidence_level", cat_result.get("confidence", "high"))
    confidence_score = cat_result.get("confidence_score")

    needs_direction = False
    is_transfer_inflow = False
    if engine != "user_memory":
        cashflow = detect_cashflow_intent(
            parts["description"],
            amount=signed_hint,
            explicit_sign=explicit_sign,
        )
        if cashflow["intent"] == "ambiguous_direction":
            needs_direction = True
            category = "Transfer"
            confidence = "medium"
            confidence_score = 0.5
            engine = "direction_clarification"
        elif cashflow["intent"] == "income" and explicit_sign != "-":
            category = "Income"
            confidence = "high"
            confidence_score = max(float(confidence_score or 0.95), 0.95)
            engine = "income_heuristic"
        elif cashflow["intent"] == "transfer_in" and explicit_sign != "-":
            category = "Transfer"
            confidence = "high"
            confidence_score = max(float(confidence_score or 0.90), 0.90)
            engine = "transfer_intent_heuristic"
            is_transfer_inflow = True
        elif cashflow["intent"] == "transfer_out" and explicit_sign != "+":
            category = "Transfer"
            confidence = "high"
            confidence_score = max(float(confidence_score or 0.90), 0.90)
            engine = "transfer_intent_heuristic"

    cat_lower = category.lower()
    if cat_lower == "income":
        final_amount = abs_amt
    elif cat_lower in ("transfer", "other") and (explicit_sign == "+" or is_transfer_inflow):
        final_amount = abs_amt
    else:
        final_amount = -abs_amt

    draft = {
        "date": parts["date"],
        "description": parts["description"],
        "amount": final_amount,
        "category": category,
        "confidence": confidence,
        "engine": engine,
        "needs_direction": needs_direction,
    }
    if confidence_score is not None:
        draft["confidence_score"] = confidence_score
    return draft


_CATEGORY_ALIAS_MAP = {
    "food": "Food", "an uong": "Food", "tien an": "Food",
    "transport": "Transport", "di chuyen": "Transport", "di lai": "Transport",
    "shopping": "Shopping", "mua sam": "Shopping",
    "utilities": "Utilities", "hoa don": "Utilities", "tien ich": "Utilities",
    "entertainment": "Entertainment", "giai tri": "Entertainment",
    "health": "Health", "y te": "Health", "suc khoe": "Health",
    "subscriptions": "Subscriptions", "subscription": "Subscriptions", "dich vu dinh ky": "Subscriptions",
    "income": "Income", "thu nhap": "Income",
    "transfer": "Transfer", "chuyen khoan": "Transfer", "chuyen tien": "Transfer",
    "other": "Other", "khac": "Other",
}


def _detect_explicit_category(text: str) -> Optional[str]:
    norm = _norm_vi_text(text)
    norm = norm.strip(" .,-\"'")
    if norm in _CATEGORY_ALIAS_MAP:
        return _CATEGORY_ALIAS_MAP[norm]
    return None


def _find_matching_txns(userstore, user_id: str, query_desc: str, query_date: Optional[str], query_amount: Optional[float]) -> list[dict]:
    txns = userstore.list_transactions(user_id, month=query_date) if query_date else userstore.list_transactions(user_id)
    q_norm = _norm_vi_text(query_desc)
    q_tokens = [tok for tok in q_norm.split() if tok]

    matched = []
    for t in txns:
        if query_amount is not None:
            if abs(abs(float(t.get("amount", 0))) - query_amount) >= 1.0:
                continue
        if q_norm:
            d_norm = _norm_vi_text(t.get("description", ""))
            if q_norm not in d_norm and not all(tok in d_norm for tok in q_tokens):
                continue
        matched.append(t)

    matched.sort(key=lambda x: (str(x.get("date", "")), str(x.get("id", ""))), reverse=True)
    return matched


def _are_distinct_txns(txns: list[dict]) -> bool:
    if len(txns) <= 1:
        return False
    sigs = {(str(t.get("date", "")), _norm_vi_text(t.get("description", "")), round(float(t.get("amount", 0)), 2)) for t in txns}
    return len(sigs) > 1


def handle_chat_transaction(
    user_id: str,
    message: str,
    ai_client,
    userstore,
    rag_service=None,
) -> dict:
    """
    Parse natural-language Add, Edit, or Delete transaction commands,
    execute against userstore, and return a structured status card payload.
    """
    import re
    raw_msg = (message or "").strip()
    if not raw_msg:
        return {"status": "error", "detail": "Vui lòng nhập nội dung giao dịch."}

    ai_engine = getattr(ai_client, "primary", ai_client)

    # 1. Check DELETE intent
    del_match = re.match(
        r"^(?:hãy\s+|hay\s+|làm ơn\s+|lam on\s+|giúp tôi\s+|giup toi\s+|mình muốn\s+|minh muon\s+)?(?:xóa|xoá|xoa|huỷ|hủy|huy|bỏ|bo|delete|remove)\b(?:\s+(?:giao dịch|giao dich|khoản|khoan|mục|muc))?\s*(.*)$",
        raw_msg,
        re.I,
    )
    if del_match:
        target_str = del_match.group(1).strip()
        parts = _extract_txn_parts(target_str, default_today=False)
        if not parts["description"] and parts["amount"] is None and not parts["date"]:
            return {
                "status": "error",
                "detail": "Vui lòng nêu rõ giao dịch cần xóa (ví dụ: 'xóa giao dịch ăn xôi 50k ngày 27-11-2026')."
            }

        matches = _find_matching_txns(userstore, user_id, parts["description"], parts["date"], parts["amount"])
        if not matches:
            return {
                "status": "error",
                "detail": "Không tìm thấy giao dịch nào khớp để xóa. Bạn hãy kiểm tra lại tên, số tiền hoặc ngày."
            }
        if _are_distinct_txns(matches):
            return {
                "status": "ambiguous",
                "action": "delete",
                "candidates": matches[:5],
                "detail": f"Tìm thấy {len(matches)} giao dịch phù hợp. Hãy chọn đúng giao dịch cần xóa:"
            }

        target = matches[0]
        userstore.delete_transaction(user_id, target["id"])
        if rag_service is not None:
            rag_service.sync_after_delete(user_id, target)
        formatted_amount = f"{abs(float(target.get('amount', 0))):,.0f}".replace(",", ".")
        sign = "+" if float(target.get("amount", 0)) >= 0 else "-"
        return {
            "status": "deleted",
            "transaction": target,
            "message": f"Đã xóa giao dịch {sign}{formatted_amount}đ ({target.get('description')}) ngày {target.get('date')}."
        }

    # 2. Check EDIT / UPDATE intent ("sửa/đổi giao dịch A thành/sang B")
    edit_match = re.match(
        r"^(?:hãy\s+|hay\s+|làm ơn\s+|lam on\s+|giúp tôi\s+|giup toi\s+|mình muốn\s+|minh muon\s+)?(?:sửa|sua|đổi|doi|chỉnh sửa|chinh sua|chỉnh|chinh|cập nhật|cap nhat|update|edit|change)\s+(.+?)\s+(?:thành|thanh|sang|->|=>|to)\s+(.+)$",
        raw_msg,
        re.I,
    )
    if edit_match:
        target_raw = edit_match.group(1).strip()
        new_raw = edit_match.group(2).strip()
        is_cat_command = bool(re.search(r"\b(danh mục|danh muc|category|loại|loai)\b", target_raw, re.I))
        is_date_command = bool(re.match(r"^(?:thời gian|thoi gian|ngày|ngay|date|time)\b", target_raw, re.I))
        target_clean = re.sub(
            r"(?i)\b(danh mục|danh muc|category|loại|loai|thời gian|thoi gian|date|time|của|cua)\b",
            " ",
            target_raw,
        )
        if is_date_command:
            target_clean = re.sub(r"(?i)^(?:ngày|ngay)\b", " ", target_clean.strip())
        target_clean = target_clean.strip()

        q_parts = _extract_txn_parts(target_clean, default_today=False)
        if not q_parts["description"] and q_parts["amount"] is None and not q_parts["date"]:
            return {
                "status": "error",
                "detail": "Không xác định được giao dịch cần sửa. Ví dụ: 'đổi giao dịch ăn xôi 50k thành ăn phở 60k'."
            }

        matches = _find_matching_txns(userstore, user_id, q_parts["description"], q_parts["date"], q_parts["amount"])
        if not matches:
            return {
                "status": "error",
                "detail": "Không tìm thấy giao dịch nào khớp để sửa. Bạn hãy kiểm tra lại tên hoặc ngày giao dịch."
            }

        # Build update payload from new_raw
        explicit_cat = _detect_explicit_category(new_raw)
        updates: dict = {}
        new_explicit_sign: Optional[str] = None

        if explicit_cat:
            updates["category"] = explicit_cat
            updates["confidence"] = "high"
            updates["engine"] = "user_confirmed"
        else:
            new_parts = _extract_txn_parts(new_raw, default_today=False)
            new_explicit_sign = new_parts.get("explicit_sign")
            if new_parts["date"]:
                updates["date"] = new_parts["date"]
            if not is_date_command:
                if new_parts["description"]:
                    updates["description"] = new_parts["description"]
                if new_parts["amount"] is not None:
                    if not _is_valid_chat_amount(new_parts["amount"]):
                        return {
                            "status": "error",
                            "detail": "Số tiền cập nhật phải lớn hơn 0 và hợp lệ (tối đa 999.999.999.999đ).",
                        }
                    updates["amount"] = new_parts["amount"]

            if not updates:
                return {
                    "status": "error",
                    "detail": "Không đọc được thông tin mới cần cập nhật (tên mới, số tiền mới, ngày mới hoặc danh mục mới)."
                }

        # Preview/apply against target (or return ambiguous list)
        def _finalize_updates(base_txn: dict, raw_updates: dict, explicit_sign: Optional[str] = None) -> dict:
            final_u = dict(raw_updates)
            eff_desc = final_u.get("description", base_txn.get("description", ""))
            eff_date = final_u.get("date", base_txn.get("date", ""))
            eff_abs_amt = abs(float(final_u.get("amount", base_txn.get("amount", 0))))

            if "category" not in final_u and "description" in final_u:
                signed_hint = (
                    eff_abs_amt
                    if explicit_sign == "+"
                    else (-eff_abs_amt if explicit_sign == "-" else None)
                )
                cat_res = categorize_for_user(
                    user_id=user_id,
                    description=eff_desc,
                    amount=signed_hint,
                    date=eff_date,
                    ai_client=ai_engine,
                    userstore=userstore,
                )
                final_u["category"] = cat_res.get("category", base_txn.get("category", "Other"))
                final_u["confidence"] = cat_res.get("confidence_level", cat_res.get("confidence", "high"))
                final_u["engine"] = cat_res.get("engine", "nlp_ml")

            eff_cat = final_u.get("category", base_txn.get("category", "Other"))
            eff_cat_lower = str(eff_cat).lower()
            base_cat_lower = str(base_txn.get("category", "Other")).lower()
            base_amt = float(base_txn.get("amount", 0.0))
            if "amount" in final_u or "category" in final_u:
                if eff_cat_lower == "income":
                    final_u["amount"] = eff_abs_amt
                elif eff_cat_lower in ("transfer", "other"):
                    if explicit_sign == "+":
                        final_u["amount"] = eff_abs_amt
                    elif explicit_sign == "-":
                        final_u["amount"] = -eff_abs_amt
                    else:
                        final_u["amount"] = eff_abs_amt if base_amt >= 0 else -eff_abs_amt
                else:
                    # Preserve positive refund sign when editing an existing pure-expense refund
                    if (
                        eff_cat_lower == base_cat_lower
                        and base_amt > 0
                        and explicit_sign != "-"
                    ):
                        final_u["amount"] = eff_abs_amt
                    else:
                        final_u["amount"] = -eff_abs_amt
            return final_u

        if _are_distinct_txns(matches):
            resolved_candidates = []
            for cand in matches[:5]:
                cand_copy = dict(cand)
                cand_copy["resolved_updates"] = _finalize_updates(
                    cand, updates, explicit_sign=new_explicit_sign
                )
                resolved_candidates.append(cand_copy)
            return {
                "status": "ambiguous",
                "action": "edit",
                "candidates": resolved_candidates,
                "updates": dict(updates),
                "detail": f"Tìm thấy {len(matches)} giao dịch phù hợp. Hãy chọn đúng giao dịch muốn cập nhật:"
            }

        target = matches[0]
        final_updates = _finalize_updates(target, updates, explicit_sign=new_explicit_sign)
        updated_txn = userstore.update_transaction(user_id, target["id"], final_updates)
        if not updated_txn:
            return {
                "status": "error",
                "detail": "Không thể cập nhật giao dịch (không tìm thấy hoặc đã bị xóa).",
            }
        if explicit_cat and final_updates.get("category") and final_updates["category"] != target.get("category"):
            record_category_feedback(
                userstore=userstore,
                user_id=user_id,
                description=final_updates.get("description") or target.get("description", ""),
                corrected_category=final_updates["category"],
                original_category=target.get("category"),
            )
        saved_updated = updated_txn
        if rag_service is not None:
            rag_service.sync_after_update(user_id, target, saved_updated)
        return {
            "status": "updated",
            "transaction": saved_updated,
            "previous": target,
            "message": f"Đã cập nhật giao dịch thành công."
        }

    # 3. Default ADD intent (supports batch multi-item input & direction clarification)
    batch_parts = _parse_chat_batch_items(raw_msg)
    if len(batch_parts) >= 2:
        preview_items = []
        for parts in batch_parts:
            draft = _classify_chat_draft(parts, user_id, ai_engine, userstore)
            draft["original_category"] = draft["category"]
            draft["original_confidence"] = draft["confidence"]
            preview_items.append(draft)
        return {
            "status": "batch_preview",
            "message": f"Đã phân loại {len(preview_items)} giao dịch. Bạn có thể kiểm tra, chỉnh sửa và bấm Lưu tất cả:",
            "items": preview_items,
        }

    txn = batch_parts[0] if len(batch_parts) == 1 else _parse_chat_txn(raw_msg)
    if not txn:
        probe = _extract_txn_parts(raw_msg, default_today=False)
        if probe.get("amount") is not None and not _is_valid_chat_amount(probe.get("amount")):
            return {
                "status": "error",
                "detail": "Số tiền phải lớn hơn 0 và hợp lệ (tối đa 999.999.999.999đ).",
            }
        return {
            "status": "error",
            "detail": "Không thể trích xuất giao dịch. Ví dụ: 'Ăn xôi 50k', 'Mẹ cho 500k', 'Ăn sáng 30k, cà phê 25k', hoặc 'Sửa giao dịch ăn xôi thành ăn phở 60k'."
        }

    draft = _classify_chat_draft(txn, user_id, ai_engine, userstore)
    if draft.get("needs_direction"):
        formatted_amount = f"{abs(draft['amount']):,.0f}".replace(",", ".")
        return {
            "status": "clarify_direction",
            "detail": f"Giao dịch \"{draft['description']}\" ({formatted_amount}đ) chưa rõ là tiền vào (Thu nhập) hay tiền ra (Chuyển khoản / Chi tiêu). Bạn muốn lưu theo chiều nào?",
            "draft": {
                "date": draft["date"],
                "description": draft["description"],
                "amount": abs(draft["amount"]),
                "inflow_category": "Income",
                "outflow_category": "Transfer",
                "confidence": draft["confidence"],
                "engine": draft["engine"],
            },
        }

    draft.pop("needs_direction", None)
    sign = "+" if draft["amount"] >= 0 else "-"

    created = userstore.add_transaction(user_id, draft)
    saved_txn = created or draft
    if rag_service is not None:
        rag_service.sync_after_create(user_id, saved_txn)

    formatted_amount = f"{abs(saved_txn['amount']):,.0f}".replace(",", ".")
    return {
        "status": "saved",
        "transaction": saved_txn,
        "message": f"Saved {sign}{formatted_amount}đ on {saved_txn['date']} as {saved_txn['category']} (confidence {saved_txn['confidence']})."
    }


def handle_coach_forecast(user_id: str, month: Optional[str], userstore) -> dict:
    """Compute monthly run-rate spending forecast, cap risks, leaks, anomalies, and baseline."""
    from src.adapters import caps as caps_store
    from src import advisor

    caps = caps_store.get_caps(user_id)
    return advisor.build_forecast(user_id=user_id, userstore=userstore, caps=caps, month=month)


def handle_coach_goal_plan(user_id: str, name: str, target_amount: float, target_months: int, userstore) -> dict:
    """Plan a savings goal against the user's 3-month baseline and suggest category caps."""
    from src.adapters import caps as caps_store
    from src import advisor

    caps = caps_store.get_caps(user_id)
    forecast = advisor.build_forecast(user_id=user_id, userstore=userstore, caps=caps)
    return advisor.plan_savings_goal(
        name=name,
        target_amount=target_amount,
        target_months=target_months,
        baseline=forecast["baseline"],
        caps=caps,
    )


def handle_coach_simulate_purchase(
    user_id: str,
    item_name: str,
    amount: float,
    category: str,
    installments: int,
    userstore,
) -> dict:
    """Simulate a planned purchase against projected monthly net, caps, and active savings goals."""
    from src.adapters import caps as caps_store, goals as goals_store
    from src import advisor

    caps = caps_store.get_caps(user_id)
    forecast = advisor.build_forecast(user_id=user_id, userstore=userstore, caps=caps)
    goals = goals_store.list_goals(user_id)
    return advisor.simulate_purchase(
        item_name=item_name,
        amount=amount,
        category=category,
        installments=installments,
        forecast=forecast,
        caps=caps,
        goals=goals,
    )


def handle_coach(user_id: str, ai_client, userstore, rag_service=None, lang: str = "vi") -> dict:
    """Generate budget insights based on the user's spending data, income, caps, forecast, and goals."""
    from datetime import datetime, timezone
    import json
    from pfm_rag.time_utils import now_local_aware
    from src.adapters import caps as caps_store, goals as goals_store
    from src import advisor

    now = now_local_aware()
    current_month_str = now.strftime("%Y-%m")
    if now.month == 1:
        prev_month_str = f"{now.year - 1}-12"
    else:
        prev_month_str = f"{now.year}-{now.month - 1:02d}"

    current_txns = userstore.list_transactions(user_id, month=current_month_str)
    prev_txns = userstore.list_transactions(user_id, month=prev_month_str)

    curr_agg = advisor._aggregate_month_txns(current_txns)
    prev_agg = advisor._aggregate_month_txns(prev_txns)
    curr_totals = curr_agg["by_category"]
    prev_totals = prev_agg["by_category"]
    curr_income = curr_agg["income"]

    chartData = [{"name": k, "value": v} for k, v in curr_totals.items()]
    chartData = sorted(chartData, key=lambda x: x["value"], reverse=True)

    caps = caps_store.get_caps(user_id)
    goals = goals_store.list_goals(user_id)
    forecast = advisor.build_forecast(user_id=user_id, userstore=userstore, caps=caps, month=current_month_str)

    if rag_service is not None:
        coach_payload = rag_service.generate_coach_insights(
            user_id=user_id,
            curr_totals=curr_totals,
            prev_totals=prev_totals,
            current_month_str=current_month_str,
            prev_month_str=prev_month_str,
            lang=lang,
            curr_income=curr_income,
            forecast=forecast,
            goals=goals,
        )
        return {
            "insights": coach_payload["insights"],
            "suggested_caps": coach_payload["suggested_caps"],
            "chartData": chartData,
            "anomalies": coach_payload.get("anomalies", []),
            "generated_at": now.isoformat(),
        }

    summary_text = (
        f"Previous Month ({prev_month_str}) Spending: {prev_totals}. "
        f"Current Month ({current_month_str}) Income: {curr_income}. "
        f"Current Month Spending: {curr_totals}. "
        f"Projected End-of-Month Expense: {forecast['projected_expense']}, Projected Net: {forecast['projected_net']}. "
        f"Active Budget Caps: {caps}. "
        f"At-Risk/Exceeded Caps: {[c for c in forecast['cap_forecasts'] if c['status'] in ('exceeded', 'at_risk', 'warning')]}. "
        f"Recurring Spending Leaks: {forecast['recurring_leaks'][:3]}. "
        f"Active Savings Goals: {goals[:3]}."
    )

    prompt = f"""Analyze the user's financial data and provide financial insights and budget cap suggestions.
Data Summary: {summary_text}

Guidelines:
- {"Respond in English for all user-facing strings (keep category keys in PascalCase)." if str(lang or "vi").strip().lower().startswith("en") else "Respond in Vietnamese for all user-facing strings (keep category keys in PascalCase)."}
- Reference the user's actual income, spending categories, projected end-of-month balance, recurring leaks, or savings goals when relevant.
- Do NOT suggest a budget cap for a category that already has one in Active Budget Caps unless raising/lowering it is clearly justified.

Format the output STRICTLY as a JSON object. Do not include markdown code block wrappers (like ```json), just the raw JSON.
The JSON object must have:
- "insights": An array of 3-5 insight objects. Each insight has: "title" (string), "description" (string), "type" ("positive", "warning", or "neutral"), and "actionable_steps" (array of strings).
- "suggested_caps": An array of budget cap suggestions. Each suggestion has: "category" (string), "suggested_cap" (number, positive integer), and "reason" (string). Only suggest caps for categories where the user is overspending or spending significantly.

Example:
{{
  "insights": [
    {{
      "title": "High Food Spending",
      "description": "You spent heavily on Food this month.",
      "type": "warning",
      "actionable_steps": ["Cook at home 3 times this week"]
    }}
  ],
  "suggested_caps": [
    {{
      "category": "Food",
      "suggested_cap": 2000000,
      "reason": "Based on last month's spending of 2.5M, a 2M cap will help you save."
    }}
  ]
}}
"""

    reply = ai_client.chat(user_id, prompt, userstore)

    try:
        if "```json" in reply:
            reply = reply.split("```json")[1].split("```")[0].strip()
        elif "```" in reply:
            reply = reply.split("```")[1].split("```")[0].strip()

        start_idx = reply.find('{')
        end_idx = reply.rfind('}')
        if start_idx != -1 and end_idx != -1:
            reply = reply[start_idx:end_idx + 1]

        result = json.loads(reply)
        insights = result.get("insights", [])
        suggested_caps = result.get("suggested_caps", [])
    except Exception as e:
        insights = [
            {
                "title": "AI Insight Error",
                "description": f"Failed to parse AI output. Raw text: {reply}. Error: {str(e)}",
                "type": "neutral",
                "actionable_steps": ["Check the backend logs."],
            }
        ]
        suggested_caps = []

    return {
        "insights": insights,
        "suggested_caps": suggested_caps,
        "chartData": chartData,
        "generated_at": now.isoformat(),
    }

