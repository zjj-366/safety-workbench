"""主题专题提取：按主题关键词聚合相关更新资料，生成专题档案。

匹配策略：
  1) 关键词本身（标题/文号/主题标签/摘要/正文）
  2) 主题词典扩展：若关键词命中内置主题（或与主题名互含），自动扩展该主题全部同义词
  3) jieba 切词补充
  打分：标题×5 主题×4 文号×3 摘要×2 正文×1，按分数+风险排序。
"""
from __future__ import annotations

import json
import re
from collections import Counter

from app.db import query
from app.pipeline.relevance import THEME_KEYWORDS

# 内置专题预设（常用安全主题快捷入口）
TOPIC_PRESETS: list[str] = [
    "危险化学品", "有限空间", "粉尘防爆", "动火作业", "高处作业",
    "矿山安全", "消防安全", "特种设备", "安全培训", "应急预案",
    "重大危险源", "职业健康", "安全生产标准化",
]

# 匹配正文时截断长度（控制耗时）
_TEXT_WINDOW = 5000

_RISK_ORDER = {"高": 0, "中": 1, "低": 2}


def _loads(v):
    if not v:
        return []
    try:
        return json.loads(v)
    except Exception:
        return []


def expand_terms(kw: str) -> list[str]:
    """把关键词扩展为匹配词表：本身 + 命中主题的同义词。

    扩展策略（保证精度）：
    - 关键词与主题名互含（如"矿山安全""工贸"）→ 视为整主题检索，扩展全部同义词
    - 仅命中某个同义词（如"粉尘"→"粉尘涉爆"、"有限空间"）→ 只加该同义词本身，
      避免把同主题无关词（冶金/建材/机械…）全部拉入导致结果过泛
    """
    kw = (kw or "").strip()
    if not kw:
        return []
    terms = [kw]
    for theme, syns in THEME_KEYWORDS.items():
        if kw in theme or theme in kw:
            terms.append(theme)
            terms.extend(syns)
        else:
            for s in syns:
                if len(s) >= 2 and (kw in s or s in kw) and s not in terms:
                    terms.append(s)
    # jieba 补充切词（长词优先）
    try:
        import jieba
        for w in jieba.cut_for_search(kw):
            w = w.strip()
            if len(w) >= 2 and w not in terms:
                terms.append(w)
    except Exception:
        pass
    # 去重 + 去过短词
    seen: list[str] = []
    for t in terms:
        if t and t not in seen and (len(t) >= 2 or t == kw):
            seen.append(t)
    return seen[:40]


def _doc_matches(row: dict, terms: list[str]) -> tuple[bool, int]:
    title = (row.get("title") or "").lower()
    doc_no = (row.get("doc_no") or "").lower()
    summary = (row.get("summary") or "").lower()
    text = ((row.get("full_text") or row.get("raw_excerpt") or "")[:_TEXT_WINDOW]).lower()
    themes_str = " ".join(_loads(row.get("themes"))).lower()
    hit, score = False, 0
    for t in terms:
        tl = t.lower()
        if not tl:
            continue
        if tl in title:
            score += 5
            hit = True
        if tl in themes_str:
            score += 4
            hit = True
        if doc_no and tl in doc_no:
            score += 3
            hit = True
        if tl in summary:
            score += 2
            hit = True
        if tl in text:
            score += 1
            hit = True
    return hit, score


def _norm_action(a: str) -> str:
    return re.sub(r"[\s，。；、·]+", "", str(a))[:24]


