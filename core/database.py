"""本地知识库、全文检索、标签与备份。

这个模块不依赖界面层。每次操作使用独立连接，因此可以安全地从后台线程调用。
"""

from __future__ import annotations

import hashlib
import random
import re
import sqlite3
import threading
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from core.morning_content import morning_edition_articles as _preferred_morning_articles


TRACKING_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "spm",
}


def canonicalize_link(link: str, add_scheme: bool = False) -> str:
    """Return a stable form of a link so the same page is not saved twice."""

    value = (link or "").strip()
    if not value:
        return ""
    if add_scheme and "://" not in value and not value.lower().startswith("mailto:"):
        value = "https://" + value
    try:
        parts = urlsplit(value)
    except ValueError:
        return value

    scheme = parts.scheme.lower()
    if scheme not in {"http", "https", "file"}:
        return value
    if scheme == "file":
        return urlunsplit(("file", parts.netloc.lower(), parts.path, "", ""))

    hostname = (parts.hostname or "").lower().rstrip(".")
    try:
        port = parts.port
    except ValueError:
        port = None
    if port and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{hostname}:{port}"
    else:
        netloc = hostname
    if parts.username:
        credentials = parts.username
        if parts.password:
            credentials += f":{parts.password}"
        netloc = f"{credentials}@{netloc}"

    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if path != "/":
        path = path.rstrip("/")

    query_items = []
    for key, val in parse_qsl(parts.query, keep_blank_values=True):
        lowered = key.lower()
        if lowered.startswith("utm_") or lowered in TRACKING_QUERY_KEYS:
            continue
        query_items.append((key, val))
    query_items.sort(key=lambda item: (item[0].lower(), item[1]))
    return urlunsplit((scheme, netloc, path, urlencode(query_items, doseq=True), ""))


def _now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _normalized_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "")).strip()


def reading_metrics(text: str) -> dict[str, float | int]:
    """Estimate reading time using 400 Chinese characters or 200 English words/min."""

    value = text or ""
    chinese_characters = len(re.findall(r"[\u3400-\u9fff]", value))
    english_words = len(re.findall(r"[A-Za-z]+(?:['’-][A-Za-z]+)*", value))
    raw_minutes = chinese_characters / 400.0 + english_words / 200.0
    minutes = round(max(0.5, raw_minutes), 1)
    return {
        "chinese_characters": chinese_characters,
        "english_words": english_words,
        "minutes": minutes,
    }


def estimate_reading_minutes(text: str) -> float:
    return float(reading_metrics(text)["minutes"])


