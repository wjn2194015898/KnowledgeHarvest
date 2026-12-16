"""30 秒上手指南与“今日温故知新”弹窗。"""

from __future__ import annotations

import html
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ui.theme import get_palette


class _GuideStep(QFrame):
    def __init__(self, number: int, title: str, body: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("GuideStep")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(14)
        badge = QLabel(str(number))
        badge.setObjectName("GuideBadge")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(36, 36)
        layout.addWidget(badge, 0, Qt.AlignTop)
        text_box = QVBoxLayout()
        text_box.setSpacing(4)
        heading = QLabel(title)
        heading.setObjectName("GuideStepTitle")
        content = QLabel(body)
        content.setObjectName("GuideStepBody")
        content.setWordWrap(True)
        text_box.addWidget(heading)
        text_box.addWidget(content)
        layout.addLayout(text_box, 1)


class GuideDialog(QDialog):
    def __init__(self, dark: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.dark = dark
        self.setWindowTitle("30秒快速上手指南")
        self.setModal(True)
        self.resize(720, 680)
        self.setMinimumSize(640, 560)
        self._build_ui()
        self._apply_style()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(14)

        eyebrow = QLabel("30 秒快速上手")
        eyebrow.setObjectName("GuideEyebrow")
        title = QLabel("把读过的东西，慢慢变成自己的知识")
        title.setObjectName("GuideTitle")
        title.setWordWrap(True)
        subtitle = QLabel("不用先学任何设置。只做下面这几件事，就已经开始积累了。")
        subtitle.setObjectName("GuideSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(eyebrow)
        root.addWidget(title)
        root.addWidget(subtitle)

        scroll = QScrollArea()
        scroll.setObjectName("GuideScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        host.setObjectName("GuideHost")
        steps_layout = QVBoxLayout(host)
        steps_layout.setContentsMargins(0, 2, 4, 2)
        steps_layout.setSpacing(10)
        steps = [
            (
                "粘贴链接，点“立即收藏”",
                "把文章、博客或论文的网页链接放进最上方的大输入框。软件会自动去掉广告和侧边栏，只留下正文；遇到无法自动读取的页面，可以点旁边的“粘贴全文入库”。",
            ),
            (
                "从晨间 30 分钟清单开始",
                "左栏顶部的“今日晨间 30 分钟清单”会每天自动排好 4 篇内容。读完点“吸收完毕”，顶部能量条会按文章长短累计今天的专注时间。",
            ),
            (
                "边读边写下自己的理解",
                "右下方有一个“我的思考笔记”区域。哪怕只写一两句话也没关系，它会自动保存。",
            ),
            (
                "看看“历史相关笔记推荐”",
                "软件会从你的旧收藏里找出最相关的几篇。点一下，就能把新想法和旧知识放在一起对照。",
            ),
            (
                "每天点一次“温故知新”",
                "左栏和“知识复利”菜单里都有这个入口。每次会随机带来一篇值得重看的旧收藏。",
            ),
            (
                "想找东西时按 Ctrl + K",
                "标题、正文和你的思考笔记都能一起搜索。也可以随时把文章导出成带标签的笔记文件。",
            ),
        ]
        for index, (heading, body) in enumerate(steps, start=1):
            steps_layout.addWidget(_GuideStep(index, heading, body))
        steps_layout.addStretch(1)
        scroll.setWidget(host)
        root.addWidget(scroll, 1)

        footer = QHBoxLayout()
        tip = QLabel("你的内容都保存在这台电脑上。")
        tip.setObjectName("GuideSubtitle")
        footer.addWidget(tip, 1)
        start = QPushButton("知道了，开始使用")
        start.setObjectName("GuidePrimary")
        start.setCursor(Qt.PointingHandCursor)
        start.setMinimumSize(150, 44)
        start.clicked.connect(self.accept)
        footer.addWidget(start)
        root.addLayout(footer)

    def _apply_style(self) -> None:
        palette = get_palette(self.dark)
        bg, card, border = palette.canvas, palette.card, palette.border
        text, muted, accent, soft = palette.text, palette.muted, palette.accent, palette.accent_soft
        self.setStyleSheet(
            f"""
            QDialog {{ background: {bg}; color: {text}; }}
            #GuideEyebrow {{ color: {accent}; font-size: 12px; font-weight: 700; letter-spacing: 1px; }}
            #GuideTitle {{ color: {text}; font-size: 24px; font-weight: 750; }}
            #GuideSubtitle {{ color: {muted}; font-size: 13px; }}
            #GuideScroll, #GuideHost {{ background: transparent; border: none; }}
            #GuideStep {{ background: {card}; border: 1px solid {border}; border-radius: 14px; }}
            #GuideBadge {{ color: {accent}; background: {soft}; border-radius: 18px; font-size: 15px; font-weight: 700; }}
            #GuideStepTitle {{ color: {text}; font-size: 15px; font-weight: 650; }}
            #GuideStepBody {{ color: {muted}; font-size: 13px; }}
            #GuidePrimary {{
                color: white; background: {accent}; border: none; border-radius: 11px;
                padding: 0 20px; font-size: 14px; font-weight: 650;
            }}
            #GuidePrimary:hover {{ background: {palette.accent_hover}; }}
            QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
            QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 28px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            """
        )


class ReviewDialog(QDialog):
    """Small, calm reminder showing one old article for review."""

    def __init__(self, article: dict, dark: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.article = article
        self.dark = dark
        self.setWindowTitle("今日温故知新")
        self.setModal(True)
        self.resize(700, 530)
        self.setMinimumSize(600, 450)
        self._build_ui()
        self._apply_style()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(13)

        eyebrow = QLabel("今日 · 温故知新")
        eyebrow.setObjectName("ReviewEyebrow")
        title = QLabel(self.article.get("title") or "未命名文章")
        title.setObjectName("ReviewTitle")
        title.setWordWrap(True)
        meta_parts = [
            self.article.get("source") or "未注明来源",
            str(self.article.get("collected_at") or "")[:10],
        ]
        if self.article.get("is_starred"):
            meta_parts.append("重点收藏")
        if self.article.get("is_read"):
            meta_parts.append("之前已读")
        meta = QLabel("　·　".join(meta_parts))
        meta.setObjectName("ReviewMeta")
        root.addWidget(eyebrow)
        root.addWidget(title)
        root.addWidget(meta)

        excerpt_card = QFrame()
        excerpt_card.setObjectName("ReviewCard")
        excerpt_layout = QVBoxLayout(excerpt_card)
        excerpt_layout.setContentsMargins(18, 16, 18, 16)
        excerpt_layout.setSpacing(8)
        label = QLabel("先凭记忆想一想，再看一眼文章开头")
        label.setObjectName("ReviewLabel")
        excerpt_text = re.sub(r"\s+", " ", self.article.get("content") or "").strip()
        excerpt = QLabel(excerpt_text[:300] + ("…" if len(excerpt_text) > 300 else ""))
        excerpt.setObjectName("ReviewExcerpt")
        excerpt.setWordWrap(True)
        excerpt.setTextInteractionFlags(Qt.TextSelectableByMouse)
        excerpt_layout.addWidget(label)
        excerpt_layout.addWidget(excerpt)
        root.addWidget(excerpt_card)

        notes = (self.article.get("notes") or "").strip()
        if notes:
            notes_card = QFrame()
            notes_card.setObjectName("ReviewNotesCard")
            notes_layout = QVBoxLayout(notes_card)
            notes_layout.setContentsMargins(18, 14, 18, 14)
            notes_layout.setSpacing(7)
            notes_label = QLabel("你当时写下的思考")
            notes_label.setObjectName("ReviewLabel")
            notes_text = QLabel(notes[:420] + ("…" if len(notes) > 420 else ""))
            notes_text.setObjectName("ReviewNotes")
            notes_text.setWordWrap(True)
            notes_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            notes_layout.addWidget(notes_label)
            notes_layout.addWidget(notes_text)
            root.addWidget(notes_card)
        else:
            prompt = QLabel("这篇还没有写下思考笔记。重读之后，也许会有新的理解。")
            prompt.setObjectName("ReviewEmptyNote")
            prompt.setWordWrap(True)
            root.addWidget(prompt)
        root.addStretch(1)

        footer = QHBoxLayout()
        later = QPushButton("今天先不看")
        later.setObjectName("ReviewSecondary")
        later.setCursor(Qt.PointingHandCursor)
        later.setMinimumSize(112, 42)
        later.clicked.connect(self.reject)
        open_button = QPushButton("打开这篇，读一读")
        open_button.setObjectName("ReviewPrimary")
        open_button.setCursor(Qt.PointingHandCursor)
        open_button.setMinimumSize(166, 42)
        open_button.clicked.connect(self.accept)
        footer.addStretch(1)
        footer.addWidget(later)
        footer.addWidget(open_button)
        root.addLayout(footer)

    def _apply_style(self) -> None:
        palette = get_palette(self.dark)
        bg, card, border = palette.canvas, palette.card, palette.border
        text, muted, accent, soft = palette.text, palette.muted, palette.accent, palette.accent_soft
        notes_bg = palette.notes_bg
        self.setStyleSheet(
            f"""
            QDialog {{ background: {bg}; color: {text}; }}
            #ReviewEyebrow {{ color: {accent}; font-size: 12px; font-weight: 700; letter-spacing: 1px; }}
            #ReviewTitle {{ color: {text}; font-size: 23px; font-weight: 750; }}
            #ReviewMeta {{ color: {muted}; font-size: 12px; }}
            #ReviewCard {{ background: {card}; border: 1px solid {border}; border-radius: 15px; }}
            #ReviewNotesCard {{ background: {notes_bg}; border: 1px solid {border}; border-radius: 15px; }}
            #ReviewLabel {{ color: {accent}; font-size: 12px; font-weight: 650; }}
            #ReviewExcerpt {{ color: {text}; font-size: 15px; line-height: 1.5; }}
            #ReviewNotes {{ color: {text}; font-size: 14px; }}
            #ReviewEmptyNote {{ color: {muted}; font-size: 13px; padding: 8px 2px; }}
            #ReviewSecondary {{
                color: {text}; background: {card}; border: 1px solid {border};
                border-radius: 10px; padding: 0 18px; font-size: 14px;
            }}
            #ReviewSecondary:hover {{ background: {soft}; }}
            #ReviewPrimary {{
                color: white; background: {accent}; border: none; border-radius: 10px;
                padding: 0 20px; font-size: 14px; font-weight: 650;
            }}
            #ReviewPrimary:hover {{ background: {palette.accent_hover}; }}
            """
        )
