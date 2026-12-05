"""条文要点抽取：生效日期、适用范围、义务条款、处罚条款、时限要求。

全部基于原文正则与句子抽取，可追溯、可解释，不编造。
"""
from __future__ import annotations

import re

# ============ 句子切分 ============
_SENT_SPLIT = re.compile(r"(?<=[。；！？])")


def split_sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = _SENT_SPLIT.split(text)
    return [p.strip() for p in parts if p and p.strip()]


# ============ 正则库 ============
RE_EFFECT_DATE = [
    re.compile(r"自\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日起(?:施行|实施|生效)"),
    re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日起(?:施行|实施|生效)"),
    re.compile(r"(?:施行|实施)日期[：:]\s*(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})"),
    re.compile(r"自\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})\s*起(?:施行|实施|生效)"),
]

RE_SCOPE = re.compile(r"(适用于|本规定适用于|本标准适用于|本办法适用于|适用范[围畴]|在中华人民共和国境内|本规范适用于)")

RE_OBLIGATION = re.compile(r"(应当|必须|不得|禁止|严禁|应按照|需要|须)")

RE_PENALTY = re.compile(r"(责令|罚款|处罚|吊销|没收|警告|追究|法律责任|行政处罚|停产停业|取缔|处分)")

RE_DEADLINE = re.compile(r"(限期|逾期|(\d{1,3})\s*(?:个)?(?:工作日|日|天|月|年)内|前完成|届满)")

RE_REVISION = re.compile(r"(修订|修正|修改|废止|代替|取代|重新制定)")

RE_PUBLISH = re.compile(r"((?:现予公布|予以公布|现予以发布|批准发布))")

RE_INTERVAL = re.compile(r"(每(?:年|季|月|周|半年|\d+个月))\s*[^。；]{0,20}(?:至少)?\s*(?:进行|开展|检查|检测|检验|评估|演练)")


def _fmt_date(m: re.Match) -> str:
    try:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    except (ValueError, IndexError):
        return ""


def extract_effect_date(text: str, fallback: str | None = None) -> str | None:
    for pat in RE_EFFECT_DATE:
        m = pat.search(text or "")
        if m:
            d = _fmt_date(m)
            if d:
                return d
    return fallback


def extract_scope(text: str, limit: int = 3) -> list[str]:
    """适用范围句。"""
    out: list[str] = []
    for s in split_sentences(text):
        if RE_SCOPE.search(s) and 10 <= len(s) <= 300:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def extract_obligations(text: str, limit: int = 8) -> list[str]:
    """义务条款：含 应当/必须/不得 的句子。"""
    out: list[str] = []
    seen: set[str] = set()
    for s in split_sentences(text):
        if len(s) < 12 or len(s) > 400:
            continue
        if not RE_OBLIGATION.search(s):
            continue
        key = s[:30]
        if key in seen:
            continue
        seen.add(key)
        out.append(s)
        if len(out) >= limit:
            break
    return out


def extract_penalties(text: str, limit: int = 5) -> list[str]:
    out: list[str] = []
    for s in split_sentences(text):
        if 12 <= len(s) <= 400 and RE_PENALTY.search(s):
            out.append(s)
        if len(out) >= limit:
            break
    return out


def extract_deadlines(text: str, limit: int = 5) -> list[str]:
    out: list[str] = []
    for s in split_sentences(text):
        if 8 <= len(s) <= 300 and RE_DEADLINE.search(s):
            out.append(s)
        if len(out) >= limit:
            break
    return out


def extract_intervals(text: str, limit: int = 4) -> list[str]:
    """周期性要求：如"每半年至少进行一次演练"。"""
    out: list[str] = []
    for s in split_sentences(text):
        if 8 <= len(s) <= 300 and RE_INTERVAL.search(s):
            out.append(s)
        if len(out) >= limit:
            break
    return out


def extract_purpose_sentences(text: str, limit: int = 6) -> list[str]:
    """背景/目的句：出台动因的直接证据。
    覆盖"为…，制定本…"、"针对…"、"吸取…教训"、"落实…要求"等句式。
    会过滤掉标题碎片等非实质性句子。
    """
    out: list[str] = []
    seen: set[str] = set()

    # 强信号：制定目的
    strong = re.compile(r"(为(?:了)?[^。；]{4,80}?(?:制定|规范|加强|保障|促进|提高|预防|减少|遏制))")
    weak = re.compile(r"(针对|落实|贯彻|汲取|吸取|结合[^。；]{0,20}(?:要求|精神)|根据《|依据《|"
                      r"事故|教训|形势|存在问题|突出问题|专项行动|专项整治|国务院安委会|重要指示|批示)")

    for s in split_sentences(text):
        s = s.strip()
        if not (10 <= len(s) <= 400):
            continue
        # 必须是完整句子：以句末标点结尾，或以"："引导下文
        if not (s.endswith(("。", "；", "！", "？", "："))):
            continue
        if strong.search(s) or weak.search(s):
            key = s[:26]
            if key in seen:
                continue
            seen.add(key)
            out.append(s)
        if len(out) >= limit:
            break
    return out


def extract_key_points(text: str, limit: int = 10) -> list[dict]:
    """提取结构化条文要点，带类型标签，供台账 requirement 字段使用。"""
    points: list[dict] = []
    seen: set[str] = set()

    def add(kind: str, content: str, weight: int):
        key = content[:30]
        if key in seen:
            return
        seen.add(key)
        points.append({"type": kind, "content": content, "weight": weight})

    for s in extract_scope(text, 3):
        add("适用范围", s, 5)
    for s in extract_deadlines(text, 4):
        add("时限要求", s, 5)
    for s in extract_intervals(text, 3):
        add("周期要求", s, 4)
    for s in extract_penalties(text, 3):
        add("法律责任", s, 4)
    for s in extract_obligations(text, 8):
        add("义务条款", s, 3)

    points.sort(key=lambda x: -x["weight"])
    return points[:limit]


def extract_all(doc: dict) -> dict:
    """对一篇文档做全量抽取。"""
    text = doc.get("full_text") or doc.get("raw_excerpt") or ""
    title = doc.get("title") or ""
    blob = f"{title}\n{text}"

    effect = extract_effect_date(blob, doc.get("effect_date"))
    return {
        "effect_date": effect,
        "scope": extract_scope(blob),
        "obligations": extract_obligations(text, 8),
        "penalties": extract_penalties(text, 5),
        "deadlines": extract_deadlines(text, 5),
        "intervals": extract_intervals(text, 4),
        "purpose": extract_purpose_sentences(blob, 6),
        "key_points": extract_key_points(text, 10),
        "has_penalty": bool(RE_PENALTY.search(text)),
        "has_deadline": bool(RE_DEADLINE.search(text)),
        "is_revision": bool(RE_REVISION.search(title)) or bool(RE_REVISION.search(text[:300])),
        "has_text": len(text) > 100,
    }
