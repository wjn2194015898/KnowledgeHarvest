"""知识复利引擎：关键词画像、相关旧笔记、随机复习与 Markdown 导出。"""

from __future__ import annotations

import json
import logging
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.database import Database


LOGGER = logging.getLogger(__name__)


CHINESE_STOPWORDS = {
    "一个",
    "一种",
    "一些",
    "一样",
    "不是",
    "不能",
    "不可",
    "不过",
    "不会",
    "不要",
    "为了",
    "为什么",
    "他们",
    "你的",
    "你们",
    "例如",
    "其实",
    "其中",
    "只是",
    "可以",
    "可能",
    "因为",
    "因此",
    "如果",
    "它们",
    "对于",
    "就是",
    "已经",
    "怎么",
    "或者",
    "所以",
    "所有",
    "我们",
    "我的",
    "或者",
    "时候",
    "是否",
    "更加",
    "最好",
    "有时",
    "没有",
    "然后",
    "现在",
    "真正",
    "知识",
    "这个",
    "这些",
    "这么",
    "这样",
    "这种",
    "还是",
    "这样",
    "通过",
    "非常",
    "需要",
    "首先",
    "其次",
    "最后",
    "以及",
    "之后",
    "之前",
    "起来",
    "出来",
    "下来",
    "东西",
    "很多",
    "许多",
    "自己",
    "别人",
    "一次",
    "每一",
    "每一步",
    "不同",
    "不会",
    "不要",
    "不会",
    "文章",
    "内容",
    "问题",
    "方法",
    "过程",
    "方式",
    "时候",
    "地方",
    "方面",
    "情况",
    "东西",
    "变成",
    "不会",
    "还有",
    "以及",
    "而是",
    "并不",
    "不会",
    "一篇",
    "读到",
    "读完",
    "读完",
    "花点",
    "不妨",
    "看似",
    "看似",
    "真正",
    "通常",
    "往往",
    "其实",
    "简单",
    "容易",
    "更好",
    "更有效",
}


ENGLISH_STOPWORDS = {
    "about",
    "after",
    "again",
    "against",
    "also",
    "among",
    "and",
    "are",
    "because",
    "been",
    "before",
    "being",
    "between",
    "both",
    "but",
    "can",
    "could",
    "did",
    "does",
    "doing",
    "down",
    "each",
    "for",
    "from",
    "had",
    "has",
    "have",
    "here",
    "how",
    "into",
    "its",
    "just",
    "more",
    "most",
    "not",
    "now",
    "off",
    "once",
    "only",
    "other",
    "our",
    "out",
    "over",
    "own",
    "same",
    "should",
    "some",
    "such",
    "than",
    "that",
    "the",
    "their",
    "them",
    "then",
    "there",
    "these",
    "they",
    "this",
    "those",
    "through",
    "too",
    "under",
    "very",
    "was",
    "were",
    "what",
    "when",
    "where",
    "which",
    "while",
    "who",
    "why",
    "will",
    "with",
    "would",
    "you",
    "your",
}


@dataclass(slots=True)
class RelatedArticle:
    article: dict[str, Any]
    score: float
    shared_keywords: list[str]


def extract_keywords(text: str, limit: int = 80) -> Counter[str]:
    """Extract lightweight language-agnostic keywords without a large model."""

    lowered = (text or "").lower()
    counts: Counter[str] = Counter()
    english_words = re.findall(r"[a-z][a-z0-9_+-]{1,}", lowered)
    for word in english_words:
        if word not in ENGLISH_STOPWORDS and len(word) >= 2:
            counts[word] += 1

    for run in re.findall(r"[\u3400-\u9fff]+", lowered):
        if len(run) == 1:
            continue
        for size, weight in ((2, 1.0), (3, 1.25)):
            for index in range(max(0, len(run) - size + 1)):
                token = run[index : index + size]
                if token in CHINESE_STOPWORDS:
                    continue
                if any(ch in "的了吗呢吧啊着过是在和与及或也就都而把被让给对从到向于为以之其这那哪" for ch in (token[0], token[-1])):
                    continue
                if size == 3 and token[:2] in CHINESE_STOPWORDS:
                    continue
                counts[token] += weight
    return Counter(dict(counts.most_common(limit)))


def _article_keywords(article: dict[str, Any]) -> Counter[str]:
    weighted: Counter[str] = Counter()

    def add(source: Counter[str], multiplier: float) -> None:
        for word, score in source.items():
            weighted[word] += score * multiplier

    add(extract_keywords(article.get("title", ""), limit=28), 3.6)
    add(extract_keywords(" ".join(article.get("tags", [])), limit=20), 4.5)
    add(extract_keywords(article.get("notes", ""), limit=60), 2.3)
    body = article.get("content", "")
    # The opening usually states the main idea; give it a modest extra weight.
    add(extract_keywords(body[:2400], limit=75), 1.0)
    return weighted


