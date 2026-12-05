"""出台原因解读：证据锚点 + 结构化模板。

核心原则（不可违背）：
  1. 每条解读必须引用文档内真实句子（evidence），不做无来源推断
  2. 原文没有背景描述时，明确说明"原文未提供明确背景描述"，绝不编造
  3. 引用句可定位回 full_text，供前端高亮，形成可核验的结论
"""
from __future__ import annotations

import re
from datetime import date, datetime


def _fmt_cn_date(iso: str | None) -> str:
    if not iso:
        return ""
    try:
        d = datetime.strptime(iso[:10], "%Y-%m-%d").date()
        return f"{d.year}年{d.month}月{d.day}日"
    except Exception:
        return iso


def _clip(text: str, limit: int = 160) -> str:
    """截断到完整句子或指定长度，避免引用句过长。"""
    t = (text or "").strip()
    if len(t) <= limit:
        return t
    cut = t[:limit]
    # 尽量在句末标点处截断
    for mark in ("；", "。", "，", "、"):
        idx = cut.rfind(mark)
        if idx >= limit * 0.55:
            return cut[:idx + 1]
    return cut + "…"


def _pick_evidence(feats: dict, limit: int = 3) -> list[str]:
    """挑选最具背景信息量的原文句作为证据（已截断，便于展示与引用）。"""
    purpose = feats.get("purpose") or []
    # 优先"为…制定"句式，其次"针对/落实/吸取"类
    strong = [s for s in purpose if re.search(r"为(?:了)?[^。；]{4,80}?(?:制定|规范|加强|保障|促进|提高|预防|减少|遏制)", s)]
    weak = [s for s in purpose if s not in strong]
    out: list[str] = []
    for s in strong + weak:
        c = _clip(s, 160)
        if c and c not in out:
            out.append(c)
        if len(out) >= limit:
            break
    return out


def build_reason(doc: dict, feats: dict, impact: dict, risk_basis: str, themes: list[str]) -> dict:
    """生成三段式动因解读，返回 {reason, evidence, has_evidence}。"""
    title = doc.get("title") or ""
    doc_type = doc.get("doc_type") or "notice"
    status = doc.get("status") or "现行"
    issuer = doc.get("issuer") or ""
    doc_no = doc.get("doc_no") or ""
    pub = _fmt_cn_date(doc.get("pub_date"))
    eff = _fmt_cn_date(feats.get("effect_date") or doc.get("effect_date"))
    evidence = _pick_evidence(feats, 3)
    has_evidence = bool(evidence)

    parts: list[str] = []

    # ---------- 一、出台背景与动因 ----------
    if has_evidence:
        ev_text = "；".join(f"“{e}”" for e in evidence[:2])
        parts.append(f"【出台动因】原文表述：{ev_text}。")
    else:
        parts.append(
            "【出台动因】原文未提供明确的背景描述（该文件多为程序性发布或"
            "标准文本，不含立法说明段）。建议结合上位法与近期事故通报理解其必要性。"
        )

    # 修订/代替关系补充
    notes: list[str] = []
    if feats.get("is_revision"):
        if doc.get("supersedes") and doc["supersedes"] not in ("—", "-", "", None):
            notes.append(f"该文件系修订版本，代替 {doc['supersedes']}，需重点比对新旧版本差异")
        else:
            notes.append("该文件系修订/修改版本，需比对原版本条款变化")
    rev = doc.get("extra", {})
    if parts and notes:
        parts.append("【版本关系】" + "；".join(notes) + "。")

    # ---------- 二、发布信息与效力 ----------
    meta_bits: list[str] = []
    if issuer:
        meta_bits.append(f"由{issuer}发布")
    if pub:
        meta_bits.append(f"发布于{pub}")
    if eff:
        meta_bits.append(f"自{eff}起施行")
    elif status == "即将实施":
        meta_bits.append("处于即将实施状态，需提前准备")
    if status == "征求意见":
        meta_bits.append("现处征求意见阶段，尚未生效，可反馈意见"
                         "（意见反馈通常有截止期限，建议关注原文反馈渠道）")
    if meta_bits:
        parts.append("【效力状态】" + "，".join(meta_bits) + "。")

    # ---------- 三、影响对象 ----------
    inds = impact.get("industries") or []
    roles = impact.get("roles") or []
    scope_sent = (feats.get("scope") or [None])[0]

    impact_txt = ""
    if scope_sent:
        impact_txt += f"适用范围以原文为准：\"{scope_sent}\"。"
    if inds:
        impact_txt += f"结合内容主题（{'、'.join(themes[:3]) or '综合'}），主要影响行业：{'、'.join(inds[:6])}。"
    if roles:
        impact_txt += f"需重点关注岗位：{'、'.join(roles[:6])}。"
    if impact.get("scope") == "全行业适用":
        impact_txt += "该文件为通用性要求，全行业均需对照执行。"
    parts.append("【影响对象】" + (impact_txt or "未识别到明确的影响行业范围。"))

    # ---------- 四、企业需落实的动作 ----------
    actions = impact.get("actions") or []
    if feats.get("deadlines"):
        actions = [f"注意时限要求：{feats['deadlines'][0][:80]}"] + actions
    if feats.get("intervals"):
        actions = actions + [f"落实周期要求：{feats['intervals'][0][:80]}"]
    if actions:
        parts.append("【建议动作】" + "；".join(actions[:6]) + "。")

    # ---------- 五、风险判定依据 ----------
    if risk_basis:
        parts.append(f"【风险判定依据】{risk_basis}。")

    reason = "\n\n".join(parts)
    return {"reason": reason, "evidence": evidence, "has_evidence": has_evidence}


def build_summary(doc: dict, feats: dict, themes: list[str], impact: dict) -> str:
    """一句话摘要。"""
    title = doc.get("title") or ""
    dt = doc.get("doc_type")
    status = doc.get("status") or "现行"

    label = {"law": "法律法规", "rule": "部门规章", "gb": "强制性国家标准",
             "gb_t": "推荐性国家标准", "hb": "行业标准", "db": "地方标准",
             "draft": "征求意见稿", "notice": "通知公告"}.get(dt, "文件")

    seg: list[str] = []
    theme_txt = "、".join(themes[:3]) if themes else "安全生产综合"

    if dt in ("gb", "gb_t", "hb", "db"):
        seg.append(f"{label}，涉及{theme_txt}")
        if doc.get("supersedes") and doc["supersedes"] not in ("—", "-", "", None):
            seg.append(f"代替 {doc['supersedes']}")
    else:
        seg.append(f"{label}，主题为{theme_txt}")

    if status == "征求意见":
        seg.append("目前处于征求意见阶段")
    elif status == "即将实施":
        eff = feats.get("effect_date") or doc.get("effect_date")
        seg.append(f"即将实施" + (f"（{_fmt_cn_date(eff)}）" if eff else ""))
    elif status == "已废止":
        seg.append("已废止，注意停止引用")

    if feats.get("has_penalty"):
        seg.append("含法律责任条款")
    if feats.get("has_deadline"):
        seg.append("含时限要求")
    if feats.get("is_revision"):
        seg.append("系修订版本")

    return "；".join(seg) + "。"