def _content_digest(title: str, content: str) -> str:
    normalized = re.sub(
        r"[^\w\u4e00-\u9fff]+",
        "",
        f"{title} {content}".lower(),
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _body_digest(content: str) -> str:
    normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", (content or "").lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _title_digest(title: str) -> str:
    normalized = re.sub(r"[^\w\u4e00-\u9fff]+", "", (title or "").lower())
    if len(normalized) < 5:
        return ""
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()


def build_index_text(title: str, content: str, notes: str, source: str) -> str:
    """Create an FTS5-friendly token stream, including Chinese unigrams/bigrams."""

    raw = " ".join((title or "", content or "", notes or "", source or "")).lower()
    output: list[str] = []
    output.extend(re.findall(r"[a-z0-9]+", raw))
    for run in re.findall(r"[\u3400-\u9fff]+", raw):
        output.extend(list(run))
        output.extend(run[index : index + 2] for index in range(max(0, len(run) - 1)))
    return " ".join(output)


def build_match_query(query: str) -> str:
    lowered = (query or "").strip().lower()
    if not lowered:
        return ""
    clauses: list[str] = []
    for word in re.findall(r"[a-z0-9]+", lowered):
        clauses.append(f'"{word}"*')
    for run in re.findall(r"[\u3400-\u9fff]+", lowered):
        if len(run) == 1:
            clauses.append(f'"{run}"')
        else:
            bigrams = [run[index : index + 2] for index in range(len(run) - 1)]
            clauses.append('"' + " ".join(bigrams) + '"')
    return " AND ".join(clauses)


def sample_articles() -> list[dict[str, Any]]:
    """Two complete starter articles used on the very first launch."""

    return [
        {
            "title": "把知识变成自己的：一个越用越牢的学习闭环",
            "url": "https://knowledgeharvest.local/samples/learning-loop",
            "source": "KnowledgeHarvest 编辑部",
            "author": "知识收获编辑部",
            "published_at": "2026-01-08",
            "content": (
                "很多人收藏了很多文章，真正需要时却想不起来；也有人把一本书从头读到尾，合上书后只记得几个模糊的结论。"
                "问题通常不在于不够努力，而在于知识只经过了眼睛，没有经过自己的加工。\n\n"
                "一个可靠的学习闭环，可以拆成四步：提出问题、提炼要点、联系旧知、输出验证。\n\n"
                "第一步是带着问题阅读。开始之前先写下“我想解决什么”，它会让注意力自动筛掉无关细节。"
                "例如读一篇关于时间管理的文章时，不要急着记下所有方法，而是先问：我现在最容易浪费时间的场景是什么？\n\n"
                "第二步是合上原文，用自己的话写出三到五条要点。这个动作看起来简单，却能立刻暴露理解中的空洞。"
                "如果一句话离开原文就说不完整，说明它还停留在作者的表达里。把它改写成自己的例子、比喻或步骤，记忆才会变得牢固。\n\n"
                "第三步是把新知识接到旧知识上。读到“间隔复习”时，可以问：它和我以前知道的“主动回忆”有什么关系？"
                "两者都在提醒我们，反复阅读带来的熟悉感并不等于真正掌握。每一次建立联系，都是在旧记忆上增加一个新的入口，以后从不同线索都能找回它。\n\n"
                "第四步是尽快用一次。输出不必是一篇长文，可以是一段讲给朋友听的话、一张清单，或者一次真实的小实验。"
                "使用会带来反馈：哪一步有效，哪一步卡住，哪些理解需要修正。经过反馈的知识，才会从“我读过”变成“我会用”。\n\n"
                "收藏工具最好的作用，不是替你囤积更多内容，而是让这套闭环更容易发生：读完马上写下理解，隔几天重新遇见，"
                "并在需要做决定时把相关笔记放到一起。知识复利并不神秘，它只是每一次认真加工，都为下一次使用省了一点力。"
            ),
            "tags": ["学习方法", "知识管理", "主动回忆"],
            "is_starred": 1,
        },
        {
            "title": "读懂之后还要记住：间隔复习与主动回忆的实践指南",
            "url": "https://knowledgeharvest.local/samples/retrieval-practice",
            "source": "KnowledgeHarvest 编辑部",
            "author": "知识收获编辑部",
            "published_at": "2026-01-12",
            "content": (
                "读到一篇好文章时，我们常有一种“已经懂了”的顺畅感。但几天后别人问起核心观点，脑海里只剩标题。"
                "认知科学里有一个朴素而稳定的结论：记忆不是靠反复输入变强，而是在努力提取时变强。\n\n"
                "主动回忆，就是暂时移开资料，尝试从空白处把内容讲出来。读完一节后合上页面，写下你的理解；"
                "看完一个方法后，不看步骤复述它解决什么问题、适合什么场景。提取越费力，成功之后留下的痕迹通常越深。\n\n"
                "主动回忆最好和间隔复习一起使用。刚刚学完时复习一次，隔一天再回忆一次，之后把间隔拉长到三天、一周、一个月。"
                "每次不必重新通读，只需先凭记忆写出要点，再打开原文核对自己漏掉了什么。这种“先想再看”的反馈，比连续重读更容易发现真正的薄弱处。\n\n"
                "复习时不要只问“这是什么”，还要问三层问题：它的核心结论是什么？它为什么成立？我能在哪个真实场景里使用它？"
                "第一层检查记忆，第二层检查理解，第三层检查迁移。三层的答案可以很短，但最好写成完整句子，方便以后和自己的旧笔记对照。\n\n"
                "笔记是主动回忆的好帮手，却不该变成原文的复制件。更有效的做法是保留出处、用自己的话写下理解，再补一个例子和一个疑问。"
                "过一段时间回看时，先遮住笔记尝试回忆，再展开对照；如果发现理解已经变化，就把新的想法补在旧笔记旁边，让知识留下成长的痕迹。\n\n"
                "安排复习并不需要复杂表格。每天选一篇过去收藏的文章，花五分钟写下还记得什么，再核对原文；"
                "每周挑一个主题，把相关文章放在一起比较相同点和冲突点。少量但持续的提取练习，会慢慢把零散的信息连成可以随时调用的知识网络。\n\n"
                "当你再次打开一篇旧文章时，不妨先别往下读。给自己一分钟，问问大脑还剩下什么。那个努力回想、核对、修正的过程，"
                "正是把别人的文字变成自己理解的关键一步。"
            ),
            "tags": ["认知科学", "阅读", "知识管理", "主动回忆"],
            "is_starred": 0,
        },
    ]


def _legacy_morning_edition_articles() -> list[dict[str, Any]]:
    """Three long-form starter pieces that make the 30-minute morning board useful immediately."""

    return [
        {
            "title": "把注意力拿回来：高强度思考的四个支点",
            "url": "https://knowledgeharvest.local/morning/deep-thinking",
            "source": "KnowledgeHarvest 晨间编辑部",
            "author": "晨间编辑部",
            "published_at": "2026-02-18",
            "content": (
                "清晨最珍贵的并不是时间本身，而是一段还没有被消息、会议和零碎请求切开的完整注意力。很多人以为高效思考取决于意志力，"
                "于是不断要求自己更自律；真正决定思考质量的，往往是环境是否允许大脑在同一件事上停留足够久。一个清楚的题目、一张干净的桌面、"
                "一段不被打扰的九十分钟，胜过在焦虑中匆忙切换十个任务。\n\n"
                "第一个支点是“只留下一个问题”。大脑擅长联想，却并不擅长同时处理许多互相竞争的目标。当你说“今天要学习人工智能”，"
                "这个目标太大，任何资料都像有用，任何进展又都不够明确。把它改写成一个可以回答的问题，例如“为什么小样本会让模型记住噪声”，"
                "注意力才会拥有方向。问题不是束缚探索，而是给探索一条可以返回的路。每次走神时，你都可以问自己：我现在的笔记，正在回答哪一个问题？\n\n"
                "好问题通常具备三个特征：范围具体、答案可检验、与真实行动有关。范围具体，意味着它指向一个概念、一组现象或一个决定，而不是笼统的主题；"
                "答案可检验，意味着你能找到证据、例子或反例，而不是只凭感觉点头；与行动有关，意味着答案会改变你接下来怎么做。"
                "读一篇论文之前先写下问题，读一本方法书之前先写下正在困扰自己的场景，你会发现同样的文字突然有了轻重：有些段落值得逐句推敲，"
                "有些段落只需要快速掠过。\n\n"
                "第二个支点是“让工作记忆减负”。工作记忆能同时托住的信息很少，所以高强度思考最怕的不是困难，而是杂乱。"
                "把脑中悬着的事情写到纸上，把大问题拆成几个连续的小步骤，把资料收拢到同一个页面，都是在替大脑腾出空间。"
                "你不需要记住下一步是什么，只需要让下一步清楚地出现在眼前。真正流畅的专注，常常不是靠更用力，而是靠更少无关信息。\n\n"
                "一个实用做法是建立“外部工作台”：页面左侧只放当前问题，中间只放正在处理的材料，右侧只记录证据、疑问和下一步。"
                "每完成一小段，就在右侧写一句结论，并标出仍然不确定的地方。这个动作看起来朴素，却能阻止思考在脑中打转。"
                "写下来的东西可以被检查、被反驳、被重新排列，而脑中的念头只会不断消耗注意力。\n\n"
                "第三个支点是“刻意保留阻力”。互联网产品习惯把一切都变得顺滑：自动摘要、即时答案、无限滚动，让人几乎不用停顿。"
                "但理解发生在阻力恰到好处的地方。你需要先尝试解释，再查看答案；先画出自己的结构，再对照作者的目录；先判断证据是否可信，"
                "再决定是否收藏。太顺滑的内容只带来熟悉感，适度的阻力才会暴露真正的缺口。\n\n"
                "把阻力设计进阅读，可以采用“先预测、再核对”的方法。看到小标题时，先猜作者可能提出什么观点，再用原文检查自己猜对、猜偏还是漏掉了重要条件。"
                "遇到抽象概念时，不急着抄定义，先写一个身边例子，再写一个可能不成立的例外。遇到论证时，把理由和结论分开，问一问："
                "如果理由为真，结论是否一定为真？还有没有别的解释？这些小动作都会让阅读从接收信息变成参与推理。\n\n"
                "第四个支点是“用输出关闭回路”。没有输出的思考很容易停在“我大概明白了”的幻觉里。输出不必宏大，它可以是一段三句话的复述、"
                "一张因果图、一个反对意见，或是一次向别人解释的尝试。只要形式迫使你把关系说清楚，它就能照出理解中的模糊地带。"
                "尤其当你发现自己只能说作者说过的话，却举不出自己的例子时，就该回到原文，补上缺失的那一步。\n\n"
                "高质量输出还有一个标准：别人能据此行动，或者自己能据此预测。解释“延迟满足很重要”只是概括，写出“当任务模糊时，"
                "先定义一个十分钟内可完成的下一步，以减少逃避”才包含可执行的动作。一个观点只有连接到条件、步骤和结果，才真正从信息变成了工具。"
                "每一次这样的小输出，都像是在知识网络中增加一条可复用的连接。\n\n"
                "四个支点之外，还需要为专注设定边界。边界不是把一天塞满，而是承认注意力有总量。关掉不必要的提醒，把相似的小任务集中处理，"
                "在开始前约定结束时间，都能减少“背景程序”对思考的侵蚀。很多人感到疲惫，并非因为思考得太深，而是因为从未真正退出过浅层的警觉："
                "一边工作，一边担心别处还有消息；一边阅读，一边盘算稍后要回复什么。大脑始终在多个频道之间待命，自然无法进入从容的深度。\n\n"
                "可以给自己安排一种简单的节奏：开始前用两分钟清空杂念，明确一个问题和一段可用时间；进行中只保留纸、笔与必要资料，"
                "每当想逃离时就记下触发点，再回到问题；结束时用三分钟写下结论、疑问和下一次的起点。这样的结束很重要，它让注意力有明确的落点，"
                "也让下一次开始不必重新寻找上下文。\n\n"
                "当然，专注不等于僵硬。真正可持续的深度思考包含休息、散步和发呆。灵感常常出现在紧张推理之后的松弛里，因为大脑仍在后台整理已经投入的材料。"
                "当你卡住时，不妨离开屏幕，复述问题，做一点轻体力活动，再回来检查假设。暂时放下并不是放弃，而是换一种方式继续。\n\n"
                "需要警惕的是把“高强度”误解为“长时间痛苦”。强度来自认知投入，不来自坐得够久。一个真正有效率的晨间时段，可能只有四十五分钟，"
                "却完整经历了提问、判断、联系和输出；反过来，三个小时不断刷新页面、摘抄句子，也可能只是低强度的信息搬运。判断一段时间是否值得，"
                "可以看结束时你能否带走一个更清楚的问题、一个更可靠的解释，或一个下一步行动。\n\n"
                "要让这四个支点真正落地，可以从一天里最小的一段开始。起床后先不要打开信息流，给自己倒一杯水，坐到固定的位置，用纸笔写下今天最想弄明白的一件事。"
                "注意，这里写的是一个需要动脑回答的问题，而不是“完成报告”这样的任务名称。任务只需要执行，问题才会引你进入思考。"
                "接着列出三件已经知道的事、两件还不确定的事，以及一个可以在二十分钟内完成的检查。你会发现，原本模糊而庞大的压力，慢慢变成了几个能够处理的对象。\n\n"
                "开始工作后，尽量让每一步都有可见的结果。读一页材料，就留下一个判断；比较两种观点，就写出它们分歧的前提；推导一个结论，就尝试举出最容易被忽略的反例。"
                "这些短小的结果像路标，既告诉你已经走到哪里，也提醒你下一步往哪里去。人在没有路标的长路上很容易焦躁，而在不断得到微小确认的过程里，反而更愿意继续深入。\n\n"
                "思考还需要区分“事实”“解释”和“决定”。事实是我们观察到的内容，解释是我们给事实安上的因果关系，决定则是下一步准备怎么做。"
                "很多混乱来自把三者混在一句话里：一次项目延期是事实，“因为团队不够努力”是解释，“以后每天加班”是决定。"
                "把它们分栏写开，就会看到解释可能还有别的版本，决定也未必是唯一选择。清晰的分类不是玩弄概念，而是避免让未经检查的直觉直接接管行动。\n\n"
                "当你阅读与自己观点不同的材料时，先试着把对方最强的理由复述出来。不要只寻找最容易反驳的弱点，因为那只会让原有立场变得更僵硬。"
                "问一问：在什么条件下，这个我不认同的观点会成立？它看到了哪些我忽略的风险？如果要把我和它结合起来，需要增加什么边界？"
                "真正的高强度思考不是更快地宣布谁对谁错，而是让不同证据在同一个问题下获得恰当位置。\n\n"
                "注意力也有自己的能量曲线。刚进入复杂任务时，可以先用几分钟整理问题和材料，让大脑热身；状态最好的时候，把最需要比较、推理或创造的部分放在前面；"
                "当注意力开始下滑，再处理核对、归档和回复消息等较轻的工作。许多人把清晨最清醒的时间用来浏览信息，却在疲惫的深夜要求自己解决最难的问题，"
                "随后把失败归因于能力不足。顺应节奏并不是偷懒，而是把有限的认知资源放在真正需要它的地方。\n\n"
                "环境中的“下一步提示”也非常重要。桌面只留下当前材料，浏览器只打开相关页面，笔记停在正在回答的问题旁，手机放到伸手拿不到的位置。"
                "这些安排并不能保证永远不走神，却能减少每一次回到工作时重新选择的机会。意志力适合用来启动一次改变，却不适合承担整天的秩序。"
                "把正确的行动变得更容易开始，把无关的诱惑变得稍微麻烦一点，专注就不再完全依赖临时的情绪。\n\n"
                "如果一次思考被打断，不要试图把整段过程从头重放。停下来，在纸上写一句“我刚刚想到哪里，下一步要验证什么”，再离开。"
                "这行字是给未来的自己留下的接口。回来时先读它，不必责备刚才的走神，也不必急着找回所有细节。能够迅速接上上下文，比从不被打断更现实，也更重要。\n\n"
                "高强度思考并不意味着每一句话都要惊人。真正有价值的推理常常很朴素：先把定义说清，再检查例子是否真的支持结论，最后承认自己仍然不知道的部分。"
                "愿意写下“这里证据不足”，比用漂亮的词掩盖空白更接近可靠。知识的增长不是不断积累确定答案，而是逐渐学会分辨问题的层次，知道什么可以相信、相信到什么程度、还需要补哪一块证据。\n\n"
                "一周结束时，可以翻看这些思考留下的纸页，不只寻找结论，也观察过程：哪类问题最容易让我走神？我在什么时间最容易进入深度？"
                "哪些证据让我改变了看法？哪一次以为明白了，其实只是重复了别人的话？这种回看会把方法本身也变成可以改进的对象。你不再只是更努力地思考，"
                "而是在学习如何成为一个更清醒、更有耐心的思考者。\n\n"
                "深度思考还依赖迁移：把一个领域里学到的结构带到另一个领域。读到“反馈回路”时，可以想一想它如何出现在学习中、产品设计里，甚至一次家庭争执里；"
                "看到“机会成本”，也可以用它重新解释为什么同时保留太多选择反而让人迟迟不能行动。类比能打开新的视角，但必须继续检查边界："
                "两个场景究竟在哪一点相似，又在哪一点不同？只带走漂亮的比喻而不核对条件，知识就会变成似是而非的口号。\n\n"
                "遇到复杂问题时，不妨连续问几次“为什么”。第一层答案常常是表面原因，第二层开始触及机制，第三层才可能出现可以改变的条件。"
                "例如“今天没有完成任务”并不是终点，继续追问会发现任务定义过大、资料没有准备好、时间段总被切碎，或者真正害怕的是做出一个不完美的版本。"
                "追问的目的不是制造自责，而是找到最值得调整的环节。找到机制之后，行动应该变小、变具体，而不是简单地把“更努力”再写一遍。\n\n"
                "也请为自己准备一本“判断修订记录”。每次做出重要判断时，写下当时的结论、最关键的证据、确信程度，以及什么新信息会让自己改变主意。"
                "过一段时间回看，你会看到自己究竟是因为新证据而修正，还是只因为情绪和立场换了方向。一个可修订的判断比一个永远正确的姿态更有力量，"
                "因为它允许现实进入思考，也允许自己诚实地成长。\n\n"
                "最后，给思考留下一点不被打扰的余韵。结束前不要立刻切到最喧闹的信息里，花两分钟看看纸上的关键词，想一想它们之间是否还有一条没写出的线。"
                "许多重要的连接不会在用力时出现，而是在你愿意安静地多看一会儿时悄悄浮现。高强度不是一直绷紧，而是在关键时刻全神贯注，在结束之后从容收束。"
                "当问题、证据、边界和下一步都清楚地留在纸上，你就可以放心离开，让潜意识继续替你工作。\n\n"
                "为了让专注不只停留在一次成功的清晨，可以建立一份简单的“思考前检查”。我现在到底在回答什么？手头材料是否足够？"
                "哪些只是未经检查的假设？如果结论错了，最可能错在哪一步？这份检查不需要每次写满，只挑当前最模糊的一项回答即可。"
                "它像运动员开始训练前的热身，让注意力知道将要使用哪一块能力。越清楚要观察什么，越不容易被页面上的无关信息牵走。\n\n"
                "同时，请把“我不知道”当作思考中的合法位置。很多人急着给出完整答案，于是用熟悉的话填满空白。更可靠的做法，是把未知写成具体问题，"
                "再决定去哪里寻找证据。比如把“我还没弄懂”改写成“我还不能解释这个条件改变了哪一个结果”，问题就有了可以继续的入口。"
                "承认空白不是停滞，而是给下一步研究画出准确坐标；愿意在不确定中多停留片刻，判断才会比第一反应更深、更稳。\n\n"
                "当一次深度工作结束时，不妨用一句话概括自己真正学到的东西，再写下一个仍然想追问的问题。概括迫使你从细节里抽出结构，"
                "新问题则把这次思考接到未来。今天的一小段专注因此不会随着页面关闭而消失，它会成为明天继续出发的起点，也成为你日后回看时能够辨认的成长刻度。\n\n"
                "如果要把这种方法分享给别人，最有用的不是列出十条规则，而是讲清一个真实例子：我原来怎样想，遇到了什么反例，后来如何修改判断。"
                "故事能让抽象原则落地，也能提醒讲述者自己是否真的理解了因果。当别人提出不同经历时，不必急着辩护，把它当作一次检验：我的原则在哪些条件下适用，"
                "在哪些条件下需要补充？能够被讨论、被修订、被再次使用的理解，才是真正活着的思想，而不只是整齐陈列在笔记里的结论。\n\n"
                "请记得，工具与方法的终点都不是让人显得更忙碌，而是让人有能力把心力交给真正重要的事。一个清楚的判断，可能让团队少走许多弯路；"
                "一次耐心的倾听，可能让一段关系重新打开；一段安静的阅读，也可能在多年后的某个选择里悄悄发挥作用。专注的价值从来不只发生在当下，它会沿着行动继续传递，"
                "成为你留给生活的一份更长久的清醒与从容。\n\n"
                "当注意力不断被切碎，我们失去的不只是效率，还有对复杂问题的耐心。很多重要判断需要同时容纳证据、反例、时间尺度和不确定性，"
                "这些都无法在十秒的短视频节奏里完成。主动保护一段不被打扰的时间，其实是在保护自己理解世界的能力。把问题留下，把噪声关在门外，"
                "让思考在同一个地方多停留一会儿；久而久之，你得到的将不只是更多结论，而是一套越来越可靠、越来越属于自己的判断方式。"
            ),
            "tags": ["硬核思维", "晨间特辑", "专注力"],
            "is_starred": 0,
        },
        {
            "title": "The Quiet Power of Doing One Thing at a Time",
            "url": "https://knowledgeharvest.local/morning/one-thing-at-a-time",
            "source": "KnowledgeHarvest Morning Edition",
            "author": "Morning Editorial",
            "published_at": "2026-02-19",
            "content": (
                "Most of us begin the morning with a quiet promise: today, we will finally focus. Within ten minutes, however, the promise is buried under tabs, "
                "notifications, half-written replies, and the vague feeling that something urgent is waiting just out of sight. We call this being busy, but often "
                "we are simply moving quickly between unfinished thoughts. The mind never gets enough time to settle, and nothing receives the full weight of our attention.\n\n"
                "Doing one thing at a time sounds almost too simple to be useful. Yet simplicity is not the same as ease. Choosing one task means saying no to several "
                "attractive possibilities, and staying with it means tolerating a small amount of discomfort. The reward is not merely speed. When attention rests on "
                "one object long enough, details begin to connect. A sentence reveals its assumption, a problem shows its hidden structure, and an ordinary idea becomes "
                "interesting because we have finally looked at it closely.\n\n"
                "Consider the difference between reading and skimming. Skimming can tell us what a page is about, but it rarely changes how we think. Reading with a single "
                "question in mind is slower at first. We notice the evidence behind a claim. We ask whether an example truly supports the conclusion. We pause when a word "
                "does not fit. Those pauses are not interruptions in the process; they are the process. Understanding grows in the small spaces where we stop to check "
                "what we actually believe.\n\n"
                "The same principle applies to work. When a task feels heavy, we often assume it requires a heroic block of uninterrupted time. In practice, it usually "
                "requires a clearer boundary. What exactly is the next visible result? A paragraph rather than a chapter. A tested function rather than a finished product. "
                "A short conversation rather than a perfect plan. Once the boundary is clear, the mind stops carrying the whole mountain at once and can begin carrying one stone.\n\n"
                "Attention also needs a home. If every surface in your workspace invites a different action, your brain must repeatedly decide what matters. A clean desk "
                "helps, but the deeper issue is context. Put the material for the current task in one place. Close what belongs to another task. Keep a small note for "
                "distracting thoughts so that they no longer need to be rehearsed in memory. The goal is not to create a perfect environment. It is to reduce the number "
                "of decisions standing between you and the next step.\n\n"
                "It is tempting to confuse mental exhaustion with depth. After hours of rapid switching, we feel tired and assume we have worked hard. But fatigue can come "
                "from conflict rather than contribution. One part of the mind tries to write while another rehearses a reply; one part studies while another checks for "
                "news. This inner traffic is expensive. A shorter period of undivided attention can accomplish more and leave us calmer, because the energy is spent on "
                "the task instead of on resisting distraction.\n\n"
                "To practice single-tasking, choose a duration that feels honest rather than heroic. Twenty-five minutes may work; so may forty-five or ninety. Before "
                "beginning, write down the one question you intend to answer or the one visible result you intend to produce. During the session, keep a piece of paper "
                "nearby for stray ideas. When a worry appears, write it down and return. At the end, record what changed: a decision, a draft, a clearer question, or a "
                "next step. This short review teaches the brain that focused time has a beginning, a purpose, and an end.\n\n"
                "We should also be kind to the wandering mind. Attention is not a machine that can be locked into position forever. It is more like a living balance that "
                "must be noticed and gently restored. When you realize you have drifted, there is no need to turn the moment into a moral failure. Notice where you went, "
                "ask what made leaving attractive, and return. Each return is a repetition of the intention. Over time, returning becomes less dramatic and more ordinary, "
                "which is exactly what a reliable habit should feel like.\n\n"
                "Rest belongs inside this practice. A mind asked to produce continuously will eventually protect itself by becoming dull. Step away before the edges of your "
                "attention begin to blur. Walk, drink water, look out of a window, or let your thoughts settle without feeding them new information. Many problems become "
                "lighter after a quiet interval, not because they have changed, but because the mind has stopped clutching the first anxious interpretation. Rest is not "
                "the opposite of seriousness; it is part of sustaining it.\n\n"
                "A useful practice is to define a stopping point before beginning. Open-ended work has a strange way of expanding to fill every available hour. "
                "If you know that at ten o'clock you will close the draft and take a short walk, you are more likely to choose the essential sentence instead of polishing "
                "a minor one for twenty minutes. A boundary helps attention decide what matters. It turns the question from “How can I finish everything?” into “What is "
                "the most honest thing I can complete within this space?”\n\n"
                "Notice also how often we use input as a way to postpone thought. One more article, one more video, one more opinion feels safer than committing to an "
                "interpretation. Yet information becomes knowledge only when it passes through selection and judgment. After reading a useful passage, close the page and "
                "write three sentences: what the author claims, why it might be true, and how you would test it in your own life. This is not a demand to doubt everything. "
                "It is a way of giving an idea enough weight to become part of your thinking.\n\n"
                "The quality of attention also depends on the questions we bring to it. A vague intention such as “understand this topic” leaves the mind wandering between "
                "details that all seem equally important. A sharper question creates a path through the material. Why does this method work for beginners but fail for "
                "experts? Which assumption would make the argument collapse? What would I do differently tomorrow if I believed this claim? Good questions do not narrow "
                "curiosity; they make curiosity productive.\n\n"
                "When two tasks compete for the same moment, write both down and choose one explicitly. The unchosen task is not forgotten; it is simply given a later "
                "place. This small act matters because ambiguity is mentally expensive. A part of the mind keeps returning to an undecided possibility, checking whether "
                "it should be doing something else. Writing “after lunch” or “tomorrow morning” closes that open loop for now and lets the present task have your whole heart.\n\n"
                "At the end of a focused session, pause for a moment and notice what quality the work has. Is the argument clearer? Is the draft calmer? Is the question "
                "more precise? These changes can be subtle, and they are easy to miss if we measure only quantity. Recognizing them builds trust in the process. You begin "
                "to associate concentration not only with effort, but with a certain quiet satisfaction, the feeling of having been genuinely present with something worth doing.\n\n"
                "It helps to make your relationship with information deliberate. Decide before opening a page what you hope to find there. Are you looking for a fact, "
                "a counterargument, an example, or simply a few minutes of pleasure? Each purpose calls for a different kind of reading. Without a purpose, the mind "
                "slides from one headline to another and mistakes movement for learning. With a purpose, you can leave a long article with one useful question, and "
                "that question can shape the next hour more than twenty forgotten summaries.\n\n"
                "Physical movement can also protect mental clarity. A short walk without headphones gives the mind room to finish thoughts that were interrupted at "
                "the desk. Notice how an idea changes when you say it aloud under the open sky. Perhaps one part becomes simpler, while another reveals an assumption "
                "you had not seen. You do not need to solve everything during the walk. Often it is enough to let the fragments settle into a more natural order.\n\n"
                "Before ending the day, prepare a gentle starting point for tomorrow. Leave the relevant page open, write one sentence describing where you stopped, "
                "and choose the first small action. Morning attention is precious; do not make it spend twenty minutes searching for the place to begin. A good ending "
                "is a quiet gift to your future self, and it makes the next period of single-tasking easier to enter.\n\n"
                "Finally, remember that attention is trained through small returns rather than dramatic resolutions. You do not become a focused person by "
                "promising never to wander again. You become one by noticing the wandering sooner, returning with less drama, and keeping the object of your work "
                "close enough to find again. Each ordinary return strengthens the quiet agreement between intention and action.\n\n"
                "This is why a single paragraph read slowly can matter more than a shelf of unread books. It asks for no special talent, only the willingness to "
                "stay long enough for meaning to form. In that small act, time stops feeling like something we chase and becomes something we can inhabit.\n\n"
                "Choose one thing with care, give it your unhurried attention, and let the rest of the world wait for a little while. What returns to you is not "
                "only finished work, but a quieter and more trustworthy relationship with your own mind.\n\n"
                "Tomorrow, begin again without demanding that the morning be perfect. Choose one question, one page, one small act of care, and let that be enough "
                "to start. A focused life is not built in a single heroic day; it is built by returning, quietly and repeatedly, to what deserves your whole attention.\n\n"
                "When the session is over, close the notebook, stand up, and let your eyes rest on something distant and green. The work is not lost while you are "
                "away from it. It is waiting in clear sentences and small next steps, ready to welcome you back when the time is right.\n\n"
                "Carry that calm confidence into the rest of the day, and let quiet work speak through the quality of what you make rather than the noise around it.\n\n"
                "In the evening, review the day with a lighter standard. Do not ask whether every minute was productive. Ask whether one important thing received your full "
                "presence. If it did, the day has weight. If it did not, choose a smaller object for tomorrow. Depth does not require a dramatic life or an extraordinary "
                "will. It requires the repeated willingness to be here, with this paragraph, this decision, this person, this small piece of work, for a little longer than "
                "habit would normally allow.\n\n"
                "Doing one thing at a time is ultimately a way of respecting time. We cannot make more hours, but we can decide whether the hours we have are scattered or "
                "gathered. When attention is gathered, even a quiet morning can become rich. One idea is understood well enough to use. One difficult sentence becomes "
                "clear. One decision is made without rushing. These are modest victories, but they accumulate into something larger: a mind that can stay with what matters."
            ),
            "tags": ["英文短文", "晨间特辑", "专注力"],
            "is_starred": 0,
        },
        {
            "title": "留白不是空：日常审美如何滋养创造力",
            "url": "https://knowledgeharvest.local/morning/everyday-aesthetics",
            "source": "KnowledgeHarvest 晨间编辑部",
            "author": "晨间编辑部",
            "published_at": "2026-02-20",
            "content": (
                "我们常把审美理解成美术馆里的经验：一幅画、一座建筑、一段音乐，离日常生活很远。其实，人每天都在与比例、光线、颜色和节奏打交道。"
                "桌面为什么让人愿意坐下，一只杯子为什么握在手里感到安稳，一页笔记为什么会让思路变得更清楚，这些看似微小的感受，都在悄悄影响情绪与判断。"
                "审美不是给生活增加装饰，而是学习辨认事物之间恰当的关系。\n\n"
                "一张纸最动人的地方，往往不是写了多少，而是留出了多少空白。留白不是把内容删到最少，也不是故意制造冷淡，它为注意力安排呼吸。"
                "当文字挤满页面，每个句子都在争夺同样的重量，读者很快疲惫；当段落之间有一小段距离，目光便知道哪里停、哪里继续，内容反而显得更有力量。"
                "生活也是如此。把日程填满，看起来是在珍惜时间，实际上却让每一件事都失去边缘。真正可持续的节奏，总会为迟到、思考、偶遇和恢复留下余地。\n\n"
                "晨间尤其适合练习这种感受。太阳还没有升得太高，街道的声音比较稀薄，人的心思也没有完全进入角色。此时不必急着用信息填满自己。"
                "先看一分钟窗外的光，注意它落在墙面和桌面上的颜色；再整理出一个只想做一件事的位置，把手机放远，把今天最重要的纸张或书本放在正中。"
                "这个简单布置不是仪式表演，它是在告诉身体：接下来的一段时间值得被认真对待。\n\n"
                "审美训练首先训练的是“看见差异”。同样是白，有偏冷的晨光白，也有被木头映暖的米白；同样是一段文字，有的句子适合快速说明，"
                "有的句子需要慢下来让声音与停顿显现。当我们能分清这些差异，就不会急着把所有东西塞进同一个标准。我们会开始问：这一页需要更多空白，"
                "还是更明确的层次？这个房间需要一盏更亮的灯，还是只需要把杂物移走？今天的工作需要更长的清单，还是只需要一个清楚的重点？\n\n"
                "这种辨认也适用于写作。好文章并不总是句子漂亮，它常常是节奏准确。重要的观点之后留一个短句，让读者站稳；复杂的关系先用一个日常例子照亮；"
                "连续的说明之后，允许自己停一行，再转向新的部分。形式不是思想的包装，它会参与思想的生成。当句子开始有疏密、段落开始有呼吸，"
                "模糊的感受才可能慢慢长成清楚的意思。\n\n"
                "我们也可以从材质里学习耐心。木头有纹路，陶器有微小的不均匀，纸张在折叠之后会留下柔软的痕迹。这些不完美让物件显得真实。"
                "数字世界很少保留这样的痕迹：一切都可以被撤销、覆盖、无限复制，于是我们习惯要求第一次就正确。但创造的过程恰恰包含试探、偏移与修订。"
                "保留草稿、允许一张照片失焦、把一个未完成的想法放在纸上过夜，都是给过程留下可见的肌理。\n\n"
                "日常审美还需要一点“无用的专注”。花几分钟观察茶水颜色的变化，整理书架时读两行旧批注，回家路上多走一条安静的街，"
                "这些行为不会立刻产生结果，却在扩展感受的容量。创造力并不只来自更多输入，也来自把经验重新排列的能力。只有心里存有丰富而细微的印象，"
                "它们才会在某个需要判断的时刻彼此碰撞，变成新的比喻、方案或方向。\n\n"
                "当我们被效率追赶时，审美很容易被误认为奢侈。其实恰恰相反，审美是一种节省：它帮我们减少不必要的东西，让真正重要的部分更清楚。"
                "一个版面不需要十种字体，一个房间不需要填满每个角落，一次谈话不需要不断给出建议。知道什么应当出现、什么可以暂时退后，"
                "本身就是一种成熟的判断。\n\n"
                "审美还教我们接受尺度。春天的一朵花很小，却不会因为没有森林宏大而失去颜色；一句话很短，却可能比整页解释更接近真实。"
                "在追求更多、更快、更完整的环境里，尺度感让人重新问：这件事需要多大？这个空间应该容纳多少声音？这段关系需要多少解释，又需要多少沉默？"
                "恰当不是平均，也不是永远克制，而是在具体情境里找到不多不少的重量。学会判断尺度，我们便不容易被夸张的口号带走，也不会用过度用力破坏原本美好的东西。\n\n"
                "颜色同样会改变情绪。清晨的米白带一点温度，让空间显得柔和；午后的木色让人联想到稳定与时间；傍晚的橙色则在提醒身体一天即将收束。"
                "我们不必成为色彩专家，也可以留意哪一种光线让自己更愿意阅读，哪一种背景让文字显得刺眼，哪一种衣物让心情变得轻盈。"
                "环境不是无声的容器，它一直在参与我们的感受。稍微调整灯光、桌面和物件的位置，常常比强迫自己“更专注”更有效，因为身体先感受到了被照顾。\n\n"
                "从旧物中也能学习审美。一本翻旧的书，页角留下折痕；一把常用的椅子，扶手被磨得温润；一张写错的纸，保留了思考转弯的证据。"
                "这些痕迹说明物件曾经与人的生活发生关系。数字工具擅长保持崭新，却不一定擅长保留过程。我们可以在自己的知识库里留下修订、疑问和未完成的句子，"
                "让它们成为以后继续思考的线索。一个只展示最终答案的空间是整齐的，一个有来路与回响的空间才是有生命的。\n\n"
                "审美的另一层练习是节制表达。不是每个感受都需要立刻发布，不是每个想法都要马上给出结论。先让它在心里停留一会儿，分辨哪些只是情绪的波纹，"
                "哪些是真正值得写下的发现。停顿不是压抑，而是等待语言找到合适的颗粒。等到真正落笔时，句子可能更短，却更接近核心；颜色可能更少，"
                "却让最重要的部分被看见。\n\n"
                "人与人的相处也有看不见的版式。一次交谈中，留出一点不急着接话的时间，对方可能说出更真实的想法；提出建议之前，先确认自己是否理解了问题；"
                "在亲密关系里，允许彼此拥有不被追问的角落。好的距离不是疏远，而是让双方都能呼吸。我们如何安排页面，往往会透露我们如何安排注意力；"
                "我们如何对待空白，也会反映我们是否相信缓慢生长的东西。\n\n"
                "审美也与时间有关。我们习惯把照片塞满画面、把日程排满格子、把故事迅速推向结局，仿佛空白和等待都是浪费。"
                "可是四季从不急着解释自己：新芽、浓荫、落叶与寂静各有各的时辰。允许一件事在尚未成熟时保持原样，允许一段学习经历出现笨拙和反复，"
                "我们才看得见真正的生长。耐心不是被动等待，而是持续提供合适的土壤，同时不不断把嫩芽拔起来检查根有多长。\n\n"
                "观察日常器物，还能重新理解“好用”与“好看”之间的关系。一只杯子握起来安稳，喝水时不会碰到鼻子，放在桌上又有安静的颜色，"
                "这些经验根本无法截然分开。真正成熟的设计不是先造出一个功能，再往表面贴一点装饰，而是让形式、动作与感受彼此成全。"
                "写一段文字、安排一次会议、准备一顿饭也是如此：当结构贴合人的真实需要，美会自然出现；当只有外表而没有体贴，精致很快会变成负担。\n\n"
                "倾听也是一种审美。除了听见对方说了哪些词，还留意语速何时放慢、哪句话重复出现、沉默落在何处。好的倾听不急着把对方的话整理成自己的结论，"
                "而是让声音保持原本的形状。你会发现，许多人真正渴望的并不是立即得到答案，而是有人愿意和自己一起把混乱的感受放到光下，慢慢辨认它的名字。"
                "这种被认真听见的经验，本身就像一间明亮而安静的房间。\n\n"
                "我们还可以向阴影学习。画中的光之所以有力量，常常因为旁边有暗部；音乐之所以动人，也离不开休止。生活里那些尚未完成、"
                "不被看见或暂时低落的时刻，并不需要被立刻消除。让它们安静地待在那里，反而会让明亮的部分显出层次。接纳局限，不是放弃成长，"
                "而是停止用单一的完美标准裁剪正在发生的生命。\n\n"
                "真正的日常审美，最后会回到一个字：惜。惜一张纸的质地，惜一段无人催促的时间，惜一次真诚的交谈，也惜自己此刻有限的精力。"
                "因为珍惜，所以不滥用；因为看见，所以不强求。它让人既有能力创造，也有能力停下，在普通的一天里辨认出值得停留的光。\n\n"
                "愿你在忙碌之中仍保留一点对细节的柔情，也保留为美停步的勇气。那些看似无用的凝视，终会在某一天成为理解生活、表达自己与继续创造的力量。\n\n"
                "从今天开始，不必把生活过成一张完美无缺的版面。允许一页只写半行，允许桌上留着一枝刚捡来的树叶，允许自己在阳光移动时抬头看一眼。"
                "正是这些看似微小的停顿，让日子从一连串待办事项重新变回可以被感受的时间。\n\n"
                "不妨为今天设一个小小的审美练习：在开始阅读前，把桌面清到一个让你愿意停留的状态；写笔记时，先写一句最想留下的话，不急着填满；"
                "结束时，给自己留下一行明天可以继续的线索。你不需要购买新的器物，也不需要把生活改造成杂志里的样子。只需要对正在发生的光线、"
                "声音、距离与节奏多一点敏感，让平凡的时间不再只是从身边经过，而是真正被感受到。\n\n"
                "留白不是空，而是给尚未出现的东西准备位置。每一次整理、停顿和取舍，都是在告诉生活：我愿意认真看见你。这样的目光不会直接替你完成工作，"
                "却会慢慢改变你做事的方式，让思考更有层次，让表达更接近内心，让创造不再只是输出更多，而是发现更准确的关系。"
            ),
            "tags": ["灵感美学", "晨间特辑", "创造力"],
            "is_starred": 0,
        },
    ]


def morning_edition_articles() -> list[dict[str, Any]]:
    """Return the 5-10 minute morning edition tuned to the user's preferences."""

    return _preferred_morning_articles()


class Database:
    """SQLite repository with FTS5 index and simple per-operation connections."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._schema_lock = threading.Lock()
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(str(self.db_path), timeout=15.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 15000")
        return connection

    def initialize(self) -> None:
        with self._schema_lock, closing(self.connect()) as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS articles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    source TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL DEFAULT '',
                    published_at TEXT NOT NULL DEFAULT '',
                    collected_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    content TEXT NOT NULL,
                    excerpt TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    reading_status INTEGER NOT NULL DEFAULT 0 CHECK(reading_status IN (0, 1)),
                    is_starred INTEGER NOT NULL DEFAULT 0 CHECK(is_starred IN (0, 1)),
                    is_sample INTEGER NOT NULL DEFAULT 0 CHECK(is_sample IN (0, 1)),
                    is_archived INTEGER NOT NULL DEFAULT 0 CHECK(is_archived IN (0, 1)),
                    archived_at TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS tags (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE
                );

                CREATE TABLE IF NOT EXISTS article_tags (
                    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
                    tag_id INTEGER NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
                    PRIMARY KEY (article_id, tag_id)
                );

                CREATE TABLE IF NOT EXISTS morning_plans (
                    day TEXT NOT NULL,
                    article_id INTEGER NOT NULL REFERENCES articles(id) ON DELETE CASCADE,
                    slot INTEGER NOT NULL,
                    role TEXT NOT NULL,
                    planned_minutes REAL NOT NULL DEFAULT 0,
                    is_review INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (day, article_id),
                    UNIQUE (day, slot)
                );

                CREATE TABLE IF NOT EXISTS daily_energy (
                    day TEXT NOT NULL,
                    article_id INTEGER NOT NULL,
                    minutes REAL NOT NULL DEFAULT 0,
                    completed_at TEXT NOT NULL,
                    PRIMARY KEY (day, article_id)
                );

                CREATE INDEX IF NOT EXISTS idx_articles_collected ON articles(collected_at DESC);
                CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(reading_status);
                CREATE INDEX IF NOT EXISTS idx_articles_starred ON articles(is_starred);
                CREATE INDEX IF NOT EXISTS idx_articles_content_hash ON articles(content_hash);
                CREATE INDEX IF NOT EXISTS idx_article_tags_tag ON article_tags(tag_id);
                CREATE INDEX IF NOT EXISTS idx_morning_plans_day ON morning_plans(day, slot);
                CREATE INDEX IF NOT EXISTS idx_daily_energy_day ON daily_energy(day);
                """
            )
            self._ensure_article_columns(connection)
            self._initialize_fts(connection)
            connection.commit()

    @staticmethod
    def _ensure_article_columns(connection: sqlite3.Connection) -> None:
        """Incrementally add archive fields to databases created by older versions."""

        columns = {
            str(row["name"]) for row in connection.execute("PRAGMA table_info(articles)").fetchall()
        }
        if "is_archived" not in columns:
            connection.execute(
                "ALTER TABLE articles ADD COLUMN is_archived INTEGER NOT NULL DEFAULT 0"
            )
        if "archived_at" not in columns:
            connection.execute(
                "ALTER TABLE articles ADD COLUMN archived_at TEXT NOT NULL DEFAULT ''"
            )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_articles_archived ON articles(is_archived, collected_at)"
        )

    def _initialize_fts(self, connection: sqlite3.Connection) -> None:
        connection.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts "
            "USING fts5(index_text, tokenize='unicode61')"
        )
        connection.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS articles_fts_after_insert
            AFTER INSERT ON articles BEGIN
                INSERT INTO articles_fts(rowid, index_text)
                VALUES (new.id, '');
            END;

            CREATE TRIGGER IF NOT EXISTS articles_fts_after_delete
            AFTER DELETE ON articles BEGIN
                DELETE FROM articles_fts WHERE rowid = old.id;
            END;
            """
        )
        connection.execute("DROP TRIGGER IF EXISTS articles_fts_after_update")
        article_count = connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        indexed_count = connection.execute("SELECT COUNT(*) FROM articles_fts").fetchone()[0]
        if article_count != indexed_count:
            self._rebuild_fts_locked(connection)

    def _write_fts(self, connection: sqlite3.Connection, article_id: int) -> None:
        row = connection.execute(
            "SELECT title, content, notes, source FROM articles WHERE id = ?",
            (article_id,),
        ).fetchone()
        connection.execute("DELETE FROM articles_fts WHERE rowid = ?", (article_id,))
        if row:
            connection.execute(
                "INSERT INTO articles_fts(rowid, index_text) VALUES (?, ?)",
                (
                    article_id,
                    build_index_text(row["title"], row["content"], row["notes"], row["source"]),
                ),
            )

    def _rebuild_fts_locked(self, connection: sqlite3.Connection) -> None:
        connection.execute("DELETE FROM articles_fts")
        rows = connection.execute("SELECT id, title, content, notes, source FROM articles").fetchall()
        connection.executemany(
            "INSERT INTO articles_fts(rowid, index_text) VALUES (?, ?)",
            [
                (
                    row["id"],
                    build_index_text(row["title"], row["content"], row["notes"], row["source"]),
                )
                for row in rows
            ],
        )

    def rebuild_search_index(self) -> None:
        with closing(self.connect()) as connection:
            self._rebuild_fts_locked(connection)
            connection.commit()

    # ------------------------------------------------------------------
    # Articles
    # ------------------------------------------------------------------
    def upsert_article(self, article: dict[str, Any]) -> tuple[int, bool]:
        """Insert an article and its tags. Returns (article_id, was_created)."""

        title = _normalized_text(str(article.get("title") or "未命名文章"))[:300]
        link = canonicalize_link(str(article.get("url") or ""))
        if not link:
            raise ValueError("Article link is required")
        content = str(article.get("content") or "").strip()
        if not content:
            raise ValueError("Article content is required")
        source = _normalized_text(str(article.get("source") or ""))[:160]
        author = _normalized_text(str(article.get("author") or ""))[:160]
        published_at = _normalized_text(str(article.get("published_at") or ""))[:40]
        excerpt = _normalized_text(str(article.get("excerpt") or content))[:260]
        tags = [self._clean_tag(tag) for tag in article.get("tags", [])]
        tags = list(dict.fromkeys(tag for tag in tags if tag))
        timestamp = _now_local()
        digest = _content_digest(title, content)

        with closing(self.connect()) as connection:
            existing = connection.execute(
                "SELECT id FROM articles WHERE url = ?",
                (link,),
            ).fetchone()
            if existing:
                return int(existing["id"]), False
            cursor = connection.execute(
                """
                INSERT INTO articles (
                    title, url, source, author, published_at, collected_at, updated_at,
                    content, excerpt, notes, reading_status, is_starred, is_sample, content_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', 0, ?, ?, ?)
                """,
                (
                    title,
                    link,
                    source,
                    author,
                    published_at,
                    timestamp,
                    timestamp,
                    content,
                    excerpt,
                    int(bool(article.get("is_starred", False))),
                    int(bool(article.get("is_sample", False))),
                    digest,
                ),
            )
            article_id = int(cursor.lastrowid)
            self._write_fts(connection, article_id)
            self._set_tags_locked(connection, article_id, tags)
            connection.commit()
            return article_id, True

    def seed_samples(self) -> tuple[int, int]:
        """Insert the built-in samples. Returns (inserted_count, total_sample_count)."""

        inserted = 0
        for sample in sample_articles():
            payload = dict(sample)
            payload["is_sample"] = True
            _, created = self.upsert_article(payload)
            inserted += int(created)
        total = self.execute_scalar("SELECT COUNT(*) FROM articles WHERE is_sample = 1")
        return inserted, int(total)

    def seed_morning_edition(self) -> tuple[int, int]:
        """Add the three long-form starter pieces without touching existing collections."""

        inserted = 0
        for article in morning_edition_articles():
            _, created = self.upsert_article(article)
            inserted += int(created)
        total = 0
        for article in morning_edition_articles():
            if self.article_exists_by_url(article["url"]):
                total += 1
        return inserted, total

    def get_article(self, article_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM articles WHERE id = ?",
                (int(article_id),),
            ).fetchone()
            if not row:
                return None
            article = dict(row)
            article["is_starred"] = bool(article["is_starred"])
            article["reading_status"] = int(article["reading_status"])
            article["is_read"] = bool(article["reading_status"])
            article["is_sample"] = bool(article["is_sample"])
            article["is_archived"] = bool(article["is_archived"])
            article["tags"] = [
                tag["name"]
                for tag in connection.execute(
                    """
                    SELECT t.name FROM tags t
                    JOIN article_tags at ON at.tag_id = t.id
                    WHERE at.article_id = ?
                    ORDER BY t.name COLLATE NOCASE
                    """,
                    (int(article_id),),
                ).fetchall()
            ]
            return article

    def get_article_by_url(self, link: str) -> dict[str, Any] | None:
        canonical = canonicalize_link(link)
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT id FROM articles WHERE url = ?", (canonical,)).fetchone()
        return self.get_article(int(row["id"])) if row else None

    def article_exists_by_url(self, link: str) -> bool:
        canonical = canonicalize_link(link)
        if not canonical:
            return False
        return bool(self.execute_scalar("SELECT COUNT(*) FROM articles WHERE url = ?", (canonical,)))

    def all_urls(self) -> set[str]:
        with closing(self.connect()) as connection:
            return {row["url"] for row in connection.execute("SELECT url FROM articles")}

    def list_articles(
        self,
        category: str = "all",
        tag: str | None = None,
        limit: int = 500,
        include_archived: bool = False,
    ) -> list[dict[str, Any]]:
        params: list[Any] = []
        joins = ""
        where: list[str] = []
        if category == "archive":
            where.append("a.is_archived = 1")
        else:
            if not include_archived:
                where.append("a.is_archived = 0")
        if category == "today":
            where.append("substr(a.collected_at, 1, 10) = ?")
            params.append(datetime.now().astimezone().date().isoformat())
        elif category == "unread":
            where.append("a.reading_status = 0")
        elif category == "starred":
            where.append("a.is_starred = 1")
        elif category == "tag" and tag:
            joins = (
                " JOIN article_tags at_filter ON at_filter.article_id = a.id"
                " JOIN tags t_filter ON t_filter.id = at_filter.tag_id"
            )
            where.append("t_filter.name = ? COLLATE NOCASE")
            params.append(tag)
        where_sql = (" WHERE " + " AND ".join(where)) if where else ""
        params.append(max(1, int(limit)))
        query = f"""
            SELECT a.*
            FROM articles a
            {joins}
            {where_sql}
            ORDER BY a.collected_at DESC, a.id DESC
            LIMIT ?
        """
        rows = self._fetch_all_with_tags(query, params)
        return rows

    def _fetch_all_with_tags(self, query: str, params: Iterable[Any]) -> list[dict[str, Any]]:
        with closing(self.connect()) as connection:
            rows = [dict(row) for row in connection.execute(query, tuple(params)).fetchall()]
            if not rows:
                return []
            ids = [int(row["id"]) for row in rows]
            placeholders = ",".join("?" for _ in ids)
            tag_rows = connection.execute(
                f"""
                SELECT at.article_id, t.name
                FROM article_tags at JOIN tags t ON t.id = at.tag_id
                WHERE at.article_id IN ({placeholders})
                ORDER BY t.name COLLATE NOCASE
                """,
                ids,
            ).fetchall()
            tags_by_article: dict[int, list[str]] = defaultdict(list)
            for tag_row in tag_rows:
                tags_by_article[int(tag_row["article_id"])].append(tag_row["name"])
        for row in rows:
            row["is_starred"] = bool(row["is_starred"])
            row["is_read"] = bool(row["reading_status"])
            row["is_sample"] = bool(row["is_sample"])
            row["is_archived"] = bool(row["is_archived"])
            row["tags"] = tags_by_article.get(int(row["id"]), [])
        return rows

    def update_article(self, article_id: int, **fields: Any) -> None:
        allowed = {"title", "reading_status", "is_starred", "notes"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return
        if "reading_status" in updates:
            updates["reading_status"] = int(bool(updates["reading_status"]))
        if "is_starred" in updates:
            updates["is_starred"] = int(bool(updates["is_starred"]))
        if "notes" in updates:
            updates["notes"] = str(updates["notes"] or "")
        if "title" in updates:
            updates["title"] = _normalized_text(str(updates["title"]))[:300] or "未命名文章"
        updates["updated_at"] = _now_local()
        assignments = ", ".join(f"{column} = ?" for column in updates)
        values = list(updates.values()) + [int(article_id)]
        with closing(self.connect()) as connection:
            connection.execute(f"UPDATE articles SET {assignments} WHERE id = ?", values)
            if "notes" in updates or "title" in updates:
                self._write_fts(connection, int(article_id))
            connection.commit()

    def save_notes(self, article_id: int, notes: str) -> None:
        self.update_article(article_id, notes=notes)

    def set_read(self, article_id: int, is_read: bool) -> None:
        self.update_article(article_id, reading_status=is_read)

    def set_starred(self, article_id: int, is_starred: bool) -> None:
        self.update_article(article_id, is_starred=is_starred)

    def delete_article(self, article_id: int) -> bool:
        with closing(self.connect()) as connection:
            cursor = connection.execute("DELETE FROM articles WHERE id = ?", (int(article_id),))
            connection.commit()
            return cursor.rowcount > 0

    def _set_tags_locked(
        self,
        connection: sqlite3.Connection,
        article_id: int,
        tags: Iterable[str],
    ) -> None:
        connection.execute("DELETE FROM article_tags WHERE article_id = ?", (article_id,))
        for tag in tags:
            connection.execute("INSERT OR IGNORE INTO tags(name) VALUES (?)", (tag,))
            tag_id = connection.execute(
                "SELECT id FROM tags WHERE name = ? COLLATE NOCASE",
                (tag,),
            ).fetchone()["id"]
            connection.execute(
                "INSERT OR IGNORE INTO article_tags(article_id, tag_id) VALUES (?, ?)",
                (article_id, tag_id),
            )
        connection.execute(
            """
            DELETE FROM tags
            WHERE NOT EXISTS (
                SELECT 1 FROM article_tags at WHERE at.tag_id = tags.id
            )
            """
        )

    @staticmethod
    def _clean_tag(tag: Any) -> str:
        value = _normalized_text(str(tag or "")).strip("#")
        return value[:30]

    def list_tags(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """
                SELECT t.id, t.name, COUNT(at.article_id) AS count
                FROM tags t
                JOIN article_tags at ON at.tag_id = t.id
                JOIN articles a ON a.id = at.article_id AND a.is_archived = 0
                GROUP BY t.id, t.name
                HAVING COUNT(at.article_id) > 0
                ORDER BY count DESC, t.name COLLATE NOCASE
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def counts(self) -> dict[str, int]:
        today = datetime.now().astimezone().date().isoformat()
        with closing(self.connect()) as connection:
            row = connection.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN is_archived = 0 THEN 1 ELSE 0 END), 0) AS all_count,
                    COALESCE(SUM(CASE WHEN is_archived = 0 AND reading_status = 0 THEN 1 ELSE 0 END), 0) AS unread_count,
                    COALESCE(SUM(CASE WHEN is_archived = 0 AND is_starred = 1 THEN 1 ELSE 0 END), 0) AS starred_count,
                    COALESCE(SUM(CASE WHEN is_archived = 0 AND substr(collected_at, 1, 10) = ? THEN 1 ELSE 0 END), 0) AS today_count,
                    COALESCE(SUM(CASE WHEN is_archived = 1 THEN 1 ELSE 0 END), 0) AS archive_count
                FROM articles
                """,
                (today,),
            ).fetchone()
        return {
            "all": int(row["all_count"] or 0),
            "unread": int(row["unread_count"] or 0),
            "starred": int(row["starred_count"] or 0),
            "today": int(row["today_count"] or 0),
            "archive": int(row["archive_count"] or 0),
        }

    def archive_stale_unread(
        self,
        days: int = 7,
        source_names: Iterable[str] | None = None,
        now: datetime | None = None,
    ) -> int:
        """Quietly archive ordinary pushed articles unread for more than ``days`` days."""

        current = now or datetime.now().astimezone()
        if current.tzinfo is None:
            current = current.astimezone()
        cutoff = (current - timedelta(days=max(1, int(days)))).isoformat(timespec="seconds")
        archived_at = current.isoformat(timespec="seconds")
        source_list = [
            name.strip().casefold() for name in (source_names or []) if name and name.strip()
        ]
        source_clause = ""
        params: list[Any] = [archived_at, archived_at, cutoff]
        if source_list:
            placeholders = ",".join("?" for _ in source_list)
            source_clause = f" OR lower(a.source) IN ({placeholders})"
            params.extend(source_list)
        sql = f"""
            UPDATE articles AS a
            SET is_archived = 1, archived_at = ?, updated_at = ?
            WHERE a.is_archived = 0
              AND a.reading_status = 0
              AND a.is_starred = 0
              AND a.is_sample = 0
              AND trim(a.notes) = ''
              AND a.collected_at < ?
              AND a.url NOT LIKE 'manual:%'
              AND a.url NOT LIKE 'local:%'
              AND NOT EXISTS (
                  SELECT 1
                  FROM article_tags at
                  JOIN tags t ON t.id = at.tag_id
                  WHERE at.article_id = a.id
                    AND t.name IN ('晨间特辑', '手动粘贴', '本地导入')
              )
              AND (
                  EXISTS (
                      SELECT 1
                      FROM article_tags at2
                      JOIN tags t2 ON t2.id = at2.tag_id
                      WHERE at2.article_id = a.id
                        AND t2.name IN ('脑力热身', '英文语感', '灵感美学')
                  )
                  {source_clause}
              )
        """
        with closing(self.connect()) as connection:
            cursor = connection.execute(sql, params)
            connection.commit()
            return int(cursor.rowcount or 0)

    # ------------------------------------------------------------------
    # Morning 30-minute board and daily energy
    # ------------------------------------------------------------------
    @staticmethod
    def _day_key(day: str | None = None) -> str:
        return day or datetime.now().astimezone().date().isoformat()

    def daily_energy_minutes(self, day: str | None = None) -> float:
        day_key = self._day_key(day)
        value = self.execute_scalar(
            "SELECT COALESCE(SUM(minutes), 0) FROM daily_energy WHERE day = ?",
            (day_key,),
        )
        return round(float(value or 0), 1)

    def daily_energy_article_ids(self, day: str | None = None) -> set[int]:
        day_key = self._day_key(day)
        with closing(self.connect()) as connection:
            return {
                int(row["article_id"])
                for row in connection.execute(
                    "SELECT article_id FROM daily_energy WHERE day = ?",
                    (day_key,),
                ).fetchall()
            }

    def absorb_article(self, article_id: int, day: str | None = None) -> dict[str, Any]:
        """Mark an article read and advance today's energy once per article."""

        day_key = self._day_key(day)
        article = self.get_article(article_id)
        if not article:
            raise ValueError("Article does not exist")
        minutes = estimate_reading_minutes(article["content"])
        timestamp = _now_local()
        with closing(self.connect()) as connection:
            connection.execute(
                "UPDATE articles SET reading_status = 1, updated_at = ? WHERE id = ?",
                (timestamp, int(article_id)),
            )
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO daily_energy(day, article_id, minutes, completed_at)
                VALUES (?, ?, ?, ?)
                """,
                (day_key, int(article_id), minutes, timestamp),
            )
            total = connection.execute(
                "SELECT COALESCE(SUM(minutes), 0) FROM daily_energy WHERE day = ?",
                (day_key,),
            ).fetchone()[0]
            connection.commit()
        return {
            "added": cursor.rowcount > 0,
            "minutes": minutes,
            "total_minutes": round(float(total or 0), 1),
            "day": day_key,
        }

    def get_or_create_morning_plan(
        self,
        day: str | None = None,
        source_categories: Mapping[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """Compatibility entry point; allocation lives in :mod:`core.briefing_engine`."""

        from core.briefing_engine import BriefingEngine

        return BriefingEngine(self).get_or_create_plan(
            day=day,
            source_categories=source_categories,
        )

    def execute_scalar(self, query: str, params: Iterable[Any] = ()) -> Any:
        with closing(self.connect()) as connection:
            row = connection.execute(query, tuple(params)).fetchone()
            return row[0] if row else None

    # ------------------------------------------------------------------
    # Full-text search, review and duplicate handling
    # ------------------------------------------------------------------
    def search(self, query: str, limit: int = 40) -> list[dict[str, Any]]:
        cleaned = _normalized_text(query)[:200]
        if not cleaned:
            return []
        limit = max(1, min(int(limit), 200))
        match_query = build_match_query(cleaned)
        results: list[dict[str, Any]] = []
        fts_failed = False
        try:
            if match_query:
                with closing(self.connect()) as connection:
                    rows = connection.execute(
                        """
                        SELECT a.*, bm25(articles_fts) AS rank_value
                        FROM articles_fts
                        JOIN articles a ON a.id = articles_fts.rowid
                        WHERE articles_fts MATCH ?
                        ORDER BY rank_value, a.collected_at DESC
                        LIMIT ?
                        """,
                        (match_query, limit),
                    ).fetchall()
                    results = self._decorate_search_rows(connection, rows, cleaned)
        except sqlite3.OperationalError:
            fts_failed = True

        if fts_failed or not results:
            like_rows = self._like_search(cleaned, limit)
            existing = {int(row["id"]) for row in results}
            results.extend(row for row in like_rows if int(row["id"]) not in existing)
        return results[:limit]

    def _like_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        pieces = [piece for piece in re.split(r"\s+", query) if piece][:8]
        if not pieces:
            return []
        conditions = []
        params: list[Any] = []
        for piece in pieces:
            pattern = f"%{piece}%"
            conditions.append(
                "(a.title LIKE ? ESCAPE '\\' OR a.content LIKE ? ESCAPE '\\' "
                "OR a.notes LIKE ? ESCAPE '\\' OR a.source LIKE ? ESCAPE '\\')"
            )
            params.extend([pattern] * 4)
        sql = f"""
            SELECT a.*
            FROM articles a
            WHERE {' AND '.join(conditions)}
            ORDER BY a.collected_at DESC
            LIMIT ?
        """
        params.append(limit)
        with closing(self.connect()) as connection:
            rows = connection.execute(sql, params).fetchall()
            return self._decorate_search_rows(connection, rows, query)

    def _decorate_search_rows(
        self,
        connection: sqlite3.Connection,
        rows: Iterable[sqlite3.Row],
        query: str,
    ) -> list[dict[str, Any]]:
        output: list[dict[str, Any]] = []
        raw_rows = list(rows)
        if not raw_rows:
            return output
        ids = [int(row["id"]) for row in raw_rows]
        placeholders = ",".join("?" for _ in ids)
        tag_rows = connection.execute(
            f"""
            SELECT at.article_id, t.name
            FROM article_tags at JOIN tags t ON t.id = at.tag_id
            WHERE at.article_id IN ({placeholders})
            """,
            ids,
        ).fetchall()
        tags_by_article: dict[int, list[str]] = defaultdict(list)
        for tag_row in tag_rows:
            tags_by_article[int(tag_row["article_id"])].append(tag_row["name"])
        terms = [part for part in re.split(r"\s+", query) if part]
        for row in raw_rows:
            article = dict(row)
            article["is_starred"] = bool(article["is_starred"])
            article["is_read"] = bool(article["reading_status"])
            article["is_sample"] = bool(article["is_sample"])
            article["tags"] = tags_by_article.get(int(article["id"]), [])
            article["snippet"] = self._make_snippet(
                f"{article['title']}\n{article['content']}\n{article['notes']}",
                terms,
            )
            output.append(article)
        return output

    @staticmethod
    def _make_snippet(text: str, terms: list[str], radius: int = 52) -> str:
        compact = re.sub(r"\s+", " ", text or "").strip()
        lowered = compact.lower()
        position = -1
        for term in terms:
            found = lowered.find(term.lower())
            if found >= 0 and (position < 0 or found < position):
                position = found
        if position < 0:
            return compact[: radius * 2] + ("…" if len(compact) > radius * 2 else "")
        start = max(0, position - radius)
        end = min(len(compact), position + len(terms[0]) + radius)
        prefix = "…" if start > 0 else ""
        suffix = "…" if end < len(compact) else ""
        return prefix + compact[start:end].strip() + suffix

    def pick_review_article(
        self,
        exclude_id: int | None = None,
        random_source: random.Random | None = None,
    ) -> dict[str, Any] | None:
        rng = random_source or random.Random()
        articles = self.list_articles("all")
        if exclude_id is not None and len(articles) > 1:
            articles = [article for article in articles if int(article["id"]) != int(exclude_id)]
        if not articles:
            return None
        weights = []
        for article in articles:
            weight = 1.0
            if article["is_starred"]:
                weight += 4.0
            if article["notes"].strip():
                weight += 2.5 + min(len(article["notes"]) / 500.0, 2.0)
            weight += min(len(article["content"]) / 1800.0, 1.5)
            weights.append(weight)
        chosen = rng.choices(articles, weights=weights, k=1)[0]
        return self.get_article(int(chosen["id"]))

    def find_duplicate_groups(self) -> list[dict[str, Any]]:
        """Find likely duplicates by normalized full text, then by title."""

        articles = self.list_articles("all", limit=100000)
        used: set[int] = set()
        groups: list[dict[str, Any]] = []

        def keep_key(article: dict[str, Any]) -> tuple[Any, ...]:
            return (
                int(bool(article["is_starred"])),
                len(article["notes"].strip()),
                len(article["content"]),
                -int(article["id"]),
            )

        by_content: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for article in articles:
            if len(article["content"].strip()) >= 80:
                digest = _body_digest(article["content"])
                by_content[digest].append(article)
        for members in by_content.values():
            if len(members) < 2:
                continue
            ordered = sorted(members, key=keep_key, reverse=True)
            groups.append({"keep": ordered[0], "duplicates": ordered[1:]})
            used.update(int(member["id"]) for member in members)

        by_title: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for article in articles:
            if int(article["id"]) in used:
                continue
            key = _title_digest(article["title"])
            if key:
                by_title[key].append(article)
        for members in by_title.values():
            if len(members) < 2:
                continue
            ordered = sorted(members, key=keep_key, reverse=True)
            groups.append({"keep": ordered[0], "duplicates": ordered[1:]})
        return groups

    def remove_duplicates(self, groups: list[dict[str, Any]]) -> int:
        duplicate_ids = [
            int(item["id"])
            for group in groups
            for item in group.get("duplicates", [])
        ]
        if not duplicate_ids:
            return 0
        placeholders = ",".join("?" for _ in duplicate_ids)
        with closing(self.connect()) as connection:
            cursor = connection.execute(
                f"DELETE FROM articles WHERE id IN ({placeholders})",
                duplicate_ids,
            )
            connection.commit()
            return cursor.rowcount

    def keyword_documents(self) -> list[dict[str, Any]]:
        return self.list_articles("all", limit=100000)

    # ------------------------------------------------------------------
    # Backup and maintenance
    # ------------------------------------------------------------------
    def backup(self, target_path: str | Path) -> Path:
        target = Path(target_path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        if target == self.db_path:
            raise ValueError("Backup target must differ from the live database")
        if target.exists():
            target.unlink()
        with closing(self.connect()) as source:
            with closing(sqlite3.connect(str(target))) as destination:
                source.backup(destination)
                destination.commit()
        return target

    def database_size_bytes(self) -> int:
        return self.db_path.stat().st_size if self.db_path.exists() else 0
