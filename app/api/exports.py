"""导出 API：Excel / PDF 下载。"""
from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

from fastapi import APIRouter, Query
from fastapi.responses import Response

from app.export.excel import (build_documents_workbook, build_ledger_workbook,
                              build_topic_workbook)
from app.export.pdf import PdfUnavailable, build_ledger_pdf, pdf_available

router = APIRouter(prefix="/api/export", tags=["export"])


def _filename(prefix: str, ext: str) -> str:
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.{ext}"


def _disposition(name: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(name)}"


@router.get("/ledger.xlsx")
def export_ledger_excel(assessment: str | None = None, progress: str | None = None,
                        risk: str | None = None):
    buf = build_ledger_workbook(assessment, progress, risk)
    name = _filename("安全生产合规台账", "xlsx")
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _disposition(name)},
    )


@router.get("/topic.xlsx")
def export_topic_excel(kw: str = Query(..., min_length=1, max_length=50),
                       days: int | None = Query(None, ge=1, le=3650)):
    """主题专题档案导出（概览/清单/要点与动作）。"""
    buf = build_topic_workbook(kw.strip(), days=days)
    name = _filename(f"专题资料_{kw.strip()[:20]}", "xlsx")
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _disposition(name)},
    )


@router.get("/documents.xlsx")
def export_documents_excel(risk: str | None = None, doc_type: str | None = None,
                           days: int | None = None,
                           category: str | None = Query(None, pattern="^(law|standard)$")):
    buf = build_documents_workbook(risk, doc_type, days, category)
    prefix = {"law": "法律库清单", "standard": "标准库清单"}.get(category or "", "安全生产法规标准清单")
    name = _filename(prefix, "xlsx")
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": _disposition(name)},
    )


@router.get("/ledger.pdf")
def export_ledger_pdf(assessment: str | None = None):
    if not pdf_available():
        return Response(
            content='{"ok":false,"message":"PDF 组件不可用，请使用 Excel 导出"}',
            status_code=503, media_type="application/json")
    try:
        buf = build_ledger_pdf(assessment)
    except PdfUnavailable as e:
        return Response(
            content=f'{{"ok":false,"message":"{str(e)[:120]}"}}',
            status_code=503, media_type="application/json")
    name = _filename("安全生产合规台账", "pdf")
    return Response(content=buf.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": _disposition(name)})


@router.get("/capabilities")
def capabilities():
    return {"excel": True, "pdf": pdf_available()}
