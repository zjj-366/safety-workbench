"""分类打标：文档类型归一 + 主题标签 + 行业归属。"""
from __future__ import annotations

import re

from app.pipeline.relevance import hit_themes
from app.pipeline.normalize import DOC_TYPE_LABEL

# 标准号前缀 → 行业标签
PREFIX_INDUSTRY = {
    "AQ": "安全生产", "KA": "矿山安全", "YJ": "应急管理", "XF": "消防救援",
    "HG": "化工", "SH": "石油化工", "SY": "石油天然气", "MT": "煤炭",
    "JG": "建筑工程", "JGJ": "建筑工程", "CJJ": "城镇建设", "JTS": "水运工程",
    "DL": "电力", "NB": "能源", "TSG": "特种设备", "GA": "公共安全",
    "GBZ": "职业卫生", "GB": "国家标准", "DB": "地方标准",
}


def std_prefix(doc_no: str | None) -> str:
    code = (doc_no or "").upper()
    for p in sorted(PREFIX_INDUSTRY.keys(), key=len, reverse=True):
        if code.startswith(p):
            return p
    return ""


def classify(doc: dict) -> dict:
    title = doc.get("title") or ""
    text = doc.get("full_text") or ""
    doc_type = doc.get("doc_type") or "notice"
    code = doc.get("doc_no") or ""

    themes = hit_themes(title, text)
    prefix = std_prefix(code)
    industry = PREFIX_INDUSTRY.get(prefix, "")

    # 标题级补充标签
    tags: list[str] = []
    if doc.get("status") == "征求意见":
        tags.append("征求意见")
    if doc.get("standard_kind") == "强制性":
        tags.append("强制性")
    if "修订" in title or "修改" in title:
        tags.append("修订")
    if "废止" in title:
        tags.append("废止")
    if doc.get("supersedes") and doc["supersedes"] not in ("—", "-", ""):
        tags.append("有代替关系")

    all_themes = list(dict.fromkeys(themes + ([industry] if industry else []) + tags))

    return {
        "themes": all_themes,
        "industry": industry,
        "doc_type": doc_type,
        "doc_type_label": DOC_TYPE_LABEL.get(doc_type, doc_type),
        "prefix": prefix,
    }
