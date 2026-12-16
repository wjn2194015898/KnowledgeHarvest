"""晨间 30 分钟简报引擎。

分配规则：
1. 从“脑力热身、英文语感、灵感美学”各选 1 篇未读短文；
2. 优先选择预计阅读时长 5~10 分钟的内容；
3. 搭配 1 篇带笔记、已读或重点标记的历史收藏“温故知新”；
4. 在候选组合中寻找总时长最接近 30 分钟的一组，并按天持久化。
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Mapping, Sequence
from contextlib import closing
from datetime import datetime
from typing import Any

from core.database import Database, estimate_reading_minutes, reading_metrics


MORNING_CATEGORIES: tuple[str, ...] = ("脑力热身", "英文语感", "灵感美学")
REVIEW_ROLE = "温故知新"
TARGET_MINUTES = 30.0
SHORT_MIN_MINUTES = 5.0
SHORT_MAX_MINUTES = 10.0

CATEGORY_ALIASES = {
    "脑力热身": "脑力热身",
    "硬核思维": "脑力热身",
    "计算机": "脑力热身",
    "游戏工程": "脑力热身",
    "英文语感": "英文语感",
    "英文短文": "英文语感",
    "前沿科技": "英文语感",
    "灵感美学": "灵感美学",
    "视觉叙事": "灵感美学",
    "创作美学": "灵感美学",
}

TECHNICAL_KEYWORDS = (
    "底层", "计算机", "系统", "内核", "内存", "并发", "编译", "算法", "架构",
    "游戏工程", "游戏开发", "引擎", "渲染", "图形学", "编程", "代码", "开发",
    "python", "rust", "c++", "linux", "数据库", "网络协议", "性能", "工程",
    "模型", "人工智能", "推理", "芯片", "开源", "框架",
)
VISUAL_KEYWORDS = (
    "视觉", "叙事", "摄影", "光影", "镜头", "构图", "电影", "设计", "美学",
    "创作", "灵感", "艺术", "绘画", "色彩", "文学", "写作", "建筑", "游戏美术",
    "故事", "留白", "审美", "影像",
)


def _day_key(day: str | None = None) -> str:
    return day or datetime.now().astimezone().date().isoformat()


def _normalized_map(source_categories: Mapping[str, str] | None) -> dict[str, str]:
    if not source_categories:
        return {}
    return {
        str(key).strip().casefold(): str(value).strip()
        for key, value in source_categories.items()
        if str(key).strip() and str(value).strip() in MORNING_CATEGORIES
    }


def _duration_penalty(minutes: float) -> float:
    if minutes < SHORT_MIN_MINUTES:
        return SHORT_MIN_MINUTES - minutes
    if minutes > SHORT_MAX_MINUTES:
        return minutes - SHORT_MAX_MINUTES
    return 0.0


class BriefingEngine:
    def __init__(self, database: Database):
        self.db = database

    # ------------------------------------------------------------------
    # Article classification
    # ------------------------------------------------------------------
    @staticmethod
    def classify_article(
        article: dict[str, Any],
        source_categories: Mapping[str, str] | None = None,
    ) -> str:
        """Return one of the three morning categories for an article."""

        for tag in article.get("tags") or []:
            mapped = CATEGORY_ALIASES.get(str(tag).strip())
            if mapped:
                return mapped

        source_map = _normalized_map(source_categories)
        source = str(article.get("source") or "").strip().casefold()
        if source in source_map:
            return source_map[source]

        title_and_tags = " ".join(
            [str(article.get("title") or ""), " ".join(article.get("tags") or [])]
        ).lower()
        full_text = f"{title_and_tags} {str(article.get('content') or '')[:6000].lower()}"
        metrics = reading_metrics(f"{article.get('title') or ''} {article.get('content') or ''}")
        english = int(metrics["english_words"])
        chinese = int(metrics["chinese_characters"])
        english_ratio = english / max(1, english + chinese)
        if english >= 80 and english_ratio >= 0.55:
            return "英文语感"

        visual_score = sum(full_text.count(word) for word in VISUAL_KEYWORDS) + 2 * sum(
            title_and_tags.count(word) for word in VISUAL_KEYWORDS
        )
        technical_score = sum(full_text.count(word) for word in TECHNICAL_KEYWORDS) + 2 * sum(
            title_and_tags.count(word) for word in TECHNICAL_KEYWORDS
        )
        if visual_score > technical_score and visual_score > 0:
            return "灵感美学"
        # Unclassified Chinese reading is treated as brain warm-up by default.
        return "脑力热身"

    @staticmethod
    def _explicit_category(article: dict[str, Any]) -> bool:
        return any(
            CATEGORY_ALIASES.get(str(tag).strip()) in MORNING_CATEGORIES
            for tag in (article.get("tags") or [])
        )

    # ------------------------------------------------------------------
    # Candidate selection
    # ------------------------------------------------------------------
    def _select_review_article(
        self,
        articles: Sequence[dict[str, Any]],
        avoid_ids: set[int] | None = None,
    ) -> dict[str, Any] | None:
        historical = [
            article
            for article in articles
            if str(article.get("notes") or "").strip()
            or article.get("is_read")
            or article.get("is_starred")
        ]
        if not historical:
            return None
        avoid = avoid_ids or set()
        preferred = [article for article in historical if int(article["id"]) not in avoid]
        pool = preferred or historical

        def review_key(article: dict[str, Any]) -> tuple[Any, ...]:
            return (
                0 if str(article.get("notes") or "").strip() else 1,
                0 if article.get("is_read") else 1,
                0 if article.get("is_starred") else 1,
                str(article.get("collected_at") or ""),
                int(article["id"]),
            )

        return sorted(pool, key=review_key)[0]

    def _candidate_pool(
        self,
        category: str,
        articles: Sequence[dict[str, Any]],
        excluded_ids: set[int],
        source_categories: Mapping[str, str] | None,
        day_key: str,
    ) -> list[dict[str, Any]]:
        matching: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        for article in articles:
            article_id = int(article["id"])
            if article_id in excluded_ids:
                continue
            # Day-clean rule: category shorts must be fresh today AND unread.
            # Yesterday's unfinished items stay quietly in the library and are
            # never pulled onto today's morning front page.
            if str(article.get("collected_at") or "")[:10] != day_key:
                continue
            if article.get("is_read"):
                continue
            if self.classify_article(article, source_categories) != category:
                continue
            minutes = estimate_reading_minutes(article.get("content") or "")
            penalty = _duration_penalty(minutes)
            explicit = self._explicit_category(article)
            # Prefer strict 5-10 minute pieces, explicit category, and a central ~9 minute length.
            rank = (
                1 if penalty > 0 else 0,
                penalty,
                0 if explicit else 1,
                abs(minutes - 9.0),
                0 if article.get("is_starred") else 1,
                -int(article["id"]),
            )
            matching.append((rank, article))
        matching.sort(key=lambda item: item[0])
        return [article for _, article in matching[:12]]

    def choose_articles(
        self,
        articles: Sequence[dict[str, Any]],
        source_categories: Mapping[str, str] | None = None,
        day: str | None = None,
        previously_scheduled: set[int] | None = None,
    ) -> list[dict[str, Any]]:
        """Choose 3 category shorts plus 1 historical review, targeting 30 minutes."""

        all_articles = list(articles)
        if not all_articles:
            return []
        day_key = _day_key(day)
        prior_ids = set(previously_scheduled or set())
        review_article = self._select_review_article(all_articles, avoid_ids=prior_ids)
        review_minutes = (
            estimate_reading_minutes(review_article.get("content") or "")
            if review_article
            else 0.0
        )
        review_id = int(review_article["id"]) if review_article else None
        categories = list(MORNING_CATEGORIES)
        excluded = set(prior_ids)
        if review_id is not None:
            excluded.add(review_id)
        pools: list[list[dict[str, Any]]] = []
        used_categories: list[str] = []
        for category in categories:
            pool = self._candidate_pool(
                category,
                all_articles,
                excluded,
                source_categories,
                day_key,
            )
            if pool:
                pools.append(pool)
                used_categories.append(category)
            # Do not backfill a missing category with yesterday's unfinished
            # articles. A lighter plan is better than manufactured debt.

        chosen_triplet: tuple[dict[str, Any], ...] | None = None
        if pools:
            best_score: tuple[Any, ...] | None = None
            for combo in itertools.product(*pools):
                combo_ids = [int(article["id"]) for article in combo]
                if len(set(combo_ids)) != len(combo_ids):
                    continue
                durations = [estimate_reading_minutes(article.get("content") or "") for article in combo]
                total = review_minutes + sum(durations)
                duration_penalty = sum(_duration_penalty(minutes) for minutes in durations)
                read_count = sum(1 for article in combo if article.get("is_read"))
                quality_bonus = sum(
                    (1 if article.get("is_starred") else 0)
                    + (1 if str(article.get("notes") or "").strip() else 0)
                    for article in combo
                )
                score = (
                    read_count,
                    duration_penalty,
                    round(abs(TARGET_MINUTES - total), 3),
                    -quality_bonus,
                    -sum(int(article["id"]) for article in combo),
                )
                if best_score is None or score < best_score:
                    best_score = score
                    chosen_triplet = combo

        result: list[dict[str, Any]] = []
        if chosen_triplet:
            for category, article in zip(used_categories, chosen_triplet):
                result.append(
                    {
                        "role": category,
                        "is_review": False,
                        "planned_minutes": estimate_reading_minutes(article.get("content") or ""),
                        "article": article,
                    }
                )
        if review_article:
            result.append(
                {
                    "role": REVIEW_ROLE,
                    "is_review": True,
                    "planned_minutes": review_minutes,
                    "article": review_article,
                }
            )
        return result

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------
    def _load_plan(self, day_key: str) -> list[dict[str, Any]]:
        with closing(self.db.connect()) as connection:
            rows = connection.execute(
                """
                SELECT article_id, slot, role, planned_minutes, is_review
                FROM morning_plans
                WHERE day = ?
                ORDER BY slot
                """,
                (day_key,),
            ).fetchall()
        plan: list[dict[str, Any]] = []
        for row in rows:
            article = self.db.get_article(int(row["article_id"]))
            if not article:
                continue
            article.update(
                {
                    "slot": int(row["slot"]),
                    "role": row["role"],
                    "planned_minutes": round(float(row["planned_minutes"] or 0), 1),
                    "is_review": bool(row["is_review"]),
                }
            )
            plan.append(article)
        return plan

    def get_or_create_plan(
        self,
        day: str | None = None,
        source_categories: Mapping[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        day_key = _day_key(day)
        article_count = int(self.db.execute_scalar("SELECT COUNT(*) FROM articles") or 0)
        if article_count == 0:
            return []
        existing = self._load_plan(day_key)
        valid_roles = (*MORNING_CATEGORIES, REVIEW_ROLE)
        if existing and all(item["role"] in valid_roles for item in existing):
            return existing

        articles = self.db.list_articles("all", limit=100000)
        with closing(self.db.connect()) as connection:
            previously_scheduled = {
                int(row["article_id"])
                for row in connection.execute(
                    "SELECT DISTINCT article_id FROM morning_plans WHERE day < ?",
                    (day_key,),
                ).fetchall()
            }
        selected = self.choose_articles(
            articles,
            source_categories,
            day=day_key,
            previously_scheduled=previously_scheduled,
        )
        # If fallback produced fewer category groups, keep roles aligned with what was selected.
        with closing(self.db.connect()) as connection:
            connection.execute("DELETE FROM morning_plans WHERE day = ?", (day_key,))
            for slot, item in enumerate(selected):
                article = item["article"]
                connection.execute(
                    """
                    INSERT INTO morning_plans(day, article_id, slot, role, planned_minutes, is_review)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        day_key,
                        int(article["id"]),
                        slot,
                        item["role"],
                        round(float(item["planned_minutes"]), 1),
                        int(bool(item["is_review"])),
                    ),
                )
            connection.commit()
        return self._load_plan(day_key)

    def reset_plan(self, day: str | None = None) -> None:
        """Allow today's plan to pick up newly collected fresh material."""

        day_key = _day_key(day)
        with closing(self.db.connect()) as connection:
            connection.execute("DELETE FROM morning_plans WHERE day = ?", (day_key,))
            connection.commit()

    def plan_summary(self, plan: Sequence[dict[str, Any]]) -> dict[str, Any]:
        return {
            "count": len(plan),
            "total_minutes": round(
                sum(float(item.get("planned_minutes") or 0) for item in plan), 1
            ),
            "categories": [item.get("role") for item in plan],
            "completed": sum(
                1
                for item in plan
                if int(item["id"]) in self.db.daily_energy_article_ids()
            ),
        }
