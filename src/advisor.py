"""Proactive financial advisor calculations: forecasting, leak detection, goal planning & simulation."""
import calendar
from collections import defaultdict
from datetime import date, datetime, timezone
import math
import re
from typing import Optional

from pfm_rag.time_utils import today_local
from src.handlers import CATEGORY_CANONICAL, STANDARD_CATEGORIES


# Discretionary categories prioritized for budget reduction suggestions
DISCRETIONARY_WEIGHTS = {
    "Shopping": 1.0,
    "Entertainment": 1.0,
    "Subscriptions": 0.9,
    "Food": 0.65,
    "Other": 0.6,
    "Transport": 0.45,
}
MAX_REDUCTION_RATIO = {
    "Shopping": 0.45,
    "Entertainment": 0.45,
    "Subscriptions": 0.40,
    "Other": 0.35,
    "Food": 0.25,
    "Transport": 0.20,
}


def _canonical_category(raw_cat: str) -> str:
    return CATEGORY_CANONICAL.get(str(raw_cat or "").strip().lower(), "Other")


def _shift_month(month_str: str, delta: int) -> str:
    """Shift YYYY-MM by `delta` months."""
    y, m = map(int, month_str.split("-"))
    total_m = (y * 12 + (m - 1)) + delta
    ny, nm = divmod(total_m, 12)
    return f"{ny:04d}-{nm + 1:02d}"


def _normalize_merchant_key(description: str) -> str:
    """Normalize transaction description so recurring small purchases group together."""
    text = str(description or "").strip().lower()
    # Strip long numeric codes / timestamps / currency suffixes
    text = re.sub(r"\b(?:ft|trx|ref|id)[a-z0-9]*\b", " ", text)
    text = re.sub(r"\b\d{4,}\b", " ", text)
    text = re.sub(r"\d+[.,]?\d*\s*(?:k|m|đ|d|vnd)\b", " ", text)
    text = re.sub(r"[^\w\sÀ-ỹ]", " ", text)
    tokens = [tok for tok in text.split() if len(tok) > 1 or tok.isalpha()]
    if not tokens:
        return "other"
    return " ".join(tokens[:3])


_PURE_EXPENSE_CATEGORIES = {
    "Food",
    "Transport",
    "Shopping",
    "Utilities",
    "Entertainment",
    "Health",
    "Subscriptions",
}


def _aggregate_month_txns(txns: list[dict]) -> dict:
    """Split monthly transactions into income, expense total, transfers, and expense by category.

    Positive amounts on pure expense categories are treated as refunds (offsetting that
    category's net expense, clamped at >= 0) rather than inflating income.
    """
    income = 0.0
    expense = 0.0
    transfer_in = 0.0
    transfer_out = 0.0
    by_category = defaultdict(float)
    pure_exp_signed = defaultdict(float)
    expense_items = []

    for txn in txns:
        amt = float(txn.get("amount", 0.0) or 0.0)
        cat = _canonical_category(txn.get("category", "Other"))
        if cat == "Income":
            income += abs(amt)
        elif cat in _PURE_EXPENSE_CATEGORIES:
            pure_exp_signed[cat] += -amt
            if amt < 0:
                expense_items.append({**txn, "category": cat, "abs_amount": abs(amt)})
        elif amt > 0:
            abs_amt = abs(amt)
            income += abs_amt
            if cat == "Transfer":
                transfer_in += abs_amt
        elif amt < 0:
            abs_amt = abs(amt)
            expense += abs_amt
            by_category[cat] += abs_amt
            if cat == "Transfer":
                transfer_out += abs_amt
            expense_items.append({**txn, "category": cat, "abs_amount": abs_amt})

    for cat, net_spend in pure_exp_signed.items():
        if net_spend > 0:
            by_category[cat] += net_spend
            expense += net_spend

    return {
        "income": round(income, 2),
        "expense": round(expense, 2),
        "transfer_in": round(transfer_in, 2),
        "transfer_out": round(transfer_out, 2),
        "by_category": {k: round(v, 2) for k, v in by_category.items()},
        "expense_items": expense_items,
    }


