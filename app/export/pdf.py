"""PDF 导出（weasyprint）。依赖系统库缺失时抛 PdfUnavailable，由调用方降级。"""
from __future__ import annotations

import html as _html
import json
from datetime import datetime
from io import BytesIO

from app.db import query


class PdfUnavailable(RuntimeError):
    """weasyprint 或系统依赖不可用。"""


def _esc(v) -> str:
    return _html.escape(str(v if v is not None else ""))


def _loads(v):
    if not v:
        return []
    try:
        return json.loads(v)
    except Exception:
        return []


CSS = """
@page { size: A4 landscape; margin: 12mm 10mm 14mm 10mm;
        @bottom-center { content: "第 " counter(page) " 页 / 共 " counter(pages) " 页";
                         font-size: 8pt; color: #888; } }
* { box-sizing: border-box; }
body { font-family: "Noto Sans CJK SC","WenQuanYi Zen Hei","Microsoft YaHei",sans-serif;
       font-size: 8.5pt; color: #222; margin: 0; }
h1 { font-size: 15pt; color: #1F4E79; margin: 0 0 2mm 0; }
.meta { font-size: 7.5pt; color: #777; margin-bottom: 4mm; line-height: 1.5; }
table { width: 100%; border-collapse: collapse; }
th { background: #1F4E79; color: #fff; font-size: 8pt; padding: 2mm 1.5mm;
     text-align: center; border: 0.4pt solid #9bb3c9; }
td { padding: 1.8mm 1.5mm; border: 0.4pt solid #cfd8e3; vertical-align: top;
     font-size: 7.8pt; line-height: 1.45; }
tr.high td { background: #FFF2CC; }
tr.overdue td { background: #FFE0E0; }
.c { text-align: center; }
.badge { display:inline-block; padding: 0.4mm 1.4mm; border-radius: 1mm;
         font-size: 7pt; color: #fff; }
.b-high { background:#C00000; } .b-mid { background:#BF8F00; } .b-low { background:#548235; }
"""


def build_ledger_pdf(assessment: str | None = None) -> BytesIO:
    try:
        from weasyprint import HTML  # noqa: WPS433
    except Exception as e:  # 系统库缺失
        raise PdfUnavailable(f"weasyprint 不可用: {e}") from e

    sql = """SELECT l.*, d.title, d.doc_no, d.doc_type, d.issuer, d.pub_date,
                    d.effect_date, d.source_url, d.fetched_at, d.content_hash, d.risk_level,
                    a.summary, a.actions
             FROM ledger l JOIN documents d ON d.id = l.document_id
             LEFT JOIN analyses a ON a.document_id = d.id WHERE 1=1"""
    params: list = []
    if assessment:
        sql += " AND l.assessment = ?"
        params.append(assessment)
    sql += " ORDER BY CASE d.risk_level WHEN '高' THEN 0 WHEN '中' THEN 1 ELSE 2 END, d.pub_date DESC"
    rows = [dict(r) for r in query(sql, params)]

    today = datetime.now().strftime("%Y-%m-%d")
    head = ["序号", "风险", "文件名称", "文号/标准号", "类型", "发布日期", "实施日期",
            "适用性", "合规义务要点", "责任部门/人", "期限", "进度", "来源与留痕"]

    body_rows: list[str] = []
    for i, r in enumerate(rows, 1):
        kp = _loads(r.get("key_points"))
        pts = _loads(r.get("requirement")) or [
            (p.get("content") if isinstance(p, dict) else str(p)) for p in kp][:5]
        due = (r.get("due_date") or "")[:10]
        overdue = bool(due and due < today and (r.get("progress") or "") != "已完成")
        cls = "overdue" if overdue else ("high" if r.get("risk_level") == "高" else "")
        lv = r.get("risk_level") or ""
        badge = {"高": "b-high", "中": "b-mid", "低": "b-low"}.get(lv, "b-low")
        trace = (f"URL: {_esc(r.get('source_url'))}<br/>"
                 f"抓取: {_esc((r.get('fetched_at') or '')[:19])}<br/>"
                 f"哈希: {_esc((r.get('content_hash') or '')[:16])}")
        body_rows.append(f"""<tr class="{cls}">
<td class="c">{i}</td>
<td class="c"><span class="badge {badge}">{_esc(lv)}</span></td>
<td>{_esc(r.get('title'))}</td>
<td class="c">{_esc(r.get('doc_no'))}</td>
<td class="c">{_esc(r.get('doc_type'))}</td>
<td class="c">{_esc((r.get('pub_date') or '')[:10])}</td>
<td class="c">{_esc((r.get('effect_date') or '')[:10])}</td>
<td class="c">{_esc(r.get('assessment'))}</td>
<td>{'<br/>'.join('· ' + _esc(p) for p in pts[:5])}</td>
<td class="c">{_esc(r.get('owner_dept'))} {_esc(r.get('owner_person'))}</td>
<td class="c">{_esc(due)}{'<br/><b>已超期</b>' if overdue else ''}</td>
<td class="c">{_esc(r.get('progress'))}</td>
<td style="font-size:6.5pt">{trace}</td>
</tr>""")

    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<style>{CSS}</style></head><body>
<h1>安全生产法规标准合规台账</h1>
<div class="meta">
导出时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}　|　
筛选：适用性={_esc(assessment or '全部')}　|　
条目数：{len(rows)}<br/>
数据来源：应急管理部、国家标准全文公开系统、全国标准信息公共服务平台<br/>
证据留存：每条记录附来源URL、抓取时间与原文SHA-256哈希，原文快照可核验举证
</div>
<table><thead><tr>{''.join(f'<th>{h}</th>' for h in head)}</tr></thead>
<tbody>{''.join(body_rows) if body_rows else '<tr><td colspan="13" class="c">暂无台账数据</td></tr>'}</tbody>
</table></body></html>"""

    buf = BytesIO()
    try:
        HTML(string=html).write_pdf(buf)
    except Exception as e:
        raise PdfUnavailable(f"PDF 渲染失败: {e}") from e
    buf.seek(0)
    return buf


def pdf_available() -> bool:
    try:
        import weasyprint  # noqa: F401
        return True
    except Exception:
        return False
