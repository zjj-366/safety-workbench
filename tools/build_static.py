#!/usr/bin/env python3
"""把服务版数据库打包成「单文件网页版」工作台。

用法：
    python tools/build_static.py                    # 读 data/app.db → 输出到 /workspace
    python tools/build_static.py --db 路径 --out 路径

产物是一个自包含 HTML：双击即可用浏览器打开，无需服务器、无需联网。
服务版每次抓取/分析后重新运行本脚本，即可得到最新数据快照的网页版。
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# GitHub Actions 等 CI 服务器通常用 UTC；统一按北京时间(UTC+8)生成快照时间，
# 避免网页上显示的时间比实际晚 8 小时。
_BEIJING_TZ = timezone(timedelta(hours=8))


def _now_cn() -> datetime:
    """返回当前北京时间（带时区），本地/云端显示一致。"""
    return datetime.now(_BEIJING_TZ)

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = Path(__file__).resolve().parent / "static_template.html"

SOURCE_DESC = {
    "mem_tzgg": "应急管理部通知公告栏目：部令、公告、通知（含正文、文号、生效日提取）",
    "mem_zcfg": "应急管理部政策法规栏目（自动探测）：法律法规、部门规章、征求意见稿",
    "openstd_gb": "国家标准全文公开系统最新发布：GB/GB-T，按安全生产相关性词典强过滤",
    "hbba_std": "全国标准信息公共服务平台行业标准：AQ/KA/YJ/XF/TSG 直接准入，化工/煤碳/建筑等高危行业须叠加强安全关键词",
}


def _loads(v, default):
    if not v:
        return default
    try:
        out = json.loads(v)
        return out if out is not None else default
    except Exception:
        return default


def export_data(db_path: Path) -> dict:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    q = lambda s, *p: conn.execute(s, p).fetchall()

    sources = {r["key"]: dict(r) for r in q("SELECT * FROM sources")}
    analyses = {r["document_id"]: dict(r) for r in q("SELECT * FROM analyses")}
    changes = {}
    for r in q("SELECT document_id, change_type, field, detected_at FROM doc_changes "
               "ORDER BY detected_at DESC LIMIT 300"):
        changes.setdefault(r["document_id"], []).append(
            {"change_type": r["change_type"], "field": r["field"],
             "detected_at": (r["detected_at"] or "")[:10]})

    docs = []
    for r in q("SELECT * FROM documents ORDER BY pub_date DESC, id DESC"):
        d = dict(r)
        a = analyses.get(d["id"], {})
        src = sources.get(d["source_key"] or "", {})
        doc = {
            "id": d["id"],
            "title": d["title"],
            "doc_no": d["doc_no"] or "",
            "doc_type": d["doc_type"] or "",
            "status": d["status"] or "",
            "issuer": d["issuer"] or "",
            "region": d["region"] or "",
            "pub_date": d["pub_date"] or "",
            "effect_date": d["effect_date"] or "",
            "risk_level": d["risk_level"] or "",
            "themes": _loads(d.get("themes"), []),
            "source_key": d["source_key"] or "",
            "source_name": src.get("name", d["source_key"] or ""),
            "source_url": d["source_url"] or "",
            # 分析结果
            "summary": a.get("summary") or "",
            "reason": a.get("reason") or "",
            "reason_evidence": _loads(a.get("reason_evidence"), []),
            "key_points": _loads(a.get("key_points"), []),
            "impact_industries": _loads(a.get("impact_industries"), []),
            "impact_roles": _loads(a.get("impact_roles"), []),
            "impact_scope": a.get("impact_scope") or "",
            "actions": _loads(a.get("actions"), []),
            "risk_basis": a.get("risk_basis") or "",
            "engine": a.get("engine") or "",
            "confidence": a.get("confidence"),
            # 检索用正文（前 900 字足够建倒排记忆 + 命中摘要）
            "text": (d.get("full_text") or d.get("raw_excerpt") or "")[:900],
            "changes": changes.get(d["id"], [])[:5],
        }
        docs.append(doc)

    dates = sorted({d["pub_date"][:10] for d in docs if (d.get("pub_date") or "")[:10]})
    return {
        "app": "安全生产法律法规标准工作台",
        "generated_at": _now_cn().strftime("%Y-%m-%d %H:%M"),
        "doc_count": len(docs),
        "date_from": dates[0] if dates else "",
        "date_to": dates[-1] if dates else "",
        "window_from": (date.today() - timedelta(days=365)).isoformat(),
        "window_days": 365,
        "sources": [
            {"key": s["key"], "name": s["name"], "channel": s.get("channel", ""),
             "region": s.get("region", ""), "desc": SOURCE_DESC.get(s["key"], "")}
            for s in sources.values() if s.get("key") != "_" and not str(s["key"]).startswith("_")
        ] or [{"key": "mem", "name": "应急管理部等官方渠道", "channel": "-", "region": "国家级",
               "desc": "本期数据快照来源"}],
        "docs": docs,
    }


def js_safe(s: str) -> str:
    """内联进 <script> 的安全处理：防 </script> 逃逸、防 U+2028/2029 断行。"""
    return (s.replace("</", "<\\/")
             .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))


def _apply_ui_fixes(tpl: str) -> str:
    """对任意版本模板强制套用界面修复，避免依赖模板文件是否更新成功。

    1) 侧边栏层级必须高于遮罩层(z-index 50)，否则手机上菜单发暗且点不动。
    2) 静态版移除「立即更新」按钮及其后端探测函数（静态版没有后端，点了无用）。
    幂等：重复执行不会破坏已修复的模板。
    """
    # 1) 侧边栏层级：把 .sidebar 规则里的 z-index:40(或更低)统一提到 55
    def _fix_sidebar(m: re.Match) -> str:
        block = m.group(0)
        return re.sub(r"z-index:\s*\d+", "z-index:55", block, count=1)

    tpl = re.sub(r"\.sidebar\s*\{[^}]*\}", _fix_sidebar, tpl, count=1)

    # 2) 删除顶部「立即更新」按钮
    #    GitHub 上传会给标签注入 data-page-node-id 属性和 HTML 注释，
    #    所以这里按 onclick 属性定位整个 <button>...</button>，不限制属性顺序与内容。
    tpl = re.sub(
        r'\s*<button\b[^>]*\bonclick="(?:refreshStatic|fetchNow)\(\)"[^>]*>.*?</button\s*>',
        "", tpl, flags=re.S,
    )
    #    兜底：清掉可能残留的按钮内文字
    tpl = re.sub(r'\s*<button\b[^>]*>\s*[↻⬇]?\s*立即更新\s*</button\s*>', "", tpl)
    # 3) 删除静态版专用的 refreshStatic 函数块（幂等）
    tpl = re.sub(
        r"/\*\s*=+\s*立即更新（探测服务端）\s*=+\s*\*/.*?(?=/\*\s*=+\s*视图：趋势\s*=+\s*\*/)",
        "", tpl, flags=re.S,
    )

    # 4) 字体大小控件（幂等兜底注入）：即使模板文件未更新成功，构建出的网页也带放大/缩小。
    font_css = (
        ".fontctl{display:inline-flex;align-items:center;gap:1px;background:#f0f2f6;border-radius:9px;padding:2px;flex:0 0 auto}"
        ".fontctl button{border:none;background:transparent;width:26px;height:26px;border-radius:7px;font-weight:800;font-size:13px;color:inherit;line-height:1;padding:0}"
        ".fontctl button:hover{background:#e2e6ec}.fontctl button:disabled{opacity:.35;cursor:default}"
        ".fontctl .fpct{min-width:40px;text-align:center;font-size:11px;opacity:.7;font-weight:700;cursor:pointer;user-select:none}"
    )
    font_html = (
        '<div class="fontctl" aria-label="字体大小">'
        '<button id="fontMinus" title="缩小字体" aria-label="缩小字体">A−</button>'
        '<span class="fpct" id="fontPct" title="点击恢复默认" style="cursor:pointer">100%</span>'
        '<button id="fontPlus" title="放大字体" aria-label="放大字体">A+</button></div>'
    )
    font_js = r"""