def _compute_baseline(user_id: str, target_month: str, userstore, current_agg: dict) -> dict:
    """Compute 3-month baseline averages from previous months (or fallback to current month)."""
    month_aggs = []
    for delta in (-1, -2, -3):
        m_str = _shift_month(target_month, delta)
        txns = userstore.list_transactions(user_id, month=m_str)
        if txns:
            month_aggs.append(_aggregate_month_txns(txns))

    has_prior_history = len(month_aggs) > 0
    if not month_aggs and (current_agg["income"] > 0 or current_agg["expense"] > 0):
        month_aggs = [current_agg]

    if not month_aggs:
        return {
            "months_analyzed": 0,
            "has_prior_history": False,
            "avg_income": 0.0,
            "avg_expense": 0.0,
            "avg_net": 0.0,
            "avg_by_category": {},
        }

    n = len(month_aggs)
    avg_income = round(sum(a["income"] for a in month_aggs) / n, 2)
    avg_expense = round(sum(a["expense"] for a in month_aggs) / n, 2)

    cat_sums = defaultdict(float)
    for a in month_aggs:
        for cat, val in a["by_category"].items():
            cat_sums[cat] += val

    avg_by_cat = {cat: round(val / n, 2) for cat, val in cat_sums.items() if val > 0}
    return {
        "months_analyzed": n,
        "has_prior_history": has_prior_history,
        "avg_income": avg_income,
        "avg_expense": avg_expense,
        "avg_net": round(avg_income - avg_expense, 2),
        "avg_by_category": avg_by_cat,
    }


def _project_month_spend(
    spent: float,
    *,
    is_current_month: bool,
    days_elapsed: int,
    days_remaining: int,
    days_in_month: int,
    prior_avg: float = 0.0,
    has_prior_history: bool = False,
) -> float:
    """
    Project month-end spend without Day 1-4 linear blow-up (e.g. multiplying Day 1 bills by 15x-31x).
    - Past/future months: exact actual spend.
    - Current month, days_elapsed >= 5: standard linear run-rate.
    - Current month, days_elapsed < 5:
      * If prior historical baseline exists: anchor to historical average when early spend
        is still within baseline, or add only a gentle remaining-month variable buffer when
        early spend already exceeds baseline (avoiding lump-sum Day-1 bill multiplication).
      * Otherwise: dampen multiplier conservatively (capped at 1.5x).
    """
    if not is_current_month or days_elapsed <= 0:
        return round(spent, 2)
    raw_proj = (spent / days_elapsed) * days_in_month
    if days_elapsed >= 5:
        return round(raw_proj, 2)
    if has_prior_history and prior_avg > 0:
        if spent <= prior_avg:
            return round(prior_avg, 2)
        buffer = 0.25 * (days_remaining / days_in_month) * prior_avg
        return round(spent + buffer, 2)
    dampened_mult = min(days_in_month / days_elapsed, 1.5)
    return round(max(spent, spent * dampened_mult), 2)


def _detect_recurring_leaks(expense_items: list[dict]) -> list[dict]:
    """Find recurring spending patterns (repeated merchants/descriptions) in the month."""
    groups = defaultdict(list)
    for item in expense_items:
        cat = item["category"]
        if cat in ("Transfer", "Utilities"):
            continue
        key = (_normalize_merchant_key(item.get("description", "")), cat)
        groups[key].append(item)

    leaks = []
    for (norm_key, cat), items in groups.items():
        total = sum(x["abs_amount"] for x in items)
        count = len(items)
        if count >= 3 or (count >= 2 and total >= 150_000):
            leaks.append({
                "pattern": items[0].get("description", norm_key),
                "normalized_key": norm_key,
                "category": cat,
                "count": count,
                "total_amount": round(total, 2),
                "avg_amount": round(total / count, 2),
                "annualized_impact": round(total * 12, 2),
            })

    leaks.sort(key=lambda x: x["total_amount"], reverse=True)
    return leaks[:6]


