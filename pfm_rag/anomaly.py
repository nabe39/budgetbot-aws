"""
Statistical Anomaly and Outlier Detector for Personal Expenses.
Implements ADR 0009: Mathematically grounded spike identification.
"""

from __future__ import annotations
from collections import defaultdict
import math
from typing import Dict, List
from pfm_rag.schema import AnomalyReport, Transaction
from pfm_rag.aggregator import format_currency_vn


class AnomalyDetector:
    """
    Detects unusual, high-variance personal expenses using category-specific statistical baselines.
    """

    def __init__(self, z_threshold: float = 2.0, min_category_samples: int = 3):
        self.z_threshold = z_threshold
        self.min_category_samples = min_category_samples

    def detect_anomalies(self, transactions: List[Transaction]) -> List[AnomalyReport]:
        expenses = [
            t
            for t in transactions
            if not t.is_income
            and not bool((t.metadata or {}).get("is_refund"))
            and str(t.category or "").strip().lower() not in ("transfer", "chuyển khoản", "chuyen khoan")
        ]
        if not expenses:
            return []

        # Group by category
        cat_map: Dict[str, List[Transaction]] = defaultdict(list)
        for t in expenses:
            cat_map[t.category].append(t)

        anomalies: List[AnomalyReport] = []

        for category, cat_txs in cat_map.items():
            if len(cat_txs) < self.min_category_samples:
                # Single transaction in a category (e.g. monthly rent) is not an intra-category outlier.
                if len(cat_txs) < 2:
                    continue
                # For 2-transaction categories, flag only when strictly dominant (>= 75% share, i.e. >= 3x the other).
                amounts_pair = [t.amount for t in cat_txs]
                tot = sum(amounts_pair)
                if tot <= 0:
                    continue
                pair_mean = tot / 2.0
                pair_std = math.sqrt(sum((x - pair_mean) ** 2 for x in amounts_pair))
                for t in cat_txs:
                    if t.amount >= 0.75 * tot and t.amount > 500000:
                        peer = max(1e-6, tot - t.amount)
                        ratio_score = round(t.amount / peer, 2)
                        anomalies.append(
                            AnomalyReport(
                                transaction=t,
                                category_mean=round(pair_mean, 2),
                                category_std=round(pair_std, 2),
                                z_score=ratio_score,
                                message=(
                                    f"Giao dịch '{t.description or category}' ({format_currency_vn(t.amount)}) "
                                    f"chiếm hơn 75% tổng chi tiêu danh mục {category} (gấp {ratio_score:.1f}x khoản còn lại)."
                                ),
                            )
                        )
                continue

            amounts = [t.amount for t in cat_txs]
            mean = sum(amounts) / len(amounts)
            variance = sum((x - mean) ** 2 for x in amounts) / (len(amounts) - 1)
            std_dev = math.sqrt(variance)

            # Prevent division by zero if all amounts are identical
            if std_dev < 1e-6:
                continue

            effective_threshold = min(self.z_threshold, (len(cat_txs) - 1) / math.sqrt(len(cat_txs)) * 0.95) if len(cat_txs) < 8 else self.z_threshold

            for t in cat_txs:
                z_score = (t.amount - mean) / std_dev
                if z_score >= effective_threshold:
                    ratio = t.amount / mean if mean > 0 else 1.0
                    anomalies.append(
                        AnomalyReport(
                            transaction=t,
                            category_mean=round(mean, 2),
                            category_std=round(std_dev, 2),
                            z_score=round(z_score, 2),
                            message=(
                                f"Khoản chi '{t.description or category}' ({format_currency_vn(t.amount)}) "
                                f"vào ngày {t.date.strftime('%d/%m/%Y')} cao gấp {ratio:.1f} lần "
                                f"mức trung bình của danh mục {category} ({format_currency_vn(mean)})."
                            )
                        )
                    )

        # Sort anomalies by descending z_score
        anomalies.sort(key=lambda r: r.z_score, reverse=True)
        return anomalies
