"""本地规则库：行业影响矩阵、风险等级评分、企业动作映射。

设计原则：可解释。每个结论都附带判定依据（basis），前端直接展示。
"""
from __future__ import annotations

import re

# ============ 行业影响矩阵 ============
# 主题 -> {industries: 影响行业, roles: 影响岗位, actions: 建议动作}
INDUSTRY_MATRIX: dict[str, dict] = {
    "危险化学品": {
        "industries": ["化工", "石化", "医药制造", "涂料油墨", "仓储物流", "燃气供应", "涉氨制冷"],
        "roles": ["主要负责人", "分管安全负责人", "安全管理人员", "危化品操作工",
                  "危化品仓储管理员", "装卸车作业人员", "特种作业人员"],
        "actions": ["核对危化品台账与安全技术说明书(MSDS)更新情况",
                    "复核重大危险源辨识与安全评估报告",
                    "检查储存场所通风、防爆、泄漏检测报警设施",
                    "组织危化品岗位人员专项培训并留存记录"],
    },
    "消防": {
        "industries": ["人员密集场所", "高层建筑", "工业厂房", "仓储物流", "商业综合体", "医疗机构"],
        "roles": ["消防安全责任人", "消防安全管理人", "消防设施操作员", "注册消防工程师", "微型消防站人员"],
        "actions": ["核查消防技术服务机构资质与执业人员资格",
                    "复核消防设施维护保养检测记录",
                    "组织消防安全评估并留存报告",
                    "更新消防安全管理制度与应急预案"],
    },
    "矿山安全": {
        "industries": ["煤矿", "非煤矿山", "尾矿库", "采掘施工", "地质勘探"],
        "roles": ["矿长", "安全副矿长", "技术负责人", "瓦斯检查工", "爆破工", "提升机司机", "安全检查工"],
        "actions": ["核查安全生产许可与相关证照有效期",
                    "复核瓦斯/水害/顶板等专项治理措施",
                    "检查安全监控系统与人员定位系统运行情况",
                    "组织矿级领导带班下井制度落实情况自查"],
    },
    "工贸行业": {
        "industries": ["冶金", "有色", "建材", "机械制造", "轻工", "纺织", "烟草", "食品加工"],
        "roles": ["主要负责人", "安全管理人员", "有限空间作业审批人", "粉尘涉爆岗位人员", "设备检维修人员"],
        "actions": ["排查有限空间作业审批与监护制度执行情况",
                    "核查粉尘涉爆场所清扫与防爆措施",
                    "检查涉氨制冷、高温熔融金属等关键环节",
                    "完善检维修作业安全方案与交底记录"],
    },
    "特种设备": {
        "industries": ["制造业", "化工", "电力", "热力供应", "物流仓储", "公共场所运营"],
        "roles": ["特种设备安全管理员", "锅炉司炉工", "压力容器操作工", "起重机械司机", "电梯维保人员"],
        "actions": ["核查特种设备使用登记证与定期检验报告",
                    "复核作业人员持证上岗情况",
                    "检查日常维护保养与故障记录",
                    "建立特种设备安全技术档案"],
    },
    "职业健康": {
        "industries": ["制造业", "采矿", "化工", "建材", "涂装", "焊接", "印刷"],
        "roles": ["职业卫生管理人员", "接害岗位员工", "职业健康检查组织人", "个体防护用品管理员"],
        "actions": ["复核职业病危害因素检测与评价报告",
                    "核对接触职业病危害人员健康监护档案",
                    "检查个体防护用品配备与正确佩戴情况",
                    "更新职业病危害告知卡与警示标识"],
    },
    "应急管理": {
        "industries": ["全行业适用"],
        "roles": ["应急管理负责人", "预案编制人员", "应急救援队伍成员", "应急值班人员"],
        "actions": ["修订综合应急预案与专项预案并备案",
                    "核查应急物资储备清单与完好状态",
                    "按周期组织应急演练并形成评估报告",
                    "检查应急值班与信息报告流程"],
    },
    "建筑施工": {
        "industries": ["房屋建筑", "市政工程", "公路工程", "水利工程", "装饰装修"],
        "roles": ["项目负责人", "专职安全员", "总监理工程师", "架子工", "起重信号司索工", "高处作业人员"],
        "actions": ["核查危大工程专项施工方案与专家论证记录",
                    "检查脚手架、模板支撑、基坑支护验收记录",
                    "落实高处作业、临边洞口防护措施",
                    "更新安全技术交底与班前教育记录"],
    },
    "安全培训": {
        "industries": ["全行业适用"],
        "roles": ["主要负责人", "安全管理人员", "特种作业人员", "新入职员工", "转岗复岗人员"],
        "actions": ["核对应持证人员证书有效期并安排复审",
                    "完善三级安全教育档案",
                    "检查年度安全培训计划执行情况",
                    "留存培训签到、考核与影像记录"],
    },
    "安全评价": {
        "industries": ["化工", "矿山", "金属冶炼", "烟花爆竹", "建设项目单位"],
        "roles": ["安全评价机构人员", "建设项目负责人", "安全设施设计人员", "验收组织人"],
        "actions": ["核查安全评价报告有效期与结论落实情况",
                    "落实安全设施三同时手续",
                    "复核重大危险源备案信息",
                    "整理安全设施竣工验收资料"],
    },
    "事故处理": {
        "industries": ["全行业适用"],
        "roles": ["主要负责人", "安全管理人员", "事故调查配合人员", "工会代表"],
        "actions": ["组织学习事故通报并开展对标自查",
                    "完善隐患排查治理台账与闭环记录",
                    "落实事故警示教育与举一反三措施",
                    "检查生产安全事故报告流程时效性"],
    },
    "标准规范": {
        "industries": ["全行业适用"],
        "roles": ["标准化管理人员", "技术人员", "安全管理人员"],
        "actions": ["开展标准新旧版本条款差异比对",
                    "组织标准宣贯培训",
                    "修订企业内控制度与作业规程",
                    "更新引用标准清单"],
    },
}