def _detect_anomalies(
    expense_items: list[dict],
    user_id: str,
    target_month: str,
    userstore,
) -> list[dict]:
    """Flag unusually large individual expenses compared to category peer averages (leave-one-out)."""
    cat_samples = defaultdict(list)
    for delta in (-3, -2, -1):
        m_str = _shift_month(target_month, delta)
        for txn in userstore.list_transactions(user_id, month=m_str):
            amt = float(txn.get("amount", 0.0))
            cat = _canonical_category(txn.get("category", "Other"))
            if cat != "Income" and amt < 0:
                cat_samples[cat].append(abs(amt))

    for item in expense_items:
        cat_samples[item["category"]].append(item["abs_amount"])

    anomalies = []
    for item in expense_items:
        cat = item["category"]
        if cat in ("Transfer", "Subscriptions"):
            continue
        samples = cat_samples.get(cat, [])
        if len(samples) < 2:
            continue
        if len(samples) == 2 and cat == "Utilities":
            continue
        amt = item["abs_amount"]
        # Leave-one-out average so an extreme outlier does not inflate its own baseline
        peer_sum = sum(samples) - amt
        peer_count = len(samples) - 1
        avg_amt = (peer_sum / peer_count) if peer_count > 0 else 0.0
        min_mult = 3.0 if len(samples) == 2 else 2.0
        if avg_amt > 0 and amt >= max(500_000.0, avg_amt * min_mult):
            anomalies.append({
                "id": item.get("id"),
                "date": item.get("date"),
                "description": item.get("description"),
                "category": cat,
                "amount": round(amt, 2),
                "category_avg": round(avg_amt, 2),
                "multiplier": round(amt / avg_amt, 1),
            })

    anomalies.sort(key=lambda x: x["amount"], reverse=True)
    return anomalies[:5]