def topic_digest(kw: str, days: int | None = None, limit: int = 300) -> dict:
    """提取某主题下的相关更新资料并聚合为专题档案。"""
    kw = (kw or "").strip()
    if not kw:
        return {"keyword": "", "terms": [], "total": 0, "docs": [], "agg": {},
                "presets": TOPIC_PRESETS}

    terms = expand_terms(kw)

    sql = """SELECT d.id, d.title, d.doc_no, d.doc_type, d.status, d.issuer, d.region,
                    d.pub_date, d.effect_date, d.risk_level, d.themes, d.source_url,
                    d.source_key, d.full_text, d.raw_excerpt,
                    a.summary, a.key_points, a.actions, a.impact_industries,
                    a.impact_roles, a.impact_scope, a.risk_basis
             FROM documents d LEFT JOIN analyses a ON a.document_id = d.id
             WHERE 1=1"""
    params: list = []
    if days:
        sql += " AND d.pub_date >= date('now', ?)"
        params.append(f"-{int(days)} days")
    sql += " ORDER BY d.pub_date DESC, d.id DESC"
    rows = [dict(r) for r in query(sql, params)]

    scored: list[tuple[int, int, dict]] = []
    for r in rows:
        hit, score = _doc_matches(r, terms)
        if hit:
            scored.append((score, _RISK_ORDER.get(r.get("risk_level") or "低", 2), r))
    scored.sort(key=lambda x: (-x[0], x[1], (x[2].get("pub_date") or ""), ))
    scored = scored[:limit]

    docs = []
    risk_dist: Counter = Counter()
    industries: Counter = Counter()
    roles: Counter = Counter()
    actions: dict[str, dict] = {}
    key_points: list = []
    monthly: Counter = Counter()
    dates = []

    for _, _, r in scored:
        kp = _loads(r.get("key_points"))
        acts = _loads(r.get("actions"))
        inds = _loads(r.get("impact_industries"))
        rls = _loads(r.get("impact_roles"))
        risk = r.get("risk_level") or "低"
        risk_dist[risk] += 1
        industries.update([i for i in inds if i])
        roles.update([x for x in rls if x])
        if r.get("pub_date"):
            monthly[r["pub_date"][:7]] += 1
            dates.append(r["pub_date"][:10])
        for a in acts:
            key = _norm_action(a)
            if not key:
                continue
            if key not in actions:
                actions[key] = {"text": a, "count": 0,
                                "risk": risk, "docs": []}
            actions[key]["count"] += 1
            if r["id"] not in actions[key]["docs"]:
                actions[key]["docs"].append(r["id"])
            # 高风险的动作排前
            actions[key]["_w"] = min(_RISK_ORDER.get(risk, 2),
                                     actions[key].get("_w", 2))
        for p in kp:
            if len(key_points) < 14:
                item = p if isinstance(p, dict) else {"content": str(p)}
                if item.get("content") and all(item["content"] != x.get("content") for x in key_points):
                    item = dict(item, doc_id=r["id"], doc_title=r["title"])
                    key_points.append(item)

        docs.append({
            "id": r["id"], "title": r["title"], "doc_no": r["doc_no"] or "",
            "doc_type": r["doc_type"] or "", "status": r["status"] or "",
            "issuer": r["issuer"] or "", "region": r["region"] or "",
            "pub_date": r["pub_date"] or "", "effect_date": r["effect_date"] or "",
            "risk_level": risk, "themes": _loads(r.get("themes")),
            "source_url": r["source_url"] or "", "source_key": r["source_key"] or "",
            "summary": r.get("summary") or "",
            "impact_scope": r.get("impact_scope") or "",
        })

    action_list = sorted(actions.values(),
                         key=lambda x: (x.get("_w", 2), -x["count"]))[:15]
    for a in action_list:
        a.pop("_w", None)

    agg = {
        "risk_dist": {k: risk_dist.get(k, 0) for k in ("高", "中", "低")},
        "top_industries": [{"name": k, "count": v}
                           for k, v in industries.most_common(10)],
        "top_roles": [{"name": k, "count": v} for k, v in roles.most_common(8)],
        "actions": action_list,
        "key_points": key_points,
        "monthly": [{"month": k, "count": v} for k, v in sorted(monthly.items())[-12:]],
        "date_min": min(dates) if dates else "",
        "date_max": max(dates) if dates else "",
        "by_type": dict(Counter(d["doc_type"] for d in docs)),
    }
    return {"keyword": kw, "terms": terms, "total": len(docs),
            "docs": docs, "agg": agg, "presets": TOPIC_PRESETS}