# ============ 风险等级评分 ============
RISK_WEIGHTS = {
    "doc_type_law": (3, "法律/行政法规，效力层级最高"),
    "doc_type_rule": (3, "部门规章/规范性文件，具强制约束力"),
    "doc_type_gb": (3, "强制性国家标准，必须执行"),
    "doc_type_gb_t": (1, "推荐性国家标准，鼓励采用"),
    "doc_type_hb": (2, "行业标准，行业内应执行"),
    "doc_type_draft": (-3, "征求意见稿，尚未生效，仅需关注"),
    "mandatory": (3, "强制性标准"),
    "penalty": (2, "含明确法律责任/处罚条款"),
    "deadline": (2, "含限期整改或时限要求"),
    "periodic": (1, "含周期性合规动作要求"),
    "revised": (1, "系修订版本，需比对差异"),
    "supersede": (1, "涉及标准代替关系，需更新引用"),
    "high_impact_industry": (1, "涉及高危行业"),
}

HIGH_RISK_INDUSTRIES = ["危险化学品", "矿山安全", "消防", "特种设备", "建筑施工", "工贸行业"]

# 文档类型基础分（与 RISK_WEIGHTS 对应）
DOC_TYPE_BASE = {"law": 4, "rule": 4, "gb": 4, "gb_t": 1, "hb": 3, "db": 2,
                 "draft": 0, "notice": 1}


def score_risk(doc: dict, feats: dict, themes: list[str]) -> tuple[str, str, int]:
    """计算风险等级。返回 (等级, 判定依据, 原始分)。"""
    score = 0
    basis: list[str] = []

    dt = doc.get("doc_type") or "notice"
    base = DOC_TYPE_BASE.get(dt, 1)
    if base:
        score += base
        label = {"law": "法律/行政法规", "rule": "部门规章/规范性文件", "gb": "强制性国家标准",
                 "gb_t": "推荐性国家标准", "hb": "行业标准", "db": "地方标准",
                 "draft": "征求意见稿", "notice": "通知公告"}.get(dt, dt)
        basis.append(f"{label}(+{base})")

    if doc.get("standard_kind") == "强制性":
        w = 3
        score += w
        basis.append(f"强制性标准(+{w})")
    elif doc.get("standard_kind") == "推荐性":
        score -= 1
        basis.append("推荐性标准(-1)")

    if feats.get("has_penalty"):
        w = 2
        score += w
        basis.append(f"含法律责任/处罚条款(+{w})")
    if feats.get("has_deadline"):
        w = 2
        score += w
        basis.append(f"含限期/时限要求(+{w})")
    if feats.get("intervals"):
        w = 1
        score += w
        basis.append(f"含周期性合规动作(+{w})")
    if feats.get("is_revision"):
        w = 1
        score += w
        basis.append(f"系修订版本(+{w})")
    if doc.get("supersedes") and doc["supersedes"] not in ("—", "-", "", None):
        w = 1
        score += w
        basis.append(f"存在代替关系(+{w})")

    hh = [t for t in themes if t in HIGH_RISK_INDUSTRIES]
    if hh:
        w = 1
        score += w
        basis.append(f"涉及高危行业 {'/'.join(hh[:2])}(+{w})")

    # 无正文时降低置信度（分数打折），避免仅凭标题误判为高风险
    if not feats.get("has_text"):
        score = score * 0.6
        basis.append("未获取到正文，判定置信度降低(×0.6)")

    level = "高" if score >= 6 else ("中" if score >= 3 else "低")
    return level, "；".join(basis), round(score, 1)


def build_impact(themes: list[str], doc: dict) -> dict:
    """由主题展开影响行业、岗位、建议动作。"""
    industries: list[str] = []
    roles: list[str] = []
    actions: list[str] = []

    for t in themes:
        conf = INDUSTRY_MATRIX.get(t)
        if not conf:
            continue
        for x in conf.get("industries", []):
            if x not in industries:
                industries.append(x)
        for x in conf.get("roles", []):
            if x not in roles:
                roles.append(x)
        for x in conf.get("actions", []):
            if x not in actions:
                actions.append(x)

    if not themes:
        fallback = INDUSTRY_MATRIX["标准规范"]
        industries = list(fallback["industries"])
        roles = list(fallback["roles"])
        actions = list(fallback["actions"])

    # 全行业适用时的说明
    scope = ""
    if "全行业适用" in industries:
        scope = "全行业适用"
        industries = [x for x in industries if x != "全行业适用"]

    return {
        "industries": industries[:8],
        "roles": roles[:10],
        "actions": actions[:8],
        "scope": scope,
    }
