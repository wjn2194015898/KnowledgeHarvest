"""暖阳晨纸视觉系统：配色、每日金句、晨间排版与主窗口样式。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True, slots=True)
class ThemePalette:
    dark: bool
    canvas: str
    top: str
    card: str
    surface: str
    surface_hover: str
    border: str
    text: str
    muted: str
    accent: str
    accent_hover: str
    accent_soft: str
    accent_border: str
    success: str
    success_soft: str
    selection: str
    input_bg: str
    danger: str
    danger_soft: str
    notes_bg: str
    warm: str
    scroll: str
    menu_bg: str
    energy_track: str


LIGHT_PALETTE = ThemePalette(
    dark=False,
    canvas="#FAF8F5",
    top="#FFFDFC",
    card="#FFFFFF",
    surface="#F5F1EB",
    surface_hover="#FFF6EE",
    border="#EAE4DC",
    text="#2B2927",
    muted="#7D7770",
    accent="#D96B27",
    accent_hover="#C25A1B",
    accent_soft="#FBEBDD",
    accent_border="#F0CFB5",
    success="#3B7A57",
    success_soft="#EAF3ED",
    selection="#FFF2E7",
    input_bg="#FFFDFC",
    danger="#B84E43",
    danger_soft="#FBEDEC",
    notes_bg="#F7F3ED",
    warm="#B87928",
    scroll="#D7CFC5",
    menu_bg="#FFFFFF",
    energy_track="#EEE7DE",
)


DARK_PALETTE = ThemePalette(
    dark=True,
    canvas="#171411",
    top="#1D1916",
    card="#211D19",
    surface="#29241F",
    surface_hover="#312A24",
    border="#3A332C",
    text="#F4EFE8",
    muted="#B2A79C",
    accent="#EE8A48",
    accent_hover="#FF9D5F",
    accent_soft="#3B281B",
    accent_border="#6B4229",
    success="#79B991",
    success_soft="#1E3528",
    selection="#3B291E",
    input_bg="#26211C",
    danger="#F08B80",
    danger_soft="#3B2421",
    notes_bg="#1B1815",
    warm="#E3AD61",
    scroll="#51473D",
    menu_bg="#24201C",
    energy_track="#342E28",
)


def get_palette(dark: bool = False) -> ThemePalette:
    return DARK_PALETTE if dark else LIGHT_PALETTE


DAILY_QUOTES: tuple[tuple[str, str], ...] = (
    ("真正的慷慨，是把一切献给现在。", "阿尔贝·加缪"),
    ("我们并非拥有的时间太少，而是浪费的时间太多。", "塞涅卡"),
    ("唯有我们觉醒之际，天才会破晓。", "梭罗"),
    ("如果你因错过太阳而流泪，那么你也将错过群星。", "泰戈尔"),
    ("不必匆忙，不必火花四溅；不必成为别人，只需做自己。", "弗吉尼亚·伍尔夫"),
    ("我的生命充满了不幸，而其中大部分从未发生。", "蒙田"),
    ("认清生活的真相之后，依然热爱生活。", "罗曼·罗兰"),
    ("知是行之始，行是知之成。", "王阳明"),
    ("盛年不重来，一日难再晨。及时当勉励，岁月不待人。", "陶渊明"),
    ("且将新火试新茶，诗酒趁年华。", "苏轼"),
    ("无论你能做什么，或梦想能做什么，开始去做。", "歌德"),
    ("种下一个行动，收获一种习惯；种下一种习惯，收获一种性格。", "威廉·詹姆斯"),
    ("现在不是想缺少什么的时候，该想一想凭现有的东西你能做什么。", "海明威"),
    ("人生天地之间，若白驹之过隙，忽然而已。", "庄子"),
    ("千里之行，始于足下。", "老子"),
)


def quote_for_today(day: date | None = None) -> tuple[str, str]:
    current = day or date.today()
    return DAILY_QUOTES[current.toordinal() % len(DAILY_QUOTES)]


def format_minutes(value: float) -> str:
    rounded = round(float(value or 0), 1)
    if abs(rounded - round(rounded)) < 0.05:
        return str(int(round(rounded)))
    return f"{rounded:.1f}".rstrip("0").rstrip(".")


def build_main_stylesheet(dark: bool = False) -> str:
    """Return the complete morning-paper stylesheet for the main window."""

    p = get_palette(dark)
    reader_bg = p.card
    return f"""
        QMainWindow, #Central, #Workspace {{ background: {p.canvas}; }}
        QWidget {{
            color: {p.text};
            font-family: "Microsoft YaHei UI", "Segoe UI";
            font-size: 13px;
        }}
        QMenuBar {{
            background: {p.top}; color: {p.text}; padding: 3px 10px; border: none;
            border-bottom: 1px solid {p.border};
        }}
        QMenuBar::item {{ background: transparent; padding: 5px 12px; border-radius: 7px; }}
        QMenuBar::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
        QMenu {{
            background: {p.menu_bg}; color: {p.text}; border: 1px solid {p.border};
            padding: 7px; border-radius: 10px;
        }}
        QMenu::item {{ padding: 7px 30px 7px 13px; border-radius: 7px; }}
        QMenu::item:selected {{ background: {p.accent_soft}; color: {p.text}; }}
        QMenu::item:disabled {{ color: {p.muted}; }}
        QMenu::separator {{ height: 1px; background: {p.border}; margin: 5px 8px; }}
        QToolTip {{
            color: {p.text}; background: {p.menu_bg}; border: 1px solid {p.border};
            padding: 6px 9px; border-radius: 5px;
        }}
        #TopBar {{ background: {p.top}; border-bottom: 1px solid {p.border}; }}
        #TopMainRow {{ background: transparent; }}
        #BrandBadge {{
            color: white; background: {p.accent}; border-radius: 13px;
            font-family: "Georgia", "Microsoft YaHei UI";
            font-size: 22px; font-weight: 750;
        }}
        #BrandName {{
            color: {p.text}; font-family: "Georgia", "Microsoft YaHei UI";
            font-size: 17px; font-weight: 750;
        }}
        #BrandTagline {{ color: {p.muted}; font-size: 11px; }}
        #TopPasteInput {{
            color: {p.text}; background: {p.input_bg}; border: 1px solid {p.border};
            border-radius: 13px; padding: 0 17px; font-size: 14px;
            selection-background-color: {p.accent}; selection-color: white;
        }}
        #TopPasteInput:focus {{ border: 2px solid {p.accent}; background: {p.card}; }}
        #CollectButton {{ border-radius: 12px; font-weight: 650; padding: 0 18px; }}
        #ManualButton {{
            color: {p.accent}; background: {p.card}; border: 1px solid {p.accent_border};
            border-radius: 12px; padding: 0 16px; font-size: 13px; font-weight: 650;
        }}
        #ManualButton:hover {{ color: white; background: {p.accent}; border-color: {p.accent}; }}
        #MorningBand {{
            background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px;
        }}
        #QuoteMark {{ color: {p.accent}; font-size: 18px; background: transparent; }}
        #DailyQuote {{
            color: {p.muted}; font-family: "Georgia", "KaiTi", "Microsoft YaHei UI";
            font-size: 13px; font-style: italic; background: transparent;
        }}
        #DailyQuoteAuthor {{ color: {p.muted}; font-size: 11px; background: transparent; }}
        #EnergyLabel {{ color: {p.text}; font-size: 12px; font-weight: 650; background: transparent; }}
        #EnergyBar {{
            background: {p.energy_track}; border: none; border-radius: 4px; min-height: 8px;
            max-height: 8px; text-align: center;
        }}
        #EnergyBar::chunk {{ background: {p.accent}; border-radius: 4px; }}
        #EnergyBar[complete="true"]::chunk {{ background: {p.success}; }}
        #MainSplitter {{ background: transparent; }}
        #MainSplitter::handle {{ background: transparent; width: 16px; }}
        #SidebarPanel, #ListPanel, #ReaderPanel {{
            background: {p.card}; border: 1px solid {p.border}; border-radius: 14px;
        }}
        #PanelEyebrow {{
            color: {p.muted}; font-size: 10px; font-weight: 750; padding: 3px 10px;
            letter-spacing: 1px;
        }}
        #PanelTitle {{
            color: {p.text}; font-family: "Georgia", "Microsoft YaHei UI";
            font-size: 20px; font-weight: 750;
        }}
        #PanelCount {{ color: {p.muted}; font-size: 12px; }}
        #MorningEntry {{
            background: {p.accent_soft}; border: 1px solid {p.accent_border};
            border-radius: 12px;
        }}
        #MorningEntry:hover {{ background: {p.selection}; border-color: {p.accent}; }}
        #MorningEntry[selected="true"] {{
            background: {p.selection}; border: 1px solid {p.accent};
        }}
        #MorningEntryGlyph {{
            color: white; background: {p.accent}; border-radius: 14px;
            font-size: 16px; font-weight: 700;
        }}
        #MorningEntryTitle {{ color: {p.text}; font-size: 12px; font-weight: 750; background: transparent; }}
        #MorningEntrySummary {{ color: {p.accent}; font-size: 10px; font-weight: 650; background: transparent; }}
        #NavButton {{ background: transparent; border-radius: 10px; }}
        #NavButton:hover {{ background: {p.surface}; }}
        #NavButton[selected="true"] {{ background: {p.accent_soft}; }}
        #NavGlyph {{ color: {p.accent}; font-size: 15px; font-weight: 650; background: transparent; }}
        #NavText {{ color: {p.text}; font-size: 13px; background: transparent; }}
        #NavCount {{ color: {p.muted}; font-size: 11px; background: transparent; }}
        #TagsHost {{ background: transparent; }}
        #TagEmpty {{ color: {p.muted}; font-size: 11px; background: transparent; }}
        #SidebarTip {{ background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px; }}
        #SidebarTipTitle {{ color: {p.accent}; font-size: 11px; font-weight: 750; background: transparent; }}
        #SidebarTipBody {{ color: {p.text}; font-size: 12px; background: transparent; }}
        #FilterChip {{
            color: {p.muted}; background: {p.surface}; border: 1px solid {p.border};
            border-radius: 9px; padding: 0 12px; font-size: 12px;
        }}
        #FilterChip:hover {{ color: {p.text}; border-color: {p.accent}; }}
        #FilterChip[active="true"] {{
            color: {p.accent}; background: {p.accent_soft}; border-color: {p.accent};
            font-weight: 650;
        }}
        #ListScroll, #ListHost {{ background: transparent; border: none; }}
        #ArticleCard {{
            background: {p.card}; border: 1px solid {p.border}; border-radius: 12px;
        }}
        #ArticleCard[unread="false"] {{ background: {p.surface}; }}
        #ArticleCard:hover {{ background: {p.surface_hover}; border-color: {p.accent}; }}
        #ArticleCard[selected="true"] {{ background: {p.selection}; border: 1px solid {p.accent}; }}
        #ArticleCard[done="true"] {{ background: {p.success_soft}; border-color: {p.success}; }}
        #CardTitle {{ color: {p.text}; font-size: 15px; font-weight: 680; background: transparent; }}
        #CardTitle[read="true"] {{ color: {p.muted}; font-weight: 520; }}
        #CardMeta {{ color: {p.muted}; font-size: 11px; background: transparent; }}
        #CardTag {{
            color: {p.accent}; background: {p.accent_soft}; border-radius: 6px;
            padding: 2px 6px; font-size: 10px;
        }}
        #CardRole {{
            color: {p.accent}; background: {p.accent_soft}; border: 1px solid {p.accent_border};
            border-radius: 7px; padding: 2px 7px; font-size: 10px; font-weight: 650;
        }}
        #CardDone {{
            color: {p.success}; background: {p.success_soft}; border: 1px solid {p.success};
            border-radius: 7px; padding: 2px 7px; font-size: 10px; font-weight: 700;
        }}
        #CardStar {{ color: {p.warm}; font-size: 14px; background: transparent; }}
        #ListEmptyCard {{
            background: {p.surface}; border: 1px dashed {p.border}; border-radius: 14px;
        }}
        #ListEmptyMark {{ color: {p.accent}; font-size: 30px; background: transparent; }}
        #ListEmptyTitle {{ color: {p.text}; font-size: 15px; font-weight: 650; background: transparent; }}
        #ListEmptyBody {{ color: {p.muted}; font-size: 12px; background: transparent; }}
        #EmptyPrimary {{
            color: white; background: {p.accent}; border: none; border-radius: 10px;
            padding: 9px 16px; font-size: 13px; font-weight: 650;
        }}
        #EmptyPrimary:hover {{ background: {p.accent_hover}; }}
        #EmptyLink {{
            color: {p.accent}; background: transparent; border: none;
            font-size: 13px; font-weight: 650; padding: 8px 12px;
        }}
        #EmptyLink:hover {{ color: {p.accent_hover}; }}
        #ReaderStack, #ReaderContent, #ReaderEmpty, #ArticleWrap {{ background: transparent; border: none; }}
        #ReaderEmptyMark {{
            color: {p.accent}; background: {p.accent_soft}; border-radius: 24px;
            font-family: "Georgia", "Microsoft YaHei UI"; font-size: 28px; font-weight: 750;
        }}
        #ReaderEmptyTitle {{
            color: {p.text}; font-family: "Georgia", "Microsoft YaHei UI";
            font-size: 22px; font-weight: 700;
        }}
        #ReaderEmptyBody {{ color: {p.muted}; font-size: 14px; }}
        #ReaderContext {{ color: {p.muted}; font-size: 12px; font-weight: 600; }}
        #ReaderSplitter {{ background: transparent; }}
        #ReaderSplitter::handle {{ background: transparent; height: 8px; }}
        #ArticleView {{
            color: {p.text}; background: {reader_bg}; border: none;
            padding: 4px 18px 8px 18px; font-size: 16px;
            selection-background-color: {p.accent}; selection-color: white;
        }}
        #NotesPanel {{
            background: {p.notes_bg}; border: 1px solid {p.border}; border-radius: 12px;
        }}
        #NotesTitle {{ color: {p.text}; font-size: 14px; font-weight: 700; }}
        #NotesStatus {{ color: {p.muted}; font-size: 11px; }}
        #NotesEdit {{
            color: {p.text}; background: {p.card}; border: 1px solid {p.border};
            border-radius: 10px; padding: 8px 10px; font-size: 13px;
            selection-background-color: {p.accent}; selection-color: white;
        }}
        #NotesEdit:focus {{ border: 1px solid {p.accent}; }}
        #RelatedHeading {{ color: {p.text}; font-size: 12px; font-weight: 700; }}
        #RelatedHint {{ color: {p.muted}; font-size: 10px; }}
        #RelatedHost {{ background: transparent; }}
        #RelatedCard {{ background: {p.card}; border: 1px solid {p.border}; border-radius: 10px; }}
        #RelatedCard:hover {{ background: {p.surface_hover}; border-color: {p.accent}; }}
        #RelatedTitle {{ color: {p.text}; font-size: 12px; font-weight: 650; background: transparent; }}
        #RelatedMeta {{ color: {p.muted}; font-size: 10px; background: transparent; }}
        #RelatedEmpty {{ color: {p.muted}; font-size: 11px; padding: 8px 2px; }}
        #AbsorbBar {{
            background: {p.surface}; border: 1px solid {p.border}; border-radius: 12px;
        }}
        #AbsorbHint {{ color: {p.muted}; font-size: 11px; background: transparent; }}
        #AbsorbButton {{
            color: white; background: {p.accent}; border: 1px solid {p.accent};
            border-radius: 10px; padding: 0 18px; font-size: 13px; font-weight: 700;
        }}
        #AbsorbButton:hover {{ background: {p.accent_hover}; border-color: {p.accent_hover}; }}
        #AbsorbButton:disabled {{
            color: {p.success}; background: {p.success_soft}; border: 1px solid {p.success};
        }}
        QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
        QScrollBar::handle:vertical {{ background: {p.scroll}; border-radius: 4px; min-height: 30px; }}
        QScrollBar::handle:vertical:hover {{ background: {p.accent}; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
    """