class CompoundEngine:
    def __init__(self, database: Database):
        self.db = database

    def related_articles(self, article_id: int, limit: int = 3) -> list[RelatedArticle]:
        current = self.db.get_article(int(article_id))
        if not current:
            return []
        current_keywords = _article_keywords(current)
        if not current_keywords:
            return []
        current_norm = math.sqrt(sum(value * value for value in current_keywords.values())) or 1.0

        scored: list[RelatedArticle] = []
        for candidate in self.db.keyword_documents():
            candidate_id = int(candidate["id"])
            if candidate_id == int(article_id):
                continue
            candidate_keywords = _article_keywords(candidate)
            if not candidate_keywords:
                continue
            candidate_norm = math.sqrt(sum(value * value for value in candidate_keywords.values())) or 1.0
            shared = set(current_keywords) & set(candidate_keywords)
            if not shared:
                continue
            dot = sum(current_keywords[word] * candidate_keywords[word] for word in shared)
            score = dot / (current_norm * candidate_norm)
            if len(shared) == 1:
                score *= 0.72
            shared_sorted = sorted(
                shared,
                key=lambda word: (
                    min(current_keywords[word], candidate_keywords[word]),
                    len(word),
                ),
                reverse=True,
            )
            current_tags = {tag.casefold(): tag for tag in current.get("tags", [])}
            shared_tags = [
                current_tags[tag.casefold()]
                for tag in candidate.get("tags", [])
                if tag.casefold() in current_tags
            ]
            display_terms = (
                shared_tags
                if shared_tags
                else self._deduplicate_shared_terms(shared_sorted)
            )
            scored.append(
                RelatedArticle(
                    article=candidate,
                    score=round(score, 4),
                    shared_keywords=display_terms[:3],
                )
            )

        scored.sort(key=lambda item: (item.score, item.article["collected_at"]), reverse=True)
        return scored[: max(1, int(limit))]

    @staticmethod
    def _deduplicate_shared_terms(terms: list[str]) -> list[str]:
        selected: list[str] = []
        # Two-character words (and complete English terms) read more naturally
        # than three-character n-grams cut from the middle of a phrase.
        preferred = sorted(terms, key=lambda word: (len(word) != 2, -len(word)))
        for term in preferred:
            if any(term in existing or existing in term for existing in selected):
                continue
            selected.append(term)
        return selected

    def pick_review(self, exclude_id: int | None = None) -> dict[str, Any] | None:
        return self.db.pick_review_article(exclude_id=exclude_id)

    def find_duplicate_groups(self) -> list[dict[str, Any]]:
        return self.db.find_duplicate_groups()

    def remove_duplicates(self, groups: list[dict[str, Any]]) -> int:
        return self.db.remove_duplicates(groups)

    # ------------------------------------------------------------------
    # Markdown export
    # ------------------------------------------------------------------
    @staticmethod
    def _yaml_value(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    def article_to_markdown(self, article: dict[str, Any]) -> str:
        tags = article.get("tags") or []
        lines = [
            "---",
            f"title: {self._yaml_value(article.get('title', ''))}",
            f"source: {self._yaml_value(article.get('source', ''))}",
            f"link: {self._yaml_value(article.get('url', ''))}",
            f"author: {self._yaml_value(article.get('author', ''))}",
            f"published_at: {self._yaml_value(article.get('published_at', ''))}",
            f"collected_at: {self._yaml_value(article.get('collected_at', ''))}",
            f"updated_at: {self._yaml_value(article.get('updated_at', ''))}",
            f"reading_status: {self._yaml_value('已读' if article.get('is_read') else '未读')}",
            f"is_starred: {'true' if article.get('is_starred') else 'false'}",
            f"is_sample: {'true' if article.get('is_sample') else 'false'}",
            f"collection_status: {self._yaml_value('历史资料库' if article.get('is_archived') else '日常书架')}",
        ]
        if tags:
            lines.append("tags:")
            lines.extend(f"  - {self._yaml_value(tag)}" for tag in tags)
        else:
            lines.append("tags: []")
        lines.extend(
            [
                "---",
                "",
                f"# {article.get('title', '未命名文章')}",
                "",
                f"> 来源：{article.get('source') or '未注明'}　·　收藏于 {str(article.get('collected_at', ''))[:10]}",
                "",
                "## 正文",
                "",
                str(article.get("content") or "").strip(),
                "",
                "## 我的思考笔记",
                "",
                str(article.get("notes") or "").strip() or "（还没有写下思考笔记）",
                "",
            ]
        )
        return "\n".join(lines)

    @staticmethod
    def safe_filename(title: str, article_id: int) -> str:
        safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title or "")
        safe = re.sub(r"\s+", " ", safe).strip(" .")
        safe = safe[:72].rstrip(" .") or "未命名文章"
        return f"{safe} - {int(article_id):04d}.md"

    def export_article(self, article_id: int, folder: str | Path) -> Path:
        article = self.db.get_article(int(article_id))
        if not article:
            raise ValueError("Article does not exist")
        directory = Path(folder).expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / self.safe_filename(article["title"], int(article["id"]))
        target.write_text(self.article_to_markdown(article), encoding="utf-8")
        return target

    def export_all(self, folder: str | Path) -> tuple[int, Path, list[str]]:
        directory = Path(folder).expanduser().resolve()
        directory.mkdir(parents=True, exist_ok=True)
        articles = self.db.list_articles("all", limit=100000, include_archived=True)
        exported = 0
        errors: list[str] = []
        for article in articles:
            try:
                target = directory / self.safe_filename(article["title"], int(article["id"]))
                target.write_text(self.article_to_markdown(article), encoding="utf-8")
                exported += 1
            except OSError as error:
                LOGGER.warning("Could not export article %s: %s", article.get("id"), error)
                errors.append(str(article.get("title") or "未命名文章"))
        return exported, directory, errors