def build_forecast(
    user_id: str,
    userstore,
    caps: dict,
    month: Optional[str] = None,
    today: Optional[date] = None,
) -> dict:
    """Build run-rate spending forecast, cap risk alerts, leaks, anomalies, and 3-month baseline."""
    ref_today = today or today_local()
    current_month_str = ref_today.strftime("%Y-%m")
    target_month = (month or current_month_str).strip()
    try:
        parts = target_month.split("-")
        if len(parts) != 2 or len(parts[0]) != 4 or len(parts[1]) != 2:
            raise ValueError("Invalid format")
        year, mon = int(parts[0]), int(parts[1])
        days_in_month = calendar.monthrange(year, mon)[1]
    except Exception as exc:
        raise ValueError(f"Invalid month format '{target_month}', expected YYYY-MM") from exc

    if target_month == current_month_str:
        days_elapsed = max(1, ref_today.day)
        days_remaining = max(0, days_in_month - ref_today.day)
        is_current_month = True
    elif target_month < current_month_str:
        days_elapsed = days_in_month
        days_remaining = 0
        is_current_month = False
    else:
        days_elapsed = 0
        days_remaining = days_in_month
        is_current_month = False

    curr_txns = userstore.list_transactions(user_id, month=target_month)
    curr_agg = _aggregate_month_txns(curr_txns)

    prev_month_str = _shift_month(target_month, -1)
    prev_txns = userstore.list_transactions(user_id, month=prev_month_str)
    prev_agg = _aggregate_month_txns(prev_txns)

    if days_elapsed > 0:
        daily_burn_rate = round(curr_agg["expense"] / days_elapsed, 2)
    else:
        daily_burn_rate = 0.0

    baseline = _compute_baseline(user_id, target_month, userstore, curr_agg)
    has_prior_history = bool(baseline.get("has_prior_history"))
    early_month_projection = bool(is_current_month and days_elapsed < 5)

    projected_expense = _project_month_spend(
        curr_agg["expense"],
        is_current_month=is_current_month,
        days_elapsed=days_elapsed,
        days_remaining=days_remaining,
        days_in_month=days_in_month,
        prior_avg=float(baseline.get("avg_expense", 0.0) or 0.0),
        has_prior_history=has_prior_history,
    )

    if is_current_month and curr_agg["income"] == 0 and float(baseline.get("avg_income", 0.0)) > 0:
        expected_income = float(baseline["avg_income"])
        income_estimated = True
    else:
        expected_income = float(curr_agg["income"])
        income_estimated = False

    projected_net = round(expected_income - projected_expense, 2)

    # Cap forecasts (exclude Income/Transfer even if legacy cap rows exist in DB)
    cap_forecasts = []
    for cat, cap_val in caps.items():
        if str(cat).strip().lower() in ("income", "transfer"):
            continue
        cap_amt = float(cap_val)
        spent = float(curr_agg["by_category"].get(cat, 0.0))
        proj_spend = _project_month_spend(
            spent,
            is_current_month=is_current_month,
            days_elapsed=days_elapsed,
            days_remaining=days_remaining,
            days_in_month=days_in_month,
            prior_avg=float((baseline.get("avg_by_category") or {}).get(cat, 0.0) or 0.0),
            has_prior_history=has_prior_history,
        )

        pct = round((spent / cap_amt) * 100, 1) if cap_amt > 0 else 0.0
        proj_pct = round((proj_spend / cap_amt) * 100, 1) if cap_amt > 0 else 0.0

        if spent > cap_amt:
            status = "exceeded"
        elif is_current_month and proj_spend > cap_amt:
            status = "at_risk"
        elif pct >= 80.0:
            status = "warning"
        else:
            status = "safe"

        remaining = round(cap_amt - spent, 2)
        safe_daily = (
            round(max(0.0, remaining) / days_remaining, 2)
            if (is_current_month and days_remaining > 0)
            else (round(max(0.0, remaining), 2) if is_current_month else 0.0)
        )

        cap_forecasts.append({
            "category": cat,
            "cap": cap_amt,
            "spent": spent,
            "projected_spend": proj_spend,
            "pct": pct,
            "projected_pct": proj_pct,
            "remaining": remaining,
            "safe_daily_allowance": safe_daily,
            "status": status,
        })

    status_rank = {"exceeded": 0, "at_risk": 1, "warning": 2, "safe": 3}
    cap_forecasts.sort(key=lambda x: (status_rank.get(x["status"], 9), -x["projected_pct"]))

    # Uncapped top spending categories
    uncapped_top = []
    for cat, spent in sorted(curr_agg["by_category"].items(), key=lambda kv: -kv[1]):
        if cat in caps or cat in ("Income", "Transfer") or spent <= 0:
            continue
        proj_cat = _project_month_spend(
            spent,
            is_current_month=is_current_month,
            days_elapsed=days_elapsed,
            days_remaining=days_remaining,
            days_in_month=days_in_month,
            prior_avg=float((baseline.get("avg_by_category") or {}).get(cat, 0.0) or 0.0),
            has_prior_history=has_prior_history,
        )
        suggested = max(500_000.0, round((proj_cat * 0.9) / 100_000) * 100_000)
        uncapped_top.append({
            "category": cat,
            "spent": spent,
            "projected_spend": proj_cat,
            "suggested_cap": float(suggested),
        })
        if len(uncapped_top) >= 3:
            break

    recurring_leaks = _detect_recurring_leaks(curr_agg["expense_items"])
    anomalies = _detect_anomalies(curr_agg["expense_items"], user_id, target_month, userstore)

    # Month-over-month expense change
    mom_change_pct = None
    if prev_agg["expense"] > 0:
        mom_change_pct = round(((projected_expense - prev_agg["expense"]) / prev_agg["expense"]) * 100, 1)

    return {
        "month": target_month,
        "prev_month": prev_month_str,
        "is_current_month": is_current_month,
        "is_early_month": is_current_month and days_elapsed <= 3,
        "early_month_projection": early_month_projection,
        "days_elapsed": days_elapsed,
        "days_in_month": days_in_month,
        "days_remaining": days_remaining,
        "current_income": curr_agg["income"],
        "expected_income": round(expected_income, 2),
        "income_estimated": income_estimated,
        "current_expense": curr_agg["expense"],
        "prev_month_expense": prev_agg["expense"],
        "daily_burn_rate": daily_burn_rate,
        "projected_expense": projected_expense,
        "projected_net": projected_net,
        "mom_change_pct": mom_change_pct,
        "by_category": curr_agg["by_category"],
        "cap_forecasts": cap_forecasts,
        "uncapped_top_categories": uncapped_top,
        "recurring_leaks": recurring_leaks,
        "anomalies": anomalies,
        "baseline": baseline,
    }


