"""相关性过滤与分类打标。

安全生产领域词典 + 主题识别 + 相关性打分。
国标全量 7 万+ 条，必须强过滤，否则噪声淹没工作台。
"""
from __future__ import annotations

import re

# ============ 主题词典：主题 -> 命中关键词 ============
THEME_KEYWORDS: dict[str, list[str]] = {
    "危险化学品": ["危险化学品", "危化品", "化学品", "化工", "易燃", "易爆", "有毒",
                   "剧毒", "易制毒", "易制爆", "危险货物", "储罐", "罐区", "油气"],
    "消防": ["消防", "火灾", "灭火", "防火", "疏散", "应急照明", "自动喷水",
             "消防设施", "消防安全", "阻燃", "耐火"],
    "矿山安全": ["矿山", "煤矿", "非煤矿山", "尾矿", "井下", "瓦斯", "煤尘",
                 "顶板", "矿井", "露天矿", "采掘", "提升机", "矿用"],
    "工贸行业": ["工贸", "冶金", "有色", "建材", "机械", "轻工", "纺织", "烟草",
                 "商贸", "粉尘涉爆", "涉氨制冷", "有限空间", "金属冶炼"],
    "特种设备": ["特种设备", "锅炉", "压力容器", "压力管道", "起重机械", "电梯",
                 "场(厂)内专用机动车辆", "大型游乐设施", "客运索道", "气瓶"],
    "职业健康": ["职业健康", "职业病", "职业卫生", "粉尘", "噪声", "高温",
                 "毒物", "放射", "生物因素", "劳动防护"],
    "应急管理": ["应急", "应急预案", "应急救援", "应急演练", "防灾", "减灾",
                 "救灾", "物资储备", "事故报告", "预警"],
    "建筑施工": ["建筑施工", "施工安全", "脚手架", "基坑", "模板", "高处作业",
                 "塔吊", "临边", "洞口", "建筑起重", "危大工程"],
    "安全培训": ["安全培训", "教育培训", "考核", "持证上岗", "特种作业人员",
                 "主要负责人", "安全管理人员"],
    "安全评价": ["安全评价", "安全评估", "风险评估", "危险源", "重大危险源",
                 "安全设施", "三同时", "安全验收"],
    "事故处理": ["事故调查", "事故处理", "责任追究", "行政处罚", "警示",
                 "挂牌督办", "约谈", "通报"],
    "标准规范": ["技术规范", "安全规程", "标准化", "术语", "分类", "标志标识",
                 "检测方法", "检验规则"],
}

# 强相关领域词（任一命中即认为高度相关）
STRONG_SAFETY_WORDS = [
    "安全生产", "生产安全", "安全技术", "安全事故", "生产事故", "安全规程",
    "危险化学品", "重大危险源", "事故隐患", "隐患排查", "安全防护",
    "职业健康", "职业病", "劳动防护", "个体防护", "应急救援", "应急预案",
    "消防安全", "矿山安全", "施工安全", "特种设备", "安全评价", "安全培训",
    "防爆", "防火防爆", "安全标志", "安全监测", "安全生产标准",
]

# 泛安全词（单独出现不足以判定，需配合其他信号）
WEAK_SAFETY_WORDS = [
    "安全", "危险", "风险", "事故", "防护", "应急", "消防", "防爆",
    "爆炸", "易燃", "可燃", "泄漏", "中毒", "窒息", "触电", "坠落",
    "坍塌", "机械伤害", "火灾", "危害",
]

# 明显无关的行业词（用于降权，避免国标全量库中食品/纺织等噪声）
NOISE_WORDS = [
    "食品", "豆瓣酱", "白酒", "饲料", "纺织品", "服装", "家具", "玩具",
    "化妆品", "文具", "陶瓷", "玻璃器皿", "茶叶", "粮油", "水产",
]

# 安全生产相关 ICS 分类前缀（13 = 环保、保健与安全）
SAFETY_ICS_PREFIX = ("13",)

