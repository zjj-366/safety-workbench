"""合规台账 Excel 导出（多 Sheet，含证据留痕列）。"""
from __future__ import annotations

import json
from datetime import datetime
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from app.pipeline.category import category_predicate

from app.db import query

# 样式
HEAD_FILL = PatternFill("solid", fgColor="1F4E79")
HEAD_FONT = Font(color="FFFFFF", bold=True, size=10.5)
TITLE_FONT = Font(bold=True, size=14, color="1F4E79")
SUB_FONT = Font(size=9, color="666666")
OVERDUE_FILL = PatternFill("solid", fgColor="FFE0E0")
HIGH_FILL = PatternFill("solid", fgColor="FFF2CC")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
CENTER = Alignment(horizontal="center", vertical="center")


def _style_header(ws, row: int, ncols: int) -> None:
    for c in range(1, ncols + 1):
        cell = ws.cell(row=row, column=c)
        cell.fill = HEAD_FILL
        cell.font = HEAD_FONT
        cell.alignment = CENTER
        cell.border = BORDER
    ws.freeze_panes = ws.cell(row=row + 1, column=1)


def _autosize(ws, widths: list[int]) -> None:
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _loads(v):
    if not v:
        return []
    try:
        return json.loads(v)
    except Exception:
        return []


def build_ledger_workbook(assessment: str | None = None, progress: str | None = None,
                          risk: str | None = None) -> BytesIO:
    """生成台账 Excel，返回内存字节流。"""
    sql = """SELECT l.*, d.title, d.doc_no, d.doc_type, d.status AS doc_status,
                    d.issuer, d.region, d.pub_date, d.effect_date, d.source_url,
                    d.fetched_at, d.content_hash, d.snapshot_path, d.risk_level,
                    a.summary, a.reason, a.risk_basis
             FROM ledger l JOIN documents d ON d.id = l.document_id
             LEFT JOIN analyses a ON a.document_id = d.id
             WHERE 1=1"""
    params: list = []
    if assessment:
        sql += " AND l.assessment = ?"
        params.append(assessment)
    if progress:
        sql += " AND l.progress = ?"
        params.append(progress)
    if risk:
        sql += " AND d.risk_level = ?"
        params.append(risk)
    sql += " ORDER BY CASE d.risk_level WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END, d.pub_date DESC"
    rows = [dict(r) for r in query(sql, params)]

    wb = Workbook()

    # ================= Sheet 1：合规台账明细 =================
    ws = wb.active
    ws.title = "合规台账明细"
    headers = ["序号", "风险等级", "文件名称", "文号/标准号", "类型", "发布机关",
               "发布日期", "实施日期", "适用性判定", "判定理由", "适用范围",
               "合规义务要点", "落实动作", "责任部门", "责任人", "完成期限",
               "落实进度", "证据说明", "来源URL", "抓取时间", "哈希校验(前16位)", "原文快照"]
    ws.append(headers)
    _style_header(ws, 1, len(headers))

    today = datetime.now().strftime("%Y-%m-%d")
    for i, r in enumerate(rows, 1):
        kp = _loads(r.get("key_points"))
        points = _loads(r.get("requirement"))
        if not points and kp:
            points = [p.get("content") if isinstance(p, dict) else str(p) for p in kp][:6]
        actions = _loads(r.get("actions"))
        ws.append([
            i, r.get("risk_level") or "", r.get("title") or "", r.get("doc_no") or "",
            r.get("doc_type") or "", r.get("issuer") or "",
            (r.get("pub_date") or "")[:10], (r.get("effect_date") or "")[:10],
            r.get("assessment") or "待判定", r.get("assess_reason") or "",
            r.get("applicable_scope") or "",
            "\n".join(f"· {p}" for p in points) if points else (r.get("requirement") or ""),
            "\n".join(f"· {a}" for a in actions[:6]),
            r.get("owner_dept") or "", r.get("owner_person") or "",
            r.get("due_date") or "", r.get("progress") or "未开始",
            r.get("evidence_note") or "", r.get("source_url") or "",
            (r.get("fetched_at") or "")[:19], (r.get("content_hash") or "")[:16],
            r.get("snapshot_path") or "",
        ])
        excel_row = i + 1
        # 超期高亮
        due = r.get("due_date")
        if due and str(due)[:10] < today and (r.get("progress") or "") != "已完成":
            for c in range(1, len(headers) + 1):
                ws.cell(row=excel_row, column=c).fill = OVERDUE_FILL
        elif r.get("risk_level") == "高":
            ws.cell(row=excel_row, column=2).fill = HIGH_FILL
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=excel_row, column=c)
            cell.border = BORDER
            cell.alignment = WRAP if c in (2, 3, 11, 12, 13, 18) else CENTER
        ws.row_dimensions[excel_row].height = 60

    _autosize(ws, [5, 8, 42, 18, 12, 18, 11, 11, 11, 18, 18, 46, 42, 12, 10, 12, 10, 18, 34, 18, 18, 16])

    # 数据校验下拉
    if rows:
        last = len(rows) + 1
        dv_a = DataValidation(type="list", formula1='"适用,不适用,待判定"', allow_blank=True)
        dv_p = DataValidation(type="list", formula1='"未开始,进行中,已完成,已验证"', allow_blank=True)
        ws.add_data_validation(dv_a)
        ws.add_data_validation(dv_p)
        dv_a.add(f"I2:I{last}")
        dv_p.add(f"Q2:Q{last}")

    # ================= Sheet 2：法规标准清单 =================
    ws2 = wb.create_sheet("法规标准清单")
    h2 = ["序号", "风险等级", "类型", "文件名称", "文号/标准号", "状态", "强制性",
          "发布机关", "地区", "发布日期", "实施日期", "代替标准", "主题标签",
          "摘要", "来源URL"]
    ws2.append(h2)
    _style_header(ws2, 1, len(h2))

    docs = query("""SELECT * FROM documents
                    ORDER BY CASE risk_level WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END,
                             pub_date DESC""")
    for i, d in enumerate(docs, 1):
        d = dict(d)
        a = query("SELECT summary FROM analyses WHERE document_id = ?", (d["id"],))
        ws2.append([
            i, d.get("risk_level") or "", d.get("doc_type") or "", d.get("title") or "",
            d.get("doc_no") or "", d.get("status") or "", d.get("standard_kind") or "",
            d.get("issuer") or "", d.get("region") or "",
            (d.get("pub_date") or "")[:10], (d.get("effect_date") or "")[:10],
            d.get("supersedes") or "", "、".join(_loads(d.get("themes"))),
            (a[0]["summary"] if a else "") or "", d.get("source_url") or "",
        ])
        er = i + 1
        for c in range(1, len(h2) + 1):
            ws2.cell(row=er, column=c).border = BORDER
        if d.get("risk_level") == "高":
            ws2.cell(row=er, column=2).fill = HIGH_FILL
    _autosize(ws2, [5, 8, 12, 48, 18, 10, 9, 20, 10, 11, 11, 16, 20, 50, 34])

    # ================= Sheet 3：更新变更记录 =================
    ws3 = wb.create_sheet("更新变更记录")
    h3 = ["序号", "文件名称", "变更类型", "变更字段", "原值", "新值", "原哈希", "新哈希", "检测时间"]
    ws3.append(h3)
    _style_header(ws3, 1, len(h3))
    chg = query("""SELECT c.*, d.title FROM doc_changes c
                   LEFT JOIN documents d ON d.id = c.document_id
                   ORDER BY c.detected_at DESC LIMIT 2000""")
    type_cn = {"new": "新增", "updated": "更新", "status_change": "状态变更",
               "content_change": "内容变更", "superseded": "被代替"}
    for i, c in enumerate(chg, 1):
        c = dict(c)
        ws3.append([i, c.get("title") or "", type_cn.get(c.get("change_type"), c.get("change_type") or ""),
                    c.get("field") or "", c.get("old_value") or "", c.get("new_value") or "",
                    (c.get("prev_hash") or "")[:16], (c.get("new_hash") or "")[:16],
                    c.get("detected_at") or ""])
    _autosize(ws3, [5, 44, 12, 12, 30, 30, 18, 18, 18])

    # ================= Sheet 4：导出元数据（审计留痕） =================
    ws4 = wb.create_sheet("导出说明")
    ws4["A1"] = "安全生产法规标准合规台账"
    ws4["A1"].font = TITLE_FONT
    meta = [
        ("导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("筛选条件", f"适用性={assessment or '全部'}；进度={progress or '全部'}；风险={risk or '全部'}"),
        ("台账条目数", len(rows)),
        ("法规标准总数", len(docs)),
        ("变更记录数", len(chg)),
        ("数据来源", "应急管理部通知公告栏、应急管理部政策法规栏、国家标准全文公开系统、全国标准信息公共服务平台"),
        ("证据留存说明", "每条记录附来源URL、抓取时间与原文哈希值(SHA-256前16位)"),
        ("原文快照", "已保存于 data/snapshots 目录，文件名与哈希列对应，可用于核验与举证"),
        ("说明", "本台账由工作台自动抓取生成，适用性判定与落实情况由企业人工确认后填写"),
    ]
    for i, (k, v) in enumerate(meta, 3):
        ws4.cell(row=i, column=1, value=k).font = Font(bold=True, size=10)
        ws4.cell(row=i, column=2, value=v).alignment = WRAP
    _autosize(ws4, [16, 96])

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_topic_workbook(kw: str, days: int | None = None) -> BytesIO:
    """主题专题提取 Excel：概览 / 相关文档清单 / 要点与动作汇总。"""
    from app.analysis.topic import topic_digest

    res = topic_digest(kw, days=days, limit=1000)
    agg = res.get("agg") or {}
    docs = res.get("docs") or []

    wb = Workbook()

    # ---------- Sheet 1：专题概览 ----------
    ws = wb.active
    ws.title = "专题概览"
    ws["A1"] = f"安全生产专题资料档案：{res['keyword']}"
    ws["A1"].font = TITLE_FONT
    rd = agg.get("risk_dist") or {}
    meta = [
        ("提取关键词", res["keyword"]),
        ("匹配词表（含主题词典扩展）", "、".join(res.get("terms", [])[:20])),
        ("相关文件总数", res.get("total", 0)),
        ("时间跨度", f"{agg.get('date_min', '')} ~ {agg.get('date_max', '')}" if docs else ""),
        ("风险分布", f"高 {rd.get('高', 0)} 篇 / 中 {rd.get('中', 0)} 篇 / 低 {rd.get('低', 0)} 篇"),
        ("主要影响行业", "、".join(f"{x['name']}({x['count']})" for x in (agg.get("top_industries") or [])[:8])),
        ("主要涉及岗位", "、".join(f"{x['name']}({x['count']})" for x in (agg.get("top_roles") or [])[:6])),
        ("导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("数据来源", "应急管理部、国家标准全文公开系统、全国标准信息公共服务平台等官方渠道"),
        ("使用说明", "本档案由工作台按主题关键词自动提取汇总，明细见后两个工作表；适用于专项合规自查与迎检备查"),
    ]
    for i, (k, v) in enumerate(meta, 3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=True, size=10)
        ws.cell(row=i, column=2, value=str(v)).alignment = WRAP
    _autosize(ws, [26, 110])

    # ---------- Sheet 2：相关文档清单 ----------
    ws2 = wb.create_sheet("相关文档清单")
    h2 = ["序号", "风险等级", "类型", "文件名称", "文号/标准号", "状态", "发布机关",
          "发布日期", "实施日期", "主题标签", "摘要", "来源URL"]
    ws2.append(h2)
    _style_header(ws2, 1, len(h2))
    for i, d in enumerate(docs, 1):
        ws2.append([i, d.get("risk_level") or "", d.get("doc_type") or "", d.get("title") or "",
                    d.get("doc_no") or "", d.get("status") or "", d.get("issuer") or "",
                    (d.get("pub_date") or "")[:10], (d.get("effect_date") or "")[:10],
                    "、".join(d.get("themes") or []), d.get("summary") or "",
                    d.get("source_url") or ""])
        er = i + 1
        for c in range(1, len(h2) + 1):
            ws2.cell(row=er, column=c).border = BORDER
            ws2.cell(row=er, column=c).alignment = WRAP if c in (4, 11) else CENTER
        if d.get("risk_level") == "高":
            ws2.cell(row=er, column=2).fill = HIGH_FILL
    _autosize(ws2, [5, 8, 12, 50, 18, 10, 20, 11, 11, 20, 46, 34])

    # ---------- Sheet 3：要点与落实动作汇总 ----------
    ws3 = wb.create_sheet("要点与动作汇总")
    h3 = ["序号", "类别", "内容", "涉及文件数", "最高风险", "建议责任归属"]
    ws3.append(h3)
    _style_header(ws3, 1, len(h3))
    r = 2
    for i, a in enumerate(agg.get("actions") or [], 1):
        owner = "安全管理部门牵头" if a.get("risk") == "高" else "按职责分工落实"
        ws3.append([r - 1, "企业需落实动作", a.get("text") or "", a.get("count", 0),
                    a.get("risk") or "低", owner])
        r += 1
    for p in (agg.get("key_points") or []):
        ws3.append([r - 1, "条文要点",
                    f"{p.get('label', '')}：{p.get('content', '')}" if p.get("label") else p.get("content", ""),
                    1, "", "对照自查"])
        r += 1
    last = max(2, r - 1)
    for row in ws3.iter_rows(min_row=2, max_row=last, max_col=len(h3)):
        for cell in row:
            cell.border = BORDER
            cell.alignment = WRAP if cell.column == 3 else CENTER
    _autosize(ws3, [5, 16, 90, 10, 8, 18])

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def build_documents_workbook(risk: str | None = None, doc_type: str | None = None,
                            days: int | None = None,
                            category: str | None = None) -> BytesIO:
    """导出文档清单（可按条件筛选，category=law|standard 对应法律库/标准库）。"""
    sql = "SELECT * FROM documents d WHERE 1=1"
    params: list = []
    if risk:
        sql += " AND d.risk_level = ?"
        params.append(risk)
    if doc_type:
        tlist=[t.strip() for t in doc_type.split(",") if t.strip()]
        sql += " AND d.doc_type IN (%s)" % ",".join("?" * len(tlist))
        params.extend(tlist)
    if days:
        sql += " AND d.pub_date >= date('now', ?)"
        params.append(f"-{int(days)} days")
    if category:
        sql += " AND " + category_predicate(category, "d")
    sql += " ORDER BY d.pub_date DESC"
    docs = [dict(r) for r in query(sql, params)]

    wb = Workbook()
    ws = wb.active
    ws.title = "法规标准清单"
    h = ["序号", "风险等级", "类型", "文件名称", "文号/标准号", "状态", "强制性", "发布机关",
         "地区", "发布日期", "实施日期", "代替标准", "主题标签", "摘要", "动因解读", "来源URL"]
    ws.append(h)
    _style_header(ws, 1, len(h))

    for i, d in enumerate(docs, 1):
        a = query("SELECT summary, reason FROM analyses WHERE document_id = ?", (d["id"],))
        ws.append([
            i, d.get("risk_level") or "", d.get("doc_type") or "", d.get("title") or "",
            d.get("doc_no") or "", d.get("status") or "", d.get("standard_kind") or "",
            d.get("issuer") or "", d.get("region") or "",
            (d.get("pub_date") or "")[:10], (d.get("effect_date") or "")[:10],
            d.get("supersedes") or "", "、".join(_loads(d.get("themes"))),
            (a[0]["summary"] if a else "") or "", (a[0]["reason"] if a else "") or "",
            d.get("source_url") or "",
        ])
        er = i + 1
        for c in range(1, len(h) + 1):
            ws.cell(row=er, column=c).border = BORDER
            ws.cell(row=er, column=c).alignment = WRAP if c in (4, 16, 15, 14) else CENTER
        if d.get("risk_level") == "高":
            ws.cell(row=er, column=2).fill = HIGH_FILL
    _autosize(ws, [5, 8, 12, 48, 18, 10, 9, 20, 10, 11, 11, 16, 20, 46, 70, 34])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf
