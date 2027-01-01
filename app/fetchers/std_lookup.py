"""按标准号精确查询国家标准/行业标准（供 API 与命令行复用）。

覆盖两类官方平台（均已实测可用）：
  1) 国家标准全文公开系统：GB / GB/T / GBZ
     https://openstd.samr.gov.cn/bzgk/gb/std_list?p.p2=<标准号>
     搜索页列：[序号, 标准号, 采标, 采标2, 名称, 强/推标, 状态, 发布日期, 实施日期, 操作]
  2) 行业标准信息服务平台：AQ / SY/T / KA / YJ / XF / TSG / HG / ... 等
     POST https://hbba.sacinfo.org.cn/stdQueryList  data: {current, size, key:<标准号>}
     注意关键参数是 key（不是 search），由平台前端 queryParams 逆向得到。

返回统一的 dict 列表，字段与 RawItem/to_document_dict 对齐，便于直接入库。
"""
from __future__ import annotations

import re
from typing import Any

import httpx

from app.fetchers.base import DEFAULT_UA as UA, parse_date

# 平台地址
GB_LIST_URL = "https://openstd.samr.gov.cn/bzgk/gb/std_list"
GB_DETAIL_BASE = "https://openstd.samr.gov.cn/bzgk/gb/newGbInfo?hcno="
HB_QUERY_URL = "https://hbba.sacinfo.org.cn/stdQueryList"
HB_DETAIL_BASE = "https://hbba.sacinfo.org.cn/stdDetail/"

_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_GUID_RE = re.compile(r"showInfo\('([^']+)'\)")


def _clean(raw: str) -> str:
    t = re.sub(r"<[^>]+>", "", raw or "")
    t = t.replace("&nbsp;", " ").replace("&#160;", " ")
    return re.sub(r"\s+", " ", t).strip()


def normalize_no(raw: str) -> str:
    """标准化标准号：去空格、统一横杠、大写，便于精确匹配。"""
    s = (raw or "").strip().upper().replace(" ", "").replace("—", "-").replace("－", "-")
    return s


def _std_kind_from_label(label: str) -> str:
    return "推荐性" if "推" in (label or "") else "强制性"


def _doc_type_from_no(no: str, kind: str) -> str:
    n = no.upper().replace(" ", "")
    if n.startswith("GB"):
        return "gb_t" if kind == "推荐性" else "gb"
    return "hb"  # 行业标准统一 hb


def _match_exact(records: list[dict], query_no: str) -> list[dict]:
    """优先返回标准号与查询号完全一致的记录；否则返回全部（供候选）。"""
    q = normalize_no(query_no)
    exact = [r for r in records if normalize_no(r.get("doc_no", "")) == q]
    return exact if exact else records


def query_gb(std_no: str, timeout: float = 25) -> list[dict[str, Any]]:
    """查国家标准全文公开系统。"""
    key = (std_no or "").strip()
    params = {"p.p1": "0", "p.p90": "circulation_date", "p.p91": "desc", "p.p2": key}
    headers = {"User-Agent": UA, "Referer": "https://openstd.samr.gov.cn/bzgk/gb/"}
    r = httpx.get(GB_LIST_URL, params=params, headers=headers,
                  timeout=timeout, follow_redirects=True)
    r.raise_for_status()
    out: list[dict[str, Any]] = []
    for row in _ROW_RE.findall(r.text):
        if "showInfo(" not in row:
            continue
        gm = _GUID_RE.search(row)
        tds = [_clean(t) for t in _TD_RE.findall(row)]
        if len(tds) < 8 or not gm:
            continue
        no, name = tds[1], tds[4]
        kind_label = tds[5] if len(tds) > 5 else ""
        status = tds[6] if len(tds) > 6 else "现行"
        pub = parse_date(tds[7]) if len(tds) > 7 else None
        effect = parse_date(tds[8]) if len(tds) > 8 else None
        if not no or not name:
            continue
        kind = _std_kind_from_label(kind_label)
        out.append({
            "doc_no": no,
            "title": f"{no} {name}",
            "name": name,
            "status": status or "现行",
            "standard_kind": kind,
            "doc_type": _doc_type_from_no(no, kind),
            "issuer": "国家市场监督管理总局 / 国家标准化管理委员会",
            "region": "国家级",
            "published_at": pub,
            "effect_date": effect,
            "url": f"{GB_DETAIL_BASE}{gm.group(1)}",
            "source": "国家标准全文公开系统",
            "source_key": "openstd_gb",
        })
    return _match_exact(out, std_no)


def query_hb(std_no: str, timeout: float = 25) -> list[dict[str, Any]]:
    """查行业标准信息服务平台。"""
    key = (std_no or "").strip()
    headers = {
        "User-Agent": UA,
        "Referer": "https://hbba.sacinfo.org.cn/stdList",
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded",
        "Origin": "https://hbba.sacinfo.org.cn",
    }
    r = httpx.post(HB_QUERY_URL, data={"current": 1, "size": 20, "key": key},
                   headers=headers, timeout=timeout)
    r.raise_for_status()
    data = r.json() or {}
    out: list[dict[str, Any]] = []
    for rec in (data.get("records") or []):
        code = (rec.get("code") or "").strip()
        name = (rec.get("chName") or "").strip()
        if not code or not name:
            continue
        kind = "推荐性" if "/T" in code.upper().replace(" ", "") else "强制性"
        raw_status = str(rec.get("status") or "").strip()
        status = ("废止" if "废止" in raw_status else
                  "即将实施" if ("即将" in raw_status or "未实施" in raw_status) else "现行")
        pk = rec.get("pk") or ""
        out.append({
            "doc_no": code,
            "title": f"{code} {name}",
            "name": name,
            "status": status,
            "standard_kind": kind,
            "doc_type": "hb",
            "issuer": (rec.get("chargeDept") or "").strip(),
            "region": "行业级",
            "published_at": parse_date(rec.get("issueDate")),
            "effect_date": parse_date(rec.get("actDate")),
            "url": f"{HB_DETAIL_BASE}{pk}" if pk else "",
            "source": "行业标准信息服务平台",
            "source_key": "hbba_std",
        })
    return _match_exact(out, std_no)


def lookup(std_no: str, timeout: float = 25) -> dict[str, Any]:
    """按标准号查询：GB 系走国标平台，其余走行业标准平台。

    返回 {"query", "platform", "results":[...], "error": ""}。
    """
    q = (std_no or "").strip()
    if not q:
        return {"query": q, "platform": "", "results": [], "error": "标准号为空"}
    upper = q.upper().replace(" ", "")
    errors: list[str] = []
    if upper.startswith("GB"):
        results = _safe(query_gb, q, timeout, errors)
        platform = "国家标准全文公开系统"
    else:
        results = _safe(query_hb, q, timeout, errors)
        platform = "行业标准信息服务平台"
    # 国标未命中时，再用行业平台兜底（部分 AQ/行标含 GB 引用）
    if not results and upper.startswith("GB"):
        more = _safe(query_hb, q, timeout, errors)
        if more:
            results, platform = more, "行业标准信息服务平台"
    return {
        "query": q,
        "platform": platform,
        "results": results,
        "error": "; ".join(errors),
    }


def _safe(fn, arg, timeout, errors):
    try:
        return fn(arg, timeout)
    except Exception as e:  # noqa: BLE001
        errors.append(f"{fn.__name__}: {type(e).__name__} {e}")
        return []