/* ===== 字体大小（构建兜底注入，幂等） ===== */
var FONT_LEVELS=[0.85,1,1.15,1.3,1.5,1.75];
var fontIdx=1;try{var _fv=JSON.parse(localStorage.getItem("safety_font_idx"));if(Number.isInteger(_fv)&&_fv>=0&&_fv<FONT_LEVELS.length)fontIdx=_fv;}catch(e){}
function applyFontScale(save){
  var scale=FONT_LEVELS[fontIdx];
  var view=document.querySelector("#view");if(view)view.style.zoom=scale;
  var db=document.querySelector("#drawerBody");if(db)db.style.zoom=scale;
  var label=document.querySelector("#fontPct");if(label)label.textContent=Math.round(scale*100)+"%";
  var m=document.getElementById("fontMinus"),p=document.getElementById("fontPlus");
  if(m)m.disabled=(fontIdx<=0);if(p)p.disabled=(fontIdx>=FONT_LEVELS.length-1);
  if(save){try{localStorage.setItem("safety_font_idx",JSON.stringify(fontIdx));}catch(e){}}
}
(function initFontCtl(){
  var m=document.getElementById("fontMinus"),p=document.getElementById("fontPlus"),l=document.getElementById("fontPct");
  if(m)m.onclick=function(){if(fontIdx>0){fontIdx--;applyFontScale(true);}};
  if(p)p.onclick=function(){if(fontIdx<FONT_LEVELS.length-1){fontIdx++;applyFontScale(true);}};
  if(l)l.onclick=function(){fontIdx=1;applyFontScale(true);};
  applyFontScale(false);
})();
"""
    if ".fontctl" not in tpl:
        tpl = tpl.replace("</style>", "\n" + font_css + "\n</style>", 1)
    if 'id="fontMinus"' not in tpl:
        tpl = tpl.replace('<div class="spacer"></div>', '<div class="spacer"></div>' + font_html, 1)
    if "FONT_LEVELS" not in tpl:
        tpl = tpl.replace("</script>", "\n" + font_js + "\n</script>", 1)
    return tpl


def build(db_path: Path, out_path: Path) -> Path:
    data = export_data(db_path)
    tpl = TEMPLATE.read_text(encoding="utf-8")
    tpl = _apply_ui_fixes(tpl)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    html = tpl.replace("__SAFETY_DATA_JSON__", js_safe(payload))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    size_mb = out_path.stat().st_size / 1e6
    print(f"[build] 文档 {data['doc_count']} 篇 · 输出 {out_path} · {size_mb:.2f} MB")
    return out_path


def main() -> None:
    ap = argparse.ArgumentParser(description="生成单文件网页版工作台")
    ap.add_argument("--db", default=str(ROOT / "data" / "app.db"), help="服务版 SQLite 路径")
    ap.add_argument("--out", default=str(ROOT / "安全生产法规标准工作台_网页版.html"), help="输出 HTML 路径")
    args = ap.parse_args()
    db = Path(args.db)
    if not db.exists():
        print(f"[build] 数据库不存在：{db}", file=sys.stderr)
        sys.exit(1)
    build(db, Path(args.out))


if __name__ == "__main__":
    main()
