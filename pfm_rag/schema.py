"""
Canonical schemas and data contracts for the Personal Finance RAG (BudgetBot) module.
"""

from __future__ import annotations
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class Transaction(BaseModel):
    """
    Canonical representation of a single personal expense transaction.
    """
    id: str = Field(description="Unique transaction identifier")
    user_id: str = Field(description="Unique user/tenant identifier")
    date: datetime = Field(description="Timestamp of the transaction")
    amount: float = Field(ge=0, description="Monetary value in standard currency unit (e.g., VNĐ)")
    category: str = Field(description="Primary expense category (e.g., 'Ăn uống', 'Di chuyển')")
    description: str = Field(default="", description="User note, bank transfer remark, or merchant description")
    wallet_type: str = Field(default="Tiền mặt", description="Account/Wallet used (e.g., 'Tiền mặt', 'Tài khoản VCB', 'MoMo')")
    is_income: bool = Field(default=False, description="True for income, False for expense")
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Arbitrary additional metadata")


class AggregatedChunk(BaseModel):
    """
    A structured, pre-aggregated summary representing either category totals or overall monthly metrics.
    """
    id: str = Field(description="Composite unique ID: user_id:period:category or user_id:period:overview")
    user_id: str = Field(description="Owner user ID")
    chunk_type: Literal["category", "overview", "recent_highlight", "transaction"] = Field(description="Type of aggregation chunk")
    period: str = Field(description="Calendar period identifier, formatted as YYYY-MM")
    category: Optional[str] = Field(default=None, description="Category name if chunk_type is 'category'")
    text_content: str = Field(description="Natural language Vietnamese text embedded with verified figures for vector embedding")
    metrics: Dict[str, Any] = Field(default_factory=dict, description="Exact pre-computed SQL metrics (sum, count, avg, min, max)")
    transaction_ids: List[str] = Field(default_factory=list, description="IDs of transactions underlying this chunk")


class TemporalScope(BaseModel):
    """
    Normalized date boundary representing an explicit accounting timeframe.
    """
    start_date: datetime = Field(description="Inclusive start timestamp")
    end_date: datetime = Field(description="Inclusive end timestamp")
    label: str = Field(description="Human-readable label, e.g., 'Tháng 05/2026'")
    period_key: str = Field(description="Period key, e.g., '2026-05'")


class NormalizedQuery(BaseModel):
    """
    Structured outcome of the Vietnamese query understanding and normalization step.
    """
    original_query: str
    rewritten_query: Optional[str] = None
    intent: Literal["metric_lookup", "semantic_search", "comparison", "anomaly_check", "general_advice"]
    is_comparative: bool = False
    temporal_scopes: List[TemporalScope] = Field(default_factory=list)
    has_explicit_temporal_scope: bool = False
    target_categories: List[str] = Field(default_factory=list)
    search_keywords: List[str] = Field(default_factory=list)
    semantic_concepts: List[str] = Field(default_factory=list)
    min_amount: Optional[float] = None
    max_amount: Optional[float] = None
    top_n: Optional[int] = None
    day_type: Optional[Literal["weekend", "weekday", "compare"]] = None
    advisor_intent: Optional[Literal["goal", "forecast", "leak", "what_if"]] = None
    is_why_query: bool = False
    what_if_cut_pct: Optional[float] = None
    use_keyword_filter: bool = False
    is_list_query: bool = False
    include_all_types: bool = False
    excluded_categories: List[str] = Field(default_factory=list)
    excluded_keywords: List[str] = Field(default_factory=list)
    transaction_type: Optional[Literal["all", "expense", "income"]] = None
    weekdays: Optional[List[int]] = None
    sort_by: Optional[Literal["date_desc", "date_asc", "amount_desc", "amount_asc"]] = None
    group_by: Optional[Literal["category", "month", "day", "weekday", "merchant"]] = None
    planner_used: bool = False


class AnomalyReport(BaseModel):
    """
    Statistical spending outlier detected against category history.
    """
    transaction: Transaction
    category_mean: float
    category_std: float
    z_score: float
    message: str


class BudgetResponse(BaseModel):
    """
    Final output contract delivered to host applications (React, React Native, Bots).
    """
    answer: str = Field(description="Natural language answer in Vietnamese")
    evidence_transactions: List[Transaction] = Field(default_factory=list, description="Verifiable transaction records substantiating the answer")
    metrics: Dict[str, Any] = Field(default_factory=dict, description="Verified deterministic calculations (sums, differences, percentages)")
    verification_status: Literal["passed", "corrected", "failed"] = Field(default="passed")
    faithfulness_score: float = Field(default=1.0, ge=0.0, le=1.0, description="Proportion of verified claims over total claims")
    execution_trace: Dict[str, Any] = Field(default_factory=dict, description="Execution metadata for auditability")
    summary_cards: List[Dict[str, Any]] = Field(default_factory=list, description="2-3 highlight KPI cards for Web UI")
    suggested_actions: List[Dict[str, Any]] = Field(default_factory=list, description="Actionable UI buttons (set_cap, filter_transactions, open_goal_planner)")
    follow_up_suggestions: List[str] = Field(default_factory=list, description="2-3 context-aware follow-up questions")
