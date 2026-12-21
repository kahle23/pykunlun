"""
翻译相关的纯规则文本处理。

不调用任何模型，只做三件确定性的事：判断一段文字要不要翻、加载术语表、
校验"原文-译文"对照（漏翻、受保护记号被改、术语不一致）。
翻译本身由调用方（对话里的模型或翻译引擎）完成，本模块只管翻译前后的规则检查。

默认值取的是"外文技术资料翻成中文"这个最常见的用法（目标语言 zh、数字与编码原样保留），但每一项都由调用方
说了算：目标语言和它的字符集、保留不翻的形态、受保护的记号、术语表的列与分隔符、对照条目的字段名。
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

# 目标语言 → 该语言独有文字的字符类。原文里出现目标语言的文字，视为已是目标语言、无需再翻。
# 拉丁字母系语言（英/法/德等）之间无法靠字符集区分，未列入：这类目标语言下本表不生效，要判就给 target_script。
_TARGET_SCRIPTS: dict[str, str] = {
    "zh": r"\u4e00-\u9fff\u3400-\u4dbf",
    "zh-hant": r"\u4e00-\u9fff\u3400-\u4dbf",
    "ja": r"\u3040-\u30ff\u4e00-\u9fff",
    "ko": r"\uac00-\ud7af\u1100-\u11ff\u3130-\u318f",
    "ru": r"\u0400-\u04ff",
    "kk": r"\u0400-\u04ff",
    "ar": r"\u0600-\u06ff",
    "ur": r"\u0600-\u06ff",
    "fa": r"\u0600-\u06ff",
    "ug": r"\u0600-\u06ff",
    "th": r"\u0e00-\u0e7f",
    "he": r"\u0590-\u05ff",
    "hi": r"\u0900-\u097f",
    "mr": r"\u0900-\u097f",
    "bn": r"\u0980-\u09ff",
    "ta": r"\u0b80-\u0bff",
    "te": r"\u0c00-\u0c7f",
    "gu": r"\u0a80-\u0aff",
    "my": r"\u1000-\u109f",
    "km": r"\u1780-\u17ff",
    "bo": r"\u0f00-\u0fff",
    "mn": r"\u1800-\u18af",
}

# 默认"保留不翻"的整串形态：纯数字与符号（至少含一个数字）、含数字的大写编码与料号、单个大写字母（表头 A/B 列号）。
# 全大写的普通词（如 TECHPACK）不算编码，照样要翻。
DEFAULT_KEEP_PATTERNS: tuple[str, ...] = (
    r"^(?=.*\d)[\d\s.,%+\-−–×xX*/=()（）\[\]【】#°:;~|\\<>′″]+$",
    r"^(?=.*\d)[A-Z0-9][A-Z0-9\-_./]*$|^[A-Z]$",
)

# 默认"受保护记号"：数字（含小数、千分位、百分号）与字母数字混合的编码。
# 译文里丢了或改了这些记号，check_translations 会报出来。
DEFAULT_PROTECT_PATTERNS: tuple[str, ...] = (
    r"\d+(?:[.,]\d+)*%?",
    r"[A-Za-z]+\d[\w.\-]*|\d+[A-Za-z]+[\w.\-]*",
)

# 对照条目各字段默认可接受的别名（按优先级）：编号、原文、译文。可用 field_keys 按字段覆盖。
DEFAULT_FIELD_KEYS: dict[str, tuple[str, ...]] = {
    "id": ("id", "key", "index"),
    "source": ("source", "src", "text", "original"),
    "target": ("target", "zh", "translation", "dst"),
}

# 文本归一函数：把待比对的文本压成"去掉空白、记号写法统一"的紧凑串。
_Fold = Callable[[str], str]


def _norm_target(target: str) -> str:
    """
    归一语言代码：小写，下划线换连字符。

    Args:
        target: 语言代码，如 ``zh``、``zh_CN``、``zh-Hant``。

    Returns:
        归一后的语言代码。
    """
    return target.strip().lower().replace("_", "-")


def _squash(text: str) -> str:
    """
    压缩文本用于记号比对：全角转半角、去掉数字里的千分位逗号、去掉全部空白。

    Args:
        text: 原始文本。

    Returns:
        压缩后的紧凑串，大小写保持不变。
    """
    norm = unicodedata.normalize("NFKC", text)
    norm = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", norm)
    return re.sub(r"\s+", "", norm)


def _fold(text: str) -> str:
    """
    压缩文本并转小写，用于不分大小写的比对。

    Args:
        text: 原始文本。

    Returns:
        小写的紧凑串。
    """
    return _squash(text).lower()


def _find(pair: Mapping[str, Any], keys: Sequence[str]) -> str | None:
    """
    按别名优先级从对照条目里取第一个存在且非 None 的字段值。

    Args:
        pair: 对照条目。
        keys: 字段别名，按优先级排列。

    Returns:
        字段值的字符串形式；全部缺失或均为 None 时返回 None。
    """
    for key in keys:
        value = pair.get(key)
        if value is not None:
            return str(value)
    return None


# region ======== 要不要翻 ========
def needs_translation(
    text: str,
    *,
    target: str = "zh",
    min_len: int = 2,
    keep_patterns: Sequence[str] = DEFAULT_KEEP_PATTERNS,
    target_script: str | None = None,
) -> bool:
    """
    判断一段文字是否需要翻译。

    空白、过短、已是目标语言、整串命中保留形态（纯数字、编码料号等）的都返回 False。
    是否"已是目标语言"按字符集判断，只对非拉丁字母系目标语言有效：内置表里查不到的语言，给 ``target_script``。

    Args:
        text: 待判断的原文。
        target: 目标语言代码；``target_script`` 为 None 时据此查字符类表，查不到则不做这项判断。
        min_len: 去掉首尾空白后的最短长度，短于它视为无需翻译。
        keep_patterns: 整串匹配（fullmatch）即保留不翻的正则；传空序列则关闭这项过滤。
        target_script: 目标语言文字的字符类（正则字符类内容，不含方括号）；
            给了就用它，覆盖按 ``target`` 查表的结果。

    Returns:
        需要翻译返回 True。
    """
    stripped = text.strip()
    if len(stripped) < min_len:
        return False

    script = target_script if target_script is not None else _TARGET_SCRIPTS.get(_norm_target(target))
    if script and re.search(f"[{script}]", stripped):
        return False

    return not any(re.fullmatch(p, stripped) for p in keep_patterns)


# endregion


# region ======== 术语表 ========
def load_glossary(
    path: str | Path,
    *,
    source_col: int = 0,
    target_col: int = 1,
    delimiter: str | None = None,
    comment: str = "#",
    encoding: str = "utf-8",
    skip_lines: int = 0,
) -> dict[str, str]:
    """
    从术语表文件加载术语，返回"原文术语 → 目标术语"。

    文件每行一条术语，是:func:`parse_glossary` 认的格式；本函数只多做了"读文件"这一步。
    行已经在内存里（接口返回的、调用方拼出来的）就直接用 :func:`parse_glossary`。

    Args:
        path: 术语表文件路径。
        source_col: 原文术语所在列，从 0 起。
        target_col: 目标术语所在列，从 0 起。
        delimiter: 列分隔符；为 None 时按行自动判断（制表符优先，其次逗号）。
        comment: 注释行前缀。
        encoding: 文件编码。
        skip_lines: 开头跳过几行，术语表带表头时用。

    Returns:
        术语字典，键为原文术语，值为目标术语；同一术语多次出现时后者覆盖前者。

    Raises:
        ValueError: 某行列数不足（缺原文列或目标列）或原文术语为空时抛出，错误信息带行号（按文件里的行号算）。
    """
    lines = Path(path).read_text(encoding=encoding).splitlines()
    return parse_glossary(
        lines, source_col=source_col, target_col=target_col, delimiter=delimiter, comment=comment, skip_lines=skip_lines
    )


def parse_glossary(
    lines: Iterable[str],
    *,
    source_col: int = 0,
    target_col: int = 1,
    delimiter: str | None = None,
    comment: str = "#",
    skip_lines: int = 0,
) -> dict[str, str]:
    """
    从一行一条术语的文本行里解析术语表，返回"原文术语 → 目标术语"。

    分隔符缺省自动判断：行内有制表符用制表符，否则用逗号。空行与以 ``comment`` 开头的行跳过。
    不处理带引号的 CSV（逗号包在引号里的那种），那种文件先用 ``csv`` 模块拆好列再自己组字典。

    Args:
        lines: 术语表的文本行；文件读出来的行、内存里的列表、生成器都行。
        source_col: 原文术语所在列，从 0 起。
        target_col: 目标术语所在列，从 0 起。
        delimiter: 列分隔符；为 None 时按行自动判断（制表符优先，其次逗号）。
        comment: 注释行前缀。
        skip_lines: 开头跳过几行，术语表带表头时用。

    Returns:
        术语字典，键为原文术语，值为目标术语；同一术语多次出现时后者覆盖前者。

    Raises:
        ValueError: 某行列数不足（缺原文列或目标列）或原文术语为空时抛出，错误信息带行号
            （``lines`` 里从 1 起的序号，跳过的行也计入）。
    """
    glossary: dict[str, str] = {}
    for lineno, raw in enumerate(lines, 1):
        if lineno <= skip_lines:
            continue
        line = raw.strip()
        if not line or line.startswith(comment):
            continue
        sep = delimiter if delimiter is not None else ("\t" if "\t" in line else ",")
        cols = [c.strip() for c in line.split(sep)]
        if len(cols) <= max(source_col, target_col) or not cols[source_col]:
            raise ValueError(f"术语表第 {lineno} 行列数不足或缺原文术语: {raw!r}")
        glossary[cols[source_col]] = cols[target_col]
    return glossary


# endregion


# region ======== 译文校验 ========
def check_translations(
    pairs: Iterable[Mapping[str, Any]],
    *,
    glossary: Mapping[str, str] | None = None,
    protect_patterns: Sequence[str] = DEFAULT_PROTECT_PATTERNS,
    ignore_patterns: Sequence[str] = (),
    target: str = "zh",
    case_sensitive: bool = False,
    field_keys: Mapping[str, Sequence[str]] | None = None,
) -> dict[str, Any]:
    """
    校验"原文-译文"对照，汇总漏翻、受保护记号被改、术语不一致三类问题。

    Args:
        pairs: 对照条目，每项含编号、原文、译文字段；字段名见 ``field_keys``，缺编号时按出现顺序的序号补。
        glossary: 术语表（原文术语 → 目标术语），通常来自 :func:`load_glossary`；为 None 时跳过术语检查。
        protect_patterns: 从原文里提取"受保护记号"的正则（findall）；译文里找不到对应记号即报出。
            单字符记号（如孤立的"5"）太容易被正常的单位换写吞掉，不参与检查；传空序列则关闭这项检查。
        ignore_patterns: 命中（fullmatch）即不保护的记号形态，如版本号、字母序号。
        target: 目标语言，用于判断"译文与原文相同"是否算漏翻。
        case_sensitive: 记号与术语比对是否区分大小写。
        field_keys: 对照条目的字段名，每个字段给一组按优先级排列的别名；可以写的键是 ``id`` / ``source`` /
            ``target``，给了的覆盖 :data:`DEFAULT_FIELD_KEYS` 里的同名项，没给的沿用默认。

    Returns:
        报告字典：``total`` 条目总数，``problem_count`` 有问题的条目数，``missing`` 无译文的编号，
        ``empty`` 译文为空白的编号，``unchanged`` 译文与原文相同且原文需要翻译的编号，
        ``token_mismatch`` 记号缺失明细（编号 + 缺失记号列表），``glossary`` 术语不一致明细。
    """
    keys: Mapping[str, Sequence[str]] = DEFAULT_FIELD_KEYS
    if field_keys:
        keys = {role: field_keys.get(role, default) for role, default in DEFAULT_FIELD_KEYS.items()}
    fold: _Fold = _squash if case_sensitive else _fold
    problem_ids: set[str] = set()
    missing: list[str] = []
    empty: list[str] = []
    unchanged: list[str] = []
    token_mismatch: list[dict[str, Any]] = []
    glossary_issues: list[dict[str, Any]] = []

    total = 0
    for index, pair in enumerate(pairs):
        total += 1
        item_id = _find(pair, keys["id"]) or str(index)
        source = (_find(pair, keys["source"]) or "").strip()
        raw_target = _find(pair, keys["target"])
        if raw_target is None:
            missing.append(item_id)
            problem_ids.add(item_id)
            continue
        translation = raw_target.strip()

        if not translation:
            empty.append(item_id)
            problem_ids.add(item_id)
            continue
        if translation == source and needs_translation(source, target=target):
            unchanged.append(item_id)
            problem_ids.add(item_id)

        lost = _lost_tokens(source, translation, protect_patterns, ignore_patterns, fold)
        if lost:
            token_mismatch.append({"id": item_id, "missing": lost})
            problem_ids.add(item_id)

        if glossary and _glossary_issues_for(source, translation, glossary, fold, item_id, glossary_issues):
            problem_ids.add(item_id)

    return {
        "total": total,
        "problem_count": len(problem_ids),
        "missing": missing,
        "empty": empty,
        "unchanged": unchanged,
        "token_mismatch": token_mismatch,
        "glossary": glossary_issues,
    }


def _lost_tokens(
    source: str,
    translation: str,
    protect_patterns: Sequence[str],
    ignore_patterns: Sequence[str],
    fold: _Fold,
) -> list[str]:
    """
    找出原文里译文没有保留的受保护记号。

    Args:
        source: 原文。
        translation: 译文。
        protect_patterns: 受保护记号的提取正则。
        ignore_patterns: 不保护的记号形态。
        fold: 文本归一函数。

    Returns:
        丢失或被改动的记号列表（保持原文中的写法，去重）。
    """
    folded_target = fold(translation)
    lost: list[str] = []
    seen: set[str] = set()
    for pattern in protect_patterns:
        for token in re.findall(pattern, source):
            folded = fold(token)
            if len(folded) < 2 or folded in seen:
                continue
            seen.add(folded)
            if not any(re.fullmatch(p, token) for p in ignore_patterns) and folded not in folded_target:
                lost.append(token)
    return lost


def _glossary_issues_for(
    source: str,
    translation: str,
    glossary: Mapping[str, str],
    fold: _Fold,
    item_id: str,
    issues: list[dict[str, Any]],
) -> bool:
    """
    检查一条译文是否遵守术语表，把不一致的条目追加到 ``issues``。

    Args:
        source: 原文。
        translation: 译文。
        glossary: 术语表。
        fold: 文本归一函数。
        item_id: 当前条目编号。
        issues: 收集问题的列表，就地追加。

    Returns:
        发现不一致返回 True。
    """
    folded_source = fold(source)
    folded_target = fold(translation)
    found = False
    for term, expected in glossary.items():
        if term and fold(term) in folded_source and fold(expected) not in folded_target:
            issues.append({"id": item_id, "term": term, "expected": expected})
            found = True
    return found


# endregion
