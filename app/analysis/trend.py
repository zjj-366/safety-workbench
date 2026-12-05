"""趋势汇总：按日/周聚合主题分布、环比变化、代表性文件。"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

from app.analysis.ai_provider import get_provider
from app.config import settings
from app.db import execute, query

# 主题贡献词（对标题做主题识别，复用 pipeline 的主题词典）
from app.pipeline.relevance import THEME_KEYWORDS


def _period_key(d: date, period: str) -> str:
    if period == "week":
        iso = d.isocalendar()
        return f"{iso[0]}-W{iso[1]:02d}"
    return d.isoformat()


def _prev_period_key(key: str, period: str) -> str:
    try:
        if period == "week":
            y, w = key.split("-W")
            d = date.fromisocalendar(int(y), int(w), 1) - timedelta(days=7)
            iso = d.isocalendar()
            return f"{iso[0]}-W{iso[1]:02d}"
        d = datetime.strptime(key, "%Y-%m-%d").date() - timedelta(days=1)
        return d.isoformat()
    except Exception:
        return ""


def _theme_of(title: str, themes_json: str | None) -> list[str]:
    tags = []
    if themes_json:
        try:
            tags = [t for t in json.loads(themes_json) if isinstance(t, str)]
        except Exception:
            tags = []
    # 只保留主题类标签（过滤掉"修订""强制性"这类属性标签）
    valid = [t for t in tags if t in THEME_KEYWORDS]
    if valid:
        return valid[:3]
    # 回退：重新按标题识别
    hits = [th for th, words in THEME_KEYWORDS.items() if any(w in title for w in words)]
    return hits[:3] or ["其他"]


def rebuild_trends(days: int | None = None) -> dict:
    """重建最近 N 天的日趋势与近 N 周的周趋势。"""
    days = days or int(settings.get("analysis.trend_keep_days", 180))
    since = (date.today() - timedelta(days=days)).isoformat()

    rows = query(
        """SELECT id, title, themes, pub_date, risk_level, doc_type, status, issuer
           FROM documents WHERE pub_date >= ? ORDER BY pub_date DESC""",
        (since,),
    )
    if not rows:
        return {"periods": 0, "themes": 0}

    # ---- 按日聚合 ----
    day_buckets: dict[str, list] = defaultdict(list)
    for r in rows:
        try:
            d = datetime.strptime(r["pub_date"][:10], "%Y-%m-%d").date()
        except Exception:
            continue
        day_buckets[d.isoformat()].append(dict(r))

    # ---- 按周聚合 ----
    week_buckets: dict[str, list] = defaultdict(list)
    for dk, items in day_buckets.items():
        wk = _period_key(datetime.strptime(dk, "%Y-%m-%d").date(), "week")
        week_buckets[wk].extend(items)

    total_themes = 0
    for period, buckets in (("day", day_buckets), ("week", week_buckets)):
        for key, items in buckets.items():
            total_themes += _write_period(period, key, items)

    return {"periods": len(day_buckets) + len(week_buckets), "themes": total_themes}


def _write_period(period: str, key: str, items: list[dict]) -> int:
    counter: Counter = Counter()
    by_theme: dict[str, list[dict]] = defaultdict(list)
    ind_counter: Counter = Counter()

    for it in items:
        for t in _theme_of(it["title"], it.get("themes")):
            counter[t] += 1
            by_theme[t].append(it)
        issuer = it.get("issuer") or ""
        if issuer:
            ind_counter[issuer[:20]] += 1

    # 环比
    prev_key = _prev_period_key(key, period)
    prev_counts: dict[str, int] = {}
    if prev_key:
        prev_rows = query(
            "SELECT theme, doc_count FROM trends WHERE period = ? AND period_key = ?",
            (period, prev_key),
        )
        prev_counts = {r["theme"]: r["doc_count"] for r in prev_rows}

    written = 0
    for theme, cnt in counter.most_common(12):
        docs = by_theme[theme]
        # 代表性文档：高风险优先，其次最新
        rank = {"高": 0, "中": 1, "低": 2, None: 3}
        docs_sorted = sorted(docs, key=lambda x: (rank.get(x.get("risk_level"), 3),
                                                  x.get("pub_date") or ""), reverse=False)
        top = [{"id": d["id"], "title": d["title"][:80], "risk": d.get("risk_level"),
                "pub_date": d.get("pub_date")} for d in docs_sorted[:5]]

        pv = prev_counts.get(theme, 0)
        if pv > 0:
            delta = (cnt - pv) / pv * 100
        else:
            delta = 100.0 if cnt > 0 and prev_key else 0.0

        summary = _theme_summary(theme, cnt, delta, period, key)

        execute(
            """INSERT INTO trends(period, period_key, theme, doc_count, delta_pct,
                   top_docs, industry_dist, summary)
               VALUES (?,?,?,?,?,?,?,?)
               ON CONFLICT(period, period_key, theme) DO UPDATE SET
                   doc_count=excluded.doc_count, delta_pct=excluded.delta_pct,
                   top_docs=excluded.top_docs, industry_dist=excluded.industry_dist,
                   summary=excluded.summary""",
            (period, key, theme, cnt, round(delta, 1),
             json.dumps(top, ensure_ascii=False),
             json.dumps(dict(ind_counter.most_common(8)), ensure_ascii=False),
             summary),
        )
        written += 1

    # AI 趋势总结（可选）
    provider = get_provider()
    if provider.available and counter:
        try:
            trend_payload = {
                "period_key": key,
                "themes": [{"theme": t, "doc_count": c} for t, c in counter.most_common(8)],
                "sample_titles": [it["title"][:70] for it in items[:10]],
            }
            text = provider.summarize_trend(trend_payload)
            if text:
                execute(
                    """INSERT INTO trends(period, period_key, theme, doc_count, summary)
                       VALUES (?,?,?,?,?)
                       ON CONFLICT(period, period_key, theme) DO UPDATE SET
                           summary=excluded.summary""",
                    (period, key, "__overall__", len(items), text),
                )
        except Exception:
            pass

    return written


def _theme_summary(theme: str, cnt: int, delta: float, period: str, key: str) -> str:
    unit = "本周" if period == "week" else "当日"
    if delta > 50:
        trend = f"较上一{'周' if period == 'week' else '日'}明显增加"
    elif delta > 0:
        trend = "较上期小幅增加"
    elif delta < -30:
        trend = "较上期明显减少"
    elif delta < 0:
        trend = "较上期小幅减少"
    else:
        trend = "与上期持平"
    return f"{unit}「{theme}」相关更新 {cnt} 项，{trend}。"
