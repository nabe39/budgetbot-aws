"""
Multi-turn Hybrid Query Rewriter for BudgetBot PFM RAG.
Combines deterministic context carry-over (temporal scopes, entities, categories)
with optional LLM-assisted query rewriting for ambiguous conversational follow-ups.
"""

from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional

from pfm_rag.adapters.providers import LLMProvider, MockLLMProvider, ProviderError
from pfm_rag.normalizer import VietnameseNormalizer
from pfm_rag.schema import NormalizedQuery, TemporalScope

logger = logging.getLogger(__name__)

# Follow-up cues that reference prior turn context (switch-entity, switch-period, or drill-down)
_FOLLOWUP_STARTERS = (
    "còn ",
    "con ",
    "thế ",
    "the ",
    "vậy ",
    "vay ",
    "cụ thể",
    "cu the",
    "chi tiết",
    "chi tiet",
    "liệt kê",
    "liet ke",
    "tại sao vậy",
    "tai sao vay",
    "vì sao vậy",
    "what about",
    "how about",
    "and ",
    "list ",
    "show me ",
    "break it down",
    "details",
)

_FOLLOWUP_ANYWHERE = (
    "thì sao",
    "thi sao",
    "trong đó",
    "trong do",
    "trong số đó",
    "trong so do",
    "so với nó",
    "so voi no",
    "so với tháng đó",
    "các khoản đó",
    "các đơn đó",
    "những đơn đó",
    "khoản đó",
    "mục đó",
    "danh mục đó",
    "among those",
    "of those",
    "from those",
    "in those",
    "for those",
    "compared to that",
)

_DRILLDOWN_CUES = (
    "trong đó",
    "trong do",
    "trong số đó",
    "trong so do",
    "chi tiết",
    "chi tiet",
    "cụ thể",
    "cu the",
    "liệt kê",
    "liet ke",
    "các khoản đó",
    "các đơn đó",
    "những đơn đó",
    "khoản đó",
    "among those",
    "of those",
    "from those",
    "break it down",
    "details",
)

_AMBIGUOUS_PRONOUNS = (
    "nó",
    "chúng",
    "cái đó",
    "khoản đó",
    "khoản này",
    "mục đó",
    "tháng đó",
    "kỳ đó",
    "it ",
    "them",
    "that one",
)


