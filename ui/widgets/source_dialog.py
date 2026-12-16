"""“管理常看网站”弹窗。"""

from __future__ import annotations

import copy
import re
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.briefing_engine import MORNING_CATEGORIES
from core.database import canonicalize_link
from ui.theme import get_palette


def _display_host(link: str) -> str:
    try:
        host = (urlsplit(link).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


class _SourceCard(QFrame):
    remove_requested = Signal(int)
    enabled_changed = Signal(int, bool)

    def __init__(self, index: int, source: dict, dark: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.index = index
        self.source = source
        self.dark = dark
        self.setObjectName("SourceCard")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 13, 12, 13)
        layout.setSpacing(12)

        badge = QLabel((source.get("name") or "站")[:1])
        badge.setObjectName("SourceBadge")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(40, 40)
        layout.addWidget(badge)

        text_box = QVBoxLayout()
        text_box.setSpacing(3)
        name = QLabel(source.get("name") or "常看网站")
        name.setObjectName("SourceName")
        link = QLabel(_display_host(source.get("url", "")) or "更新链接")
        link.setObjectName("SourceLink")
        link.setToolTip(source.get("url", ""))
        text_box.addWidget(name)
        text_box.addWidget(link)
        layout.addLayout(text_box, 1)

        category = QLabel(source.get("category") or "脑力热身")
        category.setObjectName("SourceCategory")
        category.setAlignment(Qt.AlignCenter)
        layout.addWidget(category)

        self.enabled_box = QCheckBox("自动检查")
        self.enabled_box.setObjectName("SourceEnabled")
        self.enabled_box.setChecked(bool(source.get("enabled", True)))
        self.enabled_box.toggled.connect(lambda checked: self.enabled_changed.emit(self.index, checked))
        layout.addWidget(self.enabled_box)

        remove = QPushButton("移除")
        remove.setObjectName("SourceRemove")
        remove.setCursor(Qt.PointingHandCursor)
        remove.clicked.connect(lambda: self.remove_requested.emit(self.index))
        layout.addWidget(remove)


class SourceDialog(QDialog):
    sourcesSaved = Signal(object)

    def __init__(
        self,
        sources: list[dict],
        dark: bool = False,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.dark = dark
        self._sources = copy.deepcopy(sources)
        self.setWindowTitle("管理常看网站")
        self.setModal(True)
        self.resize(880, 680)
        self.setMinimumSize(760, 580)
        self._build_ui()
        self._apply_style()
        self._rebuild_list()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(14)

        title = QLabel("管理常看网站")
        title.setObjectName("DialogTitle")
        subtitle = QLabel("把常看的网站放在这里，软件会在设定时间替你看看有没有新文章，并把正文带回来。")
        subtitle.setObjectName("DialogSubtitle")
        subtitle.setWordWrap(True)
        root.addWidget(title)
        root.addWidget(subtitle)

        add_card = QFrame()
        add_card.setObjectName("AddSourceCard")
        add_layout = QVBoxLayout(add_card)
        add_layout.setContentsMargins(18, 16, 18, 16)
        add_layout.setSpacing(10)
        add_title = QLabel("添加一个常看网站")
        add_title.setObjectName("SectionTitle")
        add_layout.addWidget(add_title)

        fields = QHBoxLayout()
        fields.setSpacing(10)
        self.name_input = QLineEdit()
        self.name_input.setObjectName("SourceInput")
        self.name_input.setPlaceholderText("网站名称（选填）")
        self.name_input.setMinimumHeight(44)
        fields.addWidget(self.name_input, 2)
        self.category_combo = QComboBox()
        self.category_combo.setObjectName("SourceCategoryCombo")
        self.category_combo.addItems(list(MORNING_CATEGORIES))
        self.category_combo.setMinimumHeight(44)
        self.category_combo.setToolTip("决定文章进入晨间 30 分钟清单时所属的分类")
        fields.addWidget(self.category_combo, 2)
        self.link_input = QLineEdit()
        self.link_input.setObjectName("SourceInput")
        self.link_input.setPlaceholderText("粘贴更新链接，例如 https://example.com/feed")
        self.link_input.setMinimumHeight(44)
        self.link_input.returnPressed.connect(self._add_source)
        fields.addWidget(self.link_input, 5)
        add_button = QPushButton("添加")
        add_button.setObjectName("DialogPrimary")
        add_button.setCursor(Qt.PointingHandCursor)
        add_button.setMinimumHeight(44)
        add_button.clicked.connect(self._add_source)
        fields.addWidget(add_button)
        add_layout.addLayout(fields)

        hint = QLabel("小提示：选择分类后，这里的新文章会自动进入对应的晨间清单候选；更新链接常见结尾是 feed、xml 或 atom。")
        hint.setObjectName("InputHint")
        hint.setWordWrap(True)
        add_layout.addWidget(hint)
        self.error_label = QLabel("")
        self.error_label.setObjectName("InputError")
        self.error_label.setWordWrap(True)
        self.error_label.hide()
        add_layout.addWidget(self.error_label)
        root.addWidget(add_card)

        list_heading = QHBoxLayout()
        list_title = QLabel("已经关注的网站")
        list_title.setObjectName("SectionTitle")
        self.count_label = QLabel("")
        self.count_label.setObjectName("CountHint")
        list_heading.addWidget(list_title)
        list_heading.addStretch(1)
        list_heading.addWidget(self.count_label)
        root.addLayout(list_heading)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("SourceScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list_host = QWidget()
        self.list_host.setObjectName("SourceListHost")
        self.list_layout = QVBoxLayout(self.list_host)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_layout.setSpacing(9)
        self.list_layout.setAlignment(Qt.AlignTop)
        self.scroll.setWidget(self.list_host)
        root.addWidget(self.scroll, 1)

        footer = QHBoxLayout()
        footer_note = QLabel("移除或修改后，点击“保存并关闭”才会生效。")
        footer_note.setObjectName("DialogSubtitle")
        footer.addWidget(footer_note, 1)
        cancel = QPushButton("取消")
        cancel.setObjectName("DialogSecondary")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.setMinimumSize(96, 42)
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存并关闭")
        save.setObjectName("DialogPrimary")
        save.setCursor(Qt.PointingHandCursor)
        save.setMinimumSize(124, 42)
        save.clicked.connect(self._save)
        footer.addWidget(cancel)
        footer.addWidget(save)
        root.addLayout(footer)

    def _apply_style(self) -> None:
        palette = get_palette(self.dark)
        bg, card, field, border = palette.canvas, palette.card, palette.input_bg, palette.border
        text, muted, accent, soft = palette.text, palette.muted, palette.accent, palette.accent_soft
        danger, danger_bg = palette.danger, palette.danger_soft
        self.setStyleSheet(
            f"""
            QDialog {{ background: {bg}; color: {text}; }}
            #DialogTitle {{ color: {text}; font-size: 24px; font-weight: 700; }}
            #DialogSubtitle {{ color: {muted}; font-size: 13px; }}
            #SectionTitle {{ color: {text}; font-size: 15px; font-weight: 650; }}
            #AddSourceCard, #SourceCard {{
                background: {card};
                border: 1px solid {border};
                border-radius: 14px;
            }}
            #SourceInput {{
                color: {text};
                background: {field};
                border: 1px solid {border};
                border-radius: 10px;
                padding: 0 12px;
                font-size: 14px;
            }}
            #SourceInput:focus {{ border: 1px solid {accent}; }}
            #InputHint, #CountHint {{ color: {muted}; font-size: 12px; }}
            #InputError {{ color: {danger}; background: {danger_bg}; border-radius: 8px; padding: 8px 10px; }}
            #DialogPrimary {{
                color: white;
                background: {accent};
                border: none;
                border-radius: 10px;
                padding: 0 18px;
                font-size: 14px;
                font-weight: 650;
            }}
            #DialogPrimary:hover {{ background: {palette.accent_hover}; }}
            #DialogSecondary {{
                color: {text};
                background: {card};
                border: 1px solid {border};
                border-radius: 10px;
                padding: 0 18px;
                font-size: 14px;
            }}
            #DialogSecondary:hover {{ background: {field}; }}
            #SourceScroll, #SourceListHost {{ background: transparent; border: none; }}
            #SourceBadge {{
                color: {accent};
                background: {soft};
                border-radius: 12px;
                font-size: 17px;
                font-weight: 700;
            }}
            #SourceName {{ color: {text}; font-size: 15px; font-weight: 650; }}
            #SourceLink {{ color: {muted}; font-size: 12px; }}
            #SourceCategory {{
                color: {accent}; background: {soft}; border: 1px solid {palette.accent_border};
                border-radius: 8px; padding: 5px 10px; font-size: 11px; font-weight: 650;
            }}
            #SourceCategoryCombo {{
                color: {text}; background: {field}; border: 1px solid {border};
                border-radius: 10px; padding: 0 10px; font-size: 13px;
            }}
            #SourceCategoryCombo:hover, #SourceCategoryCombo:focus {{ border-color: {accent}; }}
            #SourceCategoryCombo::drop-down {{ border: none; width: 24px; }}
            #SourceCategoryCombo QAbstractItemView {{
                color: {text}; background: {card}; border: 1px solid {border};
                selection-background-color: {soft}; selection-color: {text}; outline: none;
            }}
            #SourceEnabled {{ color: {muted}; font-size: 12px; spacing: 6px; }}
            #SourceRemove {{
                color: {danger};
                background: transparent;
                border: 1px solid {border};
                border-radius: 9px;
                padding: 7px 12px;
            }}
            #SourceRemove:hover {{ background: {danger_bg}; border-color: {danger}; }}
            #SourceEmpty {{
                color: {muted};
                background: {card};
                border: 1px dashed {border};
                border-radius: 14px;
                padding: 34px 16px;
                font-size: 14px;
            }}
            QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
            QScrollBar::handle:vertical {{ background: {border}; border-radius: 4px; min-height: 28px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            """
        )

    def _clear_list(self) -> None:
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _rebuild_list(self) -> None:
        self._clear_list()
        enabled = sum(1 for source in self._sources if source.get("enabled", True))
        self.count_label.setText(f"共 {len(self._sources)} 个，其中 {enabled} 个会自动检查")
        if not self._sources:
            empty = QLabel("还没有常看网站。\n在上面填写网站名称和更新链接，把它加进来吧。")
            empty.setObjectName("SourceEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self.list_layout.addWidget(empty)
            return
        for index, source in enumerate(self._sources):
            card = _SourceCard(index, source, self.dark)
            card.remove_requested.connect(self._remove_source)
            card.enabled_changed.connect(self._set_enabled)
            self.list_layout.addWidget(card)

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.show()

    def _add_source(self) -> None:
        self.error_label.hide()
        raw_link = self.link_input.text().strip()
        if not raw_link:
            self._show_error("请先粘贴这个网站的更新链接。")
            self.link_input.setFocus()
            return
        if "://" not in raw_link:
            raw_link = "https://" + raw_link
        try:
            parts = urlsplit(raw_link)
            _ = parts.port
        except ValueError:
            self._show_error("这个更新链接的格式不太对，请检查后再试一次。")
            return
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            self._show_error("请填写以 http 或 https 开头的完整更新链接。")
            return
        link = canonicalize_link(raw_link)
        if any(canonicalize_link(item.get("url", "")) == link for item in self._sources):
            self._show_error("这个网站已经在列表里了，不用重复添加。")
            return
        name = self.name_input.text().strip() or _display_host(link)
        if not name:
            self._show_error("请给这个网站起一个容易认出的名字。")
            return
        self._sources.append(
            {
                "name": name[:60],
                "url": link,
                "category": self.category_combo.currentText(),
                "enabled": True,
            }
        )
        self.name_input.clear()
        self.link_input.clear()
        self._rebuild_list()
        self.link_input.setFocus()

    def _remove_source(self, index: int) -> None:
        if 0 <= index < len(self._sources):
            self._sources.pop(index)
            self._rebuild_list()

    def _set_enabled(self, index: int, checked: bool) -> None:
        if 0 <= index < len(self._sources):
            self._sources[index]["enabled"] = bool(checked)
            enabled = sum(1 for source in self._sources if source.get("enabled", True))
            self.count_label.setText(f"共 {len(self._sources)} 个，其中 {enabled} 个会自动检查")

    def _save(self) -> None:
        self.sourcesSaved.emit(copy.deepcopy(self._sources))
        self.accept()