def plan_savings_goal(
    name: str,
    target_amount: float,
    target_months: int,
    baseline: dict,
    caps: dict,
) -> dict:
    """Compute feasibility and category budget adjustments to hit a savings goal."""
    if target_amount <= 0 or target_months < 1:
        raise ValueError("Target amount must be > 0 and target months >= 1")

    monthly_required = round(target_amount / target_months, 2)
    avg_income = float(baseline.get("avg_income", 0.0))
    avg_expense = float(baseline.get("avg_expense", 0.0))
    current_surplus = round(avg_income - avg_expense, 2)
    break_even_gap = round(max(0.0, -current_surplus), 2)
    monthly_gap = round(max(0.0, monthly_required - current_surplus), 2)

    avg_by_cat = baseline.get("avg_by_category", {})

    # Calculate max safely reducible budget across discretionary categories
    cut_candidates = []
    max_reducible_total = 0.0
    for cat, weight in DISCRETIONARY_WEIGHTS.items():
        cat_avg = float(avg_by_cat.get(cat, 0.0))
        if cat_avg <= 0:
            continue
        max_cut = cat_avg * MAX_REDUCTION_RATIO.get(cat, 0.25)
        max_reducible_total += max_cut
        cut_candidates.append({
            "category": cat,
            "avg_spend": cat_avg,
            "weighted_potential": max_cut * weight,
            "max_cut": max_cut,
        })

    recommended_cuts = []
    total_planned_cut = 0.0
    if monthly_gap > 0 and cut_candidates:
        total_potential = sum(c["weighted_potential"] for c in cut_candidates) or 1.0
        for c in sorted(cut_candidates, key=lambda x: -x["weighted_potential"]):
            share = (c["weighted_potential"] / total_potential) * monthly_gap
            cut_amt = min(c["max_cut"], share)
            cut_amt = round(cut_amt / 50_000) * 50_000
            if cut_amt <= 0 and share >= 25_000:
                cut_amt = 50_000
            if cut_amt <= 0:
                continue
            suggested_cap = max(100_000.0, round((c["avg_spend"] - cut_amt) / 50_000) * 50_000)
            actual_cut = max(0.0, round(c["avg_spend"] - suggested_cap, 2))
            if actual_cut <= 0:
                continue
            total_planned_cut += actual_cut
            recommended_cuts.append({
                "category": c["category"],
                "avg_spend": c["avg_spend"],
                "cut_amount": actual_cut,
                "suggested_cap": float(suggested_cap),
                "current_cap": float(caps[c["category"]]) if c["category"] in caps else None,
            })

    if avg_income <= 0 and avg_expense <= 0:
        feasibility = "no_data"
    elif monthly_gap == 0:
        feasibility = "feasible"
    elif total_planned_cut >= monthly_gap * 0.85 and max_reducible_total >= monthly_gap * 0.85:
        feasibility = "achievable_with_cuts"
    else:
        feasibility = "stretch"

    net_after_cuts = current_surplus + min(max_reducible_total, total_planned_cut or max_reducible_total)
    if net_after_cuts > 0:
        recommended_months = int(max(target_months, math.ceil(target_amount / net_after_cuts)))
        requires_income_increase = False
        monthly_deficit_after_cuts = 0.0
    else:
        recommended_months = None
        requires_income_increase = True
        monthly_deficit_after_cuts = round(abs(net_after_cuts), 2)

    return {
        "name": name,
        "target_amount": round(target_amount, 2),
        "target_months": int(target_months),
        "monthly_required": monthly_required,
        "avg_income": avg_income,
        "avg_expense": avg_expense,
        "current_surplus": current_surplus,
        "break_even_gap": break_even_gap,
        "monthly_gap": monthly_gap,
        "feasibility": feasibility,
        "recommended_months": recommended_months,
        "requires_income_increase": requires_income_increase,
        "monthly_deficit_after_cuts": monthly_deficit_after_cuts,
        "total_planned_cut": round(total_planned_cut, 2),
        "recommended_cuts": recommended_cuts,
    }