class MultiTurnQueryRewriter:
    """
    Resolves conversational follow-up questions into self-contained NormalizedQuery objects.
    """

    @staticmethod
    def _extract_user_turns(history: Optional[List[Dict[str, str]]]) -> List[str]:
        if not history:
            return []
        turns: List[str] = []
        for item in history:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "")).strip().lower()
            content = str(item.get("content", "")).strip()
            if role == "user" and content:
                turns.append(content)
        return turns

    @classmethod
    def is_follow_up(
        cls,
        question: str,
        current_norm: NormalizedQuery,
        history: Optional[List[Dict[str, str]]],
    ) -> bool:
        user_turns = cls._extract_user_turns(history)
        if not user_turns:
            return False

        q = question.strip().lower()
        if any(q.startswith(p) for p in _FOLLOWUP_STARTERS):
            return True
        if any(p in q for p in _FOLLOWUP_ANYWHERE):
            return True

        # Short utterance without explicit temporal scope and explicitly drilling down (Top-N/Why/pronoun/drilldown)
        word_count = len(q.split())
        if word_count <= 9 and not current_norm.has_explicit_temporal_scope:
            if current_norm.top_n is not None or current_norm.is_why_query:
                return True
            if cls._has_ambiguous_pronoun(question) or cls._is_drilldown(question, current_norm):
                return True

        return False

    @staticmethod
    def _is_drilldown(question: str, current_norm: NormalizedQuery) -> bool:
        q = question.strip().lower()
        if any(cue in q for cue in _DRILLDOWN_CUES):
            return True
        # e.g. "5 đơn đắt nhất" or "Tại sao lại tăng?" with no new entities
        has_new_entity = bool(
            current_norm.search_keywords
            or current_norm.semantic_concepts
            or current_norm.target_categories
        )
        if not has_new_entity and (current_norm.top_n is not None or current_norm.is_why_query):
            return True
        return False

    @staticmethod
    def _has_ambiguous_pronoun(question: str) -> bool:
        q = " " + question.strip().lower() + " "
        return any(p in q for p in _AMBIGUOUS_PRONOUNS)

    @classmethod
    def _llm_rewrite_question(
        cls,
        question: str,
        history: List[Dict[str, str]],
        llm: LLMProvider,
    ) -> Optional[str]:
        recent = history[-6:]
        lines = [
            f"- {t.get('role', 'user')}: {t.get('content', '')}"
            for t in recent
            if t.get("content")
        ]
        if not lines:
            return None
        sys_prompt = (
            "Bạn là bộ viết lại câu truy vấn tài chính cá nhân. "
            "Nhiệm vụ: Viết lại câu hỏi nối tiếp thành 1 câu hỏi độc lập, đầy đủ thời gian và đối tượng "
            "dựa trên lịch sử hội thoại. Chỉ trả về đúng 1 câu hỏi đã viết lại, không giải thích."
        )
        user_prompt = (
            "LỊCH SỬ HỘI THOẠI:\n"
            + "\n".join(lines)
            + f"\n\nCÂU HỎI NỐI TIẾP: {question}\n\nCÂU HỎI ĐỘC LẬP:"
        )
        try:
            rewritten = llm.generate(user_prompt, sys_prompt)
            cleaned = re.sub(r"\s+", " ", (rewritten or "").strip()).strip("\"'")
            if cleaned and 4 <= len(cleaned) <= 280:
                return cleaned
        except ProviderError as exc:
            logger.debug("Non-fatal LLM rewrite error; falling back to deterministic carry-over: %s", exc)
        except Exception as exc:
            logger.debug("Unexpected LLM rewrite failure; falling back to deterministic carry-over: %s", exc)
        return None

    @classmethod
    def rewrite_and_normalize(
        cls,
        question: str,
        normalizer: VietnameseNormalizer,
        history: Optional[List[Dict[str, str]]] = None,
        llm: Optional[LLMProvider] = None,
    ) -> NormalizedQuery:
        """
        Normalizes `question`, applying multi-turn deterministic carry-over (and optional
        LLM query rewrite for live models when ambiguous pronouns appear).
        """
        current = normalizer.normalize(question)
        user_turns = cls._extract_user_turns(history)
        if not user_turns or not cls.is_follow_up(question, current, history):
            return current

        # Replay prior user turns chronologically (last 4 user turns) so chained follow-ups
        # (Turn 1 -> Turn 2 -> Turn 3) accumulate state accurately!
        prior_norms: List[NormalizedQuery] = []
        recent_user_turns = user_turns[-4:]
        for prev_q in recent_user_turns:
            prev_n = normalizer.normalize(prev_q)
            if prior_norms:
                prev_n = cls._apply_carryover(prev_q, prev_n, prior_norms)
            prior_norms.append(prev_n)

        # Optional hybrid LLM rewrite ONLY when using a real LLM and query has ambiguous pronouns
        if (
            llm is not None
            and not isinstance(llm, MockLLMProvider)
            and history
            and cls._has_ambiguous_pronoun(question)
        ):
            llm_rewritten = cls._llm_rewrite_question(question, history, llm)
            if llm_rewritten:
                llm_norm = normalizer.normalize(llm_rewritten)
                # Keep original_query verbatim, record rewritten_query, and preserve deterministic filters
                llm_norm.original_query = question
                llm_norm.rewritten_query = llm_rewritten
                if current.top_n is not None and llm_norm.top_n is None:
                    llm_norm.top_n = current.top_n
                if current.min_amount is not None and llm_norm.min_amount is None:
                    llm_norm.min_amount = current.min_amount
                if current.max_amount is not None and llm_norm.max_amount is None:
                    llm_norm.max_amount = current.max_amount
                if current.day_type is not None and llm_norm.day_type is None:
                    llm_norm.day_type = current.day_type
                # Still apply deterministic carry-over as safety net if LLM dropped temporal scope/entities
                return cls._apply_carryover(question, llm_norm, prior_norms, preserve_rewritten=True)

        return cls._apply_carryover(question, current, prior_norms)

    @classmethod
    def _apply_carryover(
        cls,
        question: str,
        current: NormalizedQuery,
        prior_norms: List[NormalizedQuery],
        preserve_rewritten: bool = False,
    ) -> NormalizedQuery:
        if not prior_norms:
            return current

        # Find most recent explicit temporal scope, falling back to latest turn's scope
        carried_scopes: Optional[List[TemporalScope]] = None
        for pn in reversed(prior_norms):
            if pn.has_explicit_temporal_scope and pn.temporal_scopes:
                carried_scopes = list(pn.temporal_scopes)
                break
        if carried_scopes is None and prior_norms[-1].temporal_scopes:
            carried_scopes = list(prior_norms[-1].temporal_scopes)

        # Find most recent entity context (keywords, concepts, categories, exclusions, or type filters)
        latest_entity_turn: Optional[NormalizedQuery] = None
        for pn in reversed(prior_norms):
            if (
                pn.search_keywords
                or pn.semantic_concepts
                or pn.target_categories
                or pn.excluded_categories
                or pn.excluded_keywords
                or pn.weekdays
                or pn.transaction_type is not None
            ):
                latest_entity_turn = pn
                break

        has_current_entities = bool(
            current.search_keywords or current.semantic_concepts or current.target_categories
        )
        had_explicit_scope = current.has_explicit_temporal_scope
        is_drilldown = cls._is_drilldown(question, current)

        carried_parts: List[str] = []

        # 1. Temporal carry-over if current turn did not explicitly state a time range
        if not current.has_explicit_temporal_scope and carried_scopes:
            if current.is_comparative and len(carried_scopes) == 1:
                # e.g. Turn 1: "Tháng 4/2026 chi Shopee?", Turn 2: "So với tháng trước?"
                # Keep current comparative scopes if they already have 2 periods, else prepend carried
                if len(current.temporal_scopes) < 2:
                    current.temporal_scopes = list(carried_scopes)
            elif not current.is_comparative and len(carried_scopes) > 1:
                current.temporal_scopes = list(carried_scopes[:1])
            else:
                current.temporal_scopes = list(carried_scopes)
            current.has_explicit_temporal_scope = True
            carried_parts.append(current.temporal_scopes[0].label)

        # 1b. Advisor intent carry-over for follow-ups lacking explicit entity/drilldown cues
        if (
            current.advisor_intent is None
            and not current.is_comparative
            and current.top_n is None
            and not has_current_entities
            and not is_drilldown
        ):
            for pn in reversed(prior_norms):
                if pn.advisor_intent in ("goal", "what_if", "forecast", "leak"):
                    current.advisor_intent = pn.advisor_intent
                    if current.intent == "semantic_search":
                        current.intent = "general_advice"
                    break

        # 2. Entity / category carry-over:
        #    - In drill-down mode ("trong đó", "5 đơn đắt nhất", "chi tiết"), inherit previous entities if none newly named.
        #    - In switch-period mode ("Còn tháng trước thì sao?"), current has explicit scope & NO new entities -> inherit previous entities!
        should_inherit_entities = (
            latest_entity_turn is not None
            and not has_current_entities
            and (is_drilldown or had_explicit_scope)
            and not (current.advisor_intent in ("goal", "forecast") and not is_drilldown)
        )
        if should_inherit_entities and latest_entity_turn is not None:
            if latest_entity_turn.search_keywords:
                current.search_keywords = list(latest_entity_turn.search_keywords)
                carried_parts.append("từ khóa: " + ", ".join(current.search_keywords))
            if latest_entity_turn.semantic_concepts:
                current.semantic_concepts = list(latest_entity_turn.semantic_concepts)
            if latest_entity_turn.target_categories:
                current.target_categories = list(latest_entity_turn.target_categories)
                if not current.search_keywords:
                    carried_parts.append("danh mục: " + ", ".join(current.target_categories))
            if latest_entity_turn.use_keyword_filter:
                current.use_keyword_filter = True
            if current.min_amount is None and latest_entity_turn.min_amount is not None:
                current.min_amount = latest_entity_turn.min_amount
            if current.max_amount is None and latest_entity_turn.max_amount is not None:
                current.max_amount = latest_entity_turn.max_amount
            if current.day_type is None and latest_entity_turn.day_type is not None:
                current.day_type = latest_entity_turn.day_type
            if not current.excluded_categories and latest_entity_turn.excluded_categories:
                current.excluded_categories = list(latest_entity_turn.excluded_categories)
            if not current.excluded_keywords and latest_entity_turn.excluded_keywords:
                current.excluded_keywords = list(latest_entity_turn.excluded_keywords)
            if not current.weekdays and latest_entity_turn.weekdays:
                current.weekdays = list(latest_entity_turn.weekdays)
            if current.transaction_type is None and latest_entity_turn.transaction_type is not None:
                current.transaction_type = latest_entity_turn.transaction_type
                current.include_all_types = latest_entity_turn.include_all_types

        if carried_parts and not (preserve_rewritten and current.rewritten_query):
            current.rewritten_query = f"{question.strip()} [{' | '.join(carried_parts)}]"

        return current
