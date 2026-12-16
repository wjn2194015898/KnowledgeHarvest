"""“粘贴全文入库”弹窗：动态网页无法自动提取时的零门槛兜底。"""

from __future__ import annotations

import hashlib
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.database import estimate_reading_minutes
from ui.theme import format_minutes, get_palette


class ManualPasteDialog(QDialog):
    """Collect a title and full article text without loading a browser engine."""

    articleReady = Signal(object)

    def __init__(self, dark: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.dark = dark
        self._payload: dict | None = None
        self.setWindowTitle("粘贴全文入库")
        self.setModal(True)
        self.resize(780, 700)
        self.setMinimumSize(660, 580)
        self._build_ui()
        self._apply_style()
        self._submit_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self._submit_shortcut.activated.connect(self._submit)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 24)
        root.setSpacing(14)

        eyebrow = QLabel("零内存兜底 · 随时可用")
        eyebrow.setObjectName("ManualEyebrow")
        title = QLabel("粘贴全文入库")
        title.setObjectName("ManualTitle")
        subtitle = QLabel(
            "遇到需要登录、加载较慢或暂时无法自动读取的页面，就把网页标题和正文复制到这里。"
            "内容只会保存在你的本地书架中。"
        )
        subtitle.setObjectName("ManualSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(eyebrow)
        root.addWidget(title)
        root.addWidget(subtitle)

        form = QFrame()
        form.setObjectName("ManualForm")
        form_layout = QVBoxLayout(form)
        form_layout.setContentsMargins(22, 20, 22, 20)
        form_layout.setSpacing(10)

        title_label = QLabel("文章标题")
        title_label.setObjectName("ManualLabel")
        self.title_input = QLineEdit()
        self.title_input.setObjectName("ManualTitleInput")
        self.title_input.setPlaceholderText("给这篇文章起一个清楚、容易记住的标题")
        self.title_input.setMaxLength(300)
        self.title_input.setMinimumHeight(46)
        self.title_input.returnPressed.connect(self._focus_body)
        form_layout.addWidget(title_label)
        form_layout.addWidget(self.title_input)

        body_header = QHBoxLayout()
        body_label = QLabel("文章全文")
        body_label.setObjectName("ManualLabel")
        body_tip = QLabel("直接粘贴正文即可，换行和段落会保留")
        body_tip.setObjectName("ManualHint")
        body_header.addWidget(body_label)
        body_header.addStretch(1)
        body_header.addWidget(body_tip)
        form_layout.addLayout(body_header)

        self.body_input = QPlainTextEdit()
        self.body_input.setObjectName("ManualBodyInput")
        self.body_input.setPlaceholderText(
            "把网页正文完整粘贴到这里……\n\n小提示：不需要保留导航、广告和“推荐阅读”等无关内容。"
        )
        self.body_input.setMinimumHeight(290)
        self.body_input.setTabChangesFocus(True)
        self.body_input.textChanged.connect(self._update_metrics)
        form_layout.addWidget(self.body_input, 1)

        self.error_label = QLabel("")
        self.error_label.setObjectName("ManualError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        form_layout.addWidget(self.error_label)
        root.addWidget(form, 1)

        footer = QHBoxLayout()
        self.metrics_label = QLabel("还没有粘贴正文")
        self.metrics_label.setObjectName("ManualMetrics")
        footer.addWidget(self.metrics_label, 1)
        cancel = QPushButton("取消")
        cancel.setObjectName("ManualCancel")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.setMinimumSize(96, 44)
        cancel.clicked.connect(self.reject)
        save = QPushButton("存入书架")
        save.setObjectName("ManualPrimary")
        save.setCursor(Qt.PointingHandCursor)
        save.setMinimumSize(132, 44)
        save.clicked.connect(self._submit)
        footer.addWidget(cancel)
        footer.addWidget(save)
        root.addLayout(footer)

    def _apply_style(self) -> None:
        p = get_palette(self.dark)
        self.setStyleSheet(
            f"""
            QDialog {{ background: {p.canvas}; color: {p.text}; }}
            QWidget {{ font-family: "Microsoft YaHei UI", "Segoe UI"; }}
            #ManualEyebrow {{
                color: {p.accent}; font-size: 11px; font-weight: 750; letter-spacing: 1px;
            }}
            #ManualTitle {{
                color: {p.text}; font-family: "Georgia", "Microsoft YaHei UI";
                font-size: 25px; font-weight: 750;
            }}
            #ManualSubtitle {{ color: {p.muted}; font-size: 13px; }}
            #ManualForm {{
                background: {p.card}; border: 1px solid {p.border}; border-radius: 14px;
            }}
            #ManualLabel {{ color: {p.text}; font-size: 13px; font-weight: 700; }}
            #ManualHint {{ color: {p.muted}; font-size: 11px; }}
            #ManualTitleInput, #ManualBodyInput {{
                color: {p.text}; background: {p.input_bg}; border: 1px solid {p.border};
                border-radius: 10px; padding: 10px 12px; font-size: 14px;
                selection-background-color: {p.accent}; selection-color: white;
            }}
            #ManualTitleInput:focus, #ManualBodyInput:focus {{ border: 2px solid {p.accent}; }}
            #ManualBodyInput {{ line-height: 1.65; }}
            #ManualError {{
                color: {p.danger}; background: {p.danger_soft}; border-radius: 8px;
                padding: 8px 10px; font-size: 12px;
            }}
            #ManualMetrics {{ color: {p.muted}; font-size: 12px; }}
            #ManualCancel {{
                color: {p.text}; background: {p.card}; border: 1px solid {p.border};
                border-radius: 10px; padding: 0 18px; font-size: 14px;
            }}
            #ManualCancel:hover {{ background: {p.surface}; }}
            #ManualPrimary {{
                color: white; background: {p.accent}; border: 1px solid {p.accent};
                border-radius: 10px; padding: 0 20px; font-size: 14px; font-weight: 700;
            }}
            #ManualPrimary:hover {{ background: {p.accent_hover}; border-color: {p.accent_hover}; }}
            """
        )

    def showEvent(self, event) -> None:  # type: ignore[no-untyped-def]
        super().showEvent(event)
        self.title_input.setFocus()

    def _focus_body(self) -> None:
        self.body_input.setFocus()

    def _update_metrics(self) -> None:
        content = self.body_input.toPlainText().strip()
        if not content:
            self.metrics_label.setText("还没有粘贴正文")
            self.error_label.hide()
            return
        minutes = estimate_reading_minutes(content)
        self.metrics_label.setText(
            f"全文 {len(content):,} 字符　·　预计阅读 {format_minutes(minutes)} 分钟"
        )
        if self.title_input.text().strip() and content:
            self.error_label.hide()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def _submit(self) -> None:
        title = re.sub(r"\s+", " ", self.title_input.text()).strip()
        content = self.body_input.toPlainText().replace("\r\n", "\n").replace("\r", "\n").strip()
        if not title:
            self._show_error("还差一个标题。写一个以后能一眼认出的名字，再存入书架。")
            self.title_input.setFocus()
            return
        if not content:
            self._show_error("正文还是空的，请先把文章内容粘贴到下面的输入框里。")
            self.body_input.setFocus()
            return
        if len(content) < 20:
            self._show_error("正文内容有点短，请确认是否已经完整粘贴。")
            self.body_input.setFocus()
            return
        digest = hashlib.sha256(
            re.sub(r"\s+", " ", f"{title}\n{content}").lower().encode("utf-8")
        ).hexdigest()[:24]
        compact = re.sub(r"\s+", " ", content)
        self._payload = {
            "title": title[:300],
            "url": f"manual:{digest}",
            "source": "手动粘贴",
            "author": "",
            "published_at": "",
            "content": content,
            "excerpt": compact[:176].rstrip() + ("…" if len(compact) > 176 else ""),
            "tags": ["手动粘贴"],
        }
        self.articleReady.emit(dict(self._payload))
        self.accept()

    def article_data(self) -> dict | None:
        return dict(self._payload) if self._payload else None