# 行业标准前缀权重
STD_PREFIX_WEIGHT = {
    "AQ": 6, "AQ/T": 6, "KA": 6, "YJ": 5, "XF": 5, "TSG": 5,
    "HG": 4, "SH": 4, "SY": 4, "MT": 4, "JG": 4, "JGJ": 4,
    "GB": 2, "GB/T": 2, "GBZ": 3, "DL": 3, "NB": 3, "GA": 3,
}


def hit_themes(title: str, text: str = "", limit: int = 4) -> list[str]:
    blob = f"{title} {text[:3000]}"
    scored: list[tuple[str, int]] = []
    for theme, words in THEME_KEYWORDS.items():
        n = sum(1 for w in words if w in blob)
        if n:
            scored.append((theme, n))
    scored.sort(key=lambda x: -x[1])
    return [t for t, _ in scored[:limit]]


def score_relevance(doc: dict) -> tuple[float, str]:
    """相关性打分，返回 (分数, 说明)。"""
    title = doc.get("title") or ""
    text = doc.get("full_text") or ""
    blob = f"{title} {text[:3000]}"
    doc_no = (doc.get("doc_no") or "").upper()
    ics = str(doc.get("ics") or "")
    score = 0.0
    reasons: list[str] = []

    # 1) 标准号前缀
    prefix = ""
    for p in sorted(STD_PREFIX_WEIGHT.keys(), key=len, reverse=True):
        if doc_no.startswith(p):
            prefix = p
            break
    if prefix:
        w = STD_PREFIX_WEIGHT[prefix]
        score += w
        reasons.append(f"标准号前缀 {prefix}(+{w})")

    # 2) ICS 分类
    if ics.startswith(SAFETY_ICS_PREFIX):
        score += 3
        reasons.append("ICS 13 安全分类(+3)")

    # 3) 强安全词
    strong_hits = [w for w in STRONG_SAFETY_WORDS if w in blob]
    if strong_hits:
        add = min(4, 2 + len(strong_hits) * 0.5)
        score += add
        reasons.append(f"强相关词 {strong_hits[:3]}(+{add:.1f})")

    # 4) 弱安全词（累计但封顶）
    weak_hits = [w for w in WEAK_SAFETY_WORDS if w in blob]
    if weak_hits:
        add = min(2.0, len(weak_hits) * 0.6)
        score += add
        reasons.append(f"一般安全词 {len(weak_hits)}个(+{add:.1f})")

    # 5) 发布机构
    issuer = doc.get("issuer") or ""
    if any(w in issuer for w in ("应急管理部", "矿山安全监察局", "消防救援局")):
        score += 4
        reasons.append("应急管理部门发布(+4)")
    elif any(w in issuer for w in ("住房和城乡建设部", "市场监督管理总局", "能源局")):
        score += 2
        reasons.append(f"{issuer[:8]}发布(+2)")

    # 6) 文档类型
    dt = doc.get("doc_type")
    if dt in ("law", "rule", "draft") and "安全" in blob:
        score += 2
        reasons.append("法规/规章且涉安全(+2)")

    # 7) 噪声降权
    noise = [w for w in NOISE_WORDS if w in title]
    if noise:
        score -= 4
        reasons.append(f"疑似无关行业 {noise[:2]}(-4)")

    return round(score, 2), "；".join(reasons) or "无匹配信号"


def is_relevant(doc: dict, threshold: float = 2.0) -> tuple[bool, float, str]:
    score, why = score_relevance(doc)
    return score >= threshold, score, why


def classify(doc: dict) -> dict:
    """分类打标：返回 themes / doc_type 修正建议。"""
    title = doc.get("title") or ""
    text = doc.get("full_text") or ""
    themes = hit_themes(title, text)
    return {
        "themes": themes,
        "doc_type": doc.get("doc_type"),
        "doc_type_label": "",
    }
