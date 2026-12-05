"""字段归一化：原始条目 → 统一文档结构。"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from app.fetchers.base import RawItem, parse_date

DOC_TYPE_LABEL = {
    "law": "法律/行政法规",
    "rule": "部门规章/规范性文件",
    "gb": "国家标准(强制性)",
    "gb_t": "国家标准(推荐性)",
    "hb": "行业标准",
    "db": "地方标准",
    "draft": "征求意见稿",
    "notice": "通知公告",
}

STATUS_CHOICES = ["现行", "即将实施", "已废止", "征求意见", "已代替"]

# 标准号规范化：去空格、统一连字符、大写
_STD_NORM = re.compile(r"^([A-Za-z]+(?:\s*/\s*T)?)\s*(\d{3,5}(?:\.\d+)?)\s*[-—–]\s*(\d{4})$")


def normalize_std_no(raw: str | None) -> str | None:
    if not raw:
        return None
    s = re.sub(r"\s+", " ", str(raw)).strip()
    m = _STD_NORM.match(s)
    if m:
        prefix = re.sub(r"\s*/\s*", "/", m.group(1).upper().strip())
        return f"{prefix} {m.group(2)}-{m.group(3)}"
    return s.upper() if re.match(r"^[A-Za-z]", s) else s


def normalize_status(raw: str | None) -> str:
    s = (raw or "").strip()
    if not s:
        return "现行"
    if "征求意见" in s or "草稿" in s:
        return "征求意见"
    if "废止" in s or "失效" in s or "作废" in s:
        return "已废止"
    if "代替" in s or "被替代" in s:
        return "已代替"
    if "即将" in s or "未实施" in s or "待实施" in s:
        return "即将实施"
    if "现行" in s or "有效" in s or "实施" in s:
        return "现行"
    return s


def infer_region(item: RawItem) -> str:
    if item.region:
        return item.region
    issuer = item.issuer or ""
    for prov in ("北京", "天津", "上海", "重庆", "河北", "山西", "辽宁", "吉林", "黑龙江",
                 "江苏", "浙江", "安徽", "福建", "江西", "山东", "河南", "湖北", "湖南",
                 "广东", "海南", "四川", "贵州", "云南", "陕西", "甘肃", "青海",
                 "内蒙古", "广西", "西藏", "宁夏", "新疆"):
        if prov in issuer:
            return prov
    if "应急管理部" in issuer or "国务院" in issuer or "市场监督管理总局" in issuer:
        return "国家级"
    return item.region or "其他"


def infer_doc_type(item: RawItem) -> str:
    if item.doc_type:
        return item.doc_type
    title = item.title or ""
    if "征求意见" in title:
        return "draft"
    code = (item.doc_no or "").upper()
    if re.match(r"^(GBZ|GB)\s*\d", code):
        return "gb"
    if re.match(r"^GB\s*/\s*T\s*\d", code):
        return "gb_t"
    if re.match(r"^(AQ|HG|JG|KA|MT|SH|SY|YJ|XF|DL|NB|TSG)", code):
        return "hb"
    if re.match(r"^DB", code) or "地方标准" in title:
        return "db"
    if "部令" in title or "令（第" in title:
        return "rule"
    return "notice"


def to_document_dict(item: RawItem) -> dict:
    """把 RawItem 转成与 documents 表字段对应的字典。"""
    title = re.sub(r"\s+", " ", (item.title or "")).strip()
    doc_no = normalize_std_no(item.doc_no)
    doc_type = infer_doc_type(item)
    status = normalize_status(item.status)

    pub = parse_date(item.published_at) or item.published_at
    eff = parse_date(item.effect_date) or item.effect_date

    full_text = item.full_text or ""
    excerpt = item.raw_excerpt or (full_text[:400] if full_text else "")

    return {
        "title": title,
        "doc_no": doc_no,
        "doc_type": doc_type,
        "status": status,
        "issuer": item.issuer,
        "region": infer_region(item),
        "standard_kind": item.standard_kind,
        "ics": item.ics,
        "pub_date": pub,
        "effect_date": eff,
        "supersedes": item.supersedes,
        "source_url": item.url,
        "full_text": full_text,
        "raw_excerpt": excerpt,
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "published_at": pub,
        "extra": item.extra or {},
    }