def simulate_purchase(
    item_name: str,
    amount: float,
    category: str,
    installments: int,
    forecast: dict,
    caps: dict,
    goals: list[dict],
) -> dict:
    """Simulate the financial impact of a planned purchase (one-time or installments)."""
    if amount <= 0:
        raise ValueError("Purchase amount must be positive")
    inst = max(1, int(installments))
    cat = _canonical_category(category)
    monthly_hit = round(float(amount) / inst, 2)

    projected_net_before = float(forecast.get("projected_net", 0.0))
    projected_net_after = round(projected_net_before - monthly_hit, 2)

    current_income = float(forecast.get("current_income", 0.0))
    baseline_income = float(forecast.get("baseline", {}).get("avg_income", 0.0))
    ref_income = current_income if current_income > 0 else baseline_income

    cat_spent = float(forecast.get("by_category", {}).get(cat, 0.0))
    cap_entry = next((c for c in forecast.get("cap_forecasts", []) if c["category"] == cat), None)
    if cap_entry is not None:
        cat_projected_before = float(cap_entry["projected_spend"])
    else:
        baseline_info = forecast.get("baseline") or {}
        cat_projected_before = _project_month_spend(
            cat_spent,
            is_current_month=bool(forecast.get("is_current_month")),
            days_elapsed=int(forecast.get("days_elapsed", 0) or 0),
            days_remaining=int(forecast.get("days_remaining", 0) or 0),
            days_in_month=int(forecast.get("days_in_month", 30) or 30),
            prior_avg=float((baseline_info.get("avg_by_category") or {}).get(cat, 0.0) or 0.0),
            has_prior_history=bool(baseline_info.get("has_prior_history")),
        )
    cat_projected_after = round(cat_projected_before + monthly_hit, 2)

    cap_limit = float(caps[cat]) if cat in caps else None
    cap_exceeded = bool(cap_limit is not None and cat_projected_after > cap_limit)
    cap_over_by = round(max(0.0, cat_projected_after - cap_limit), 2) if cap_limit is not None else 0.0

    total_goal_monthly = round(sum(float(g.get("monthly_required", 0.0)) for g in goals), 2)
    impacts_goals = bool(total_goal_monthly > 0 and projected_net_after < total_goal_monthly)

    if ref_income > 0 and monthly_hit > ref_income * 0.5:
        verdict = "delay"
    elif current_income > 0 and projected_net_after < 0:
        verdict = "delay"
    elif cap_exceeded or impacts_goals or (current_income == 0 and projected_net_after < 0):
        verdict = "caution"
    else:
        verdict = "safe"

    suggested_installments = inst
    if verdict in ("delay", "caution") and inst == 1 and ref_income > 0 and amount >= 500_000.0:
        safe_monthly_budget = max(ref_income * 0.2, projected_net_before - total_goal_monthly, 500_000.0)
        suggested_installments = min(12, max(2, math.ceil(amount / safe_monthly_budget)))

    return {
        "item_name": item_name,
        "amount": round(amount, 2),
        "category": cat,
        "installments": inst,
        "monthly_hit": monthly_hit,
        "projected_net_before": projected_net_before,
        "projected_net_after": projected_net_after,
        "cap_limit": cap_limit,
        "cat_projected_before": cat_projected_before,
        "cat_projected_after": cat_projected_after,
        "cap_exceeded": cap_exceeded,
        "cap_over_by": cap_over_by,
        "total_goal_monthly": total_goal_monthly,
        "impacts_goals": impacts_goals,
        "verdict": verdict,
        "suggested_installments": suggested_installments,
    }
