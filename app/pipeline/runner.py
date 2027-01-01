"""抓取编排：遍历源 → 抓取 → 详情 → 归一 → 过滤 → 去重入库 → 分析。"""
from __future__ import annotations

import json
import threading
import traceback
from datetime import datetime

from app.config import settings
from app.db import (execute, get_setting, index_document, query, query_one,
                    row_to_dict, set_setting)
from app.fetchers import build_fetcher
from app.fetchers.base import RawItem
from app.fetchers.hbba_std import passes_whitelist as hbba_whitelist
from app.fetchers.openstd_gb import is_safety_related as gb_safety_related
from app.pipeline import relevance as rel
from app.pipeline.classify import classify
from app.pipeline.dedup import compute_uid, content_hash, diff_fields
from app.pipeline.normalize import to_document_dict

CHANGE_FIELDS = ["title", "status", "effect_date", "supersedes", "pub_date"]

# 全量抓取互斥锁（避免手动触发与定时任务并发）
_run_lock = threading.Lock()

# 抓取进行中的状态（供前端轮询）
RUN_STATE: dict = {"running": False, "current": "", "progress": "", "started_at": ""}


def _log(msg: str) -> None:
    print(f"[pipeline] {msg}", flush=True)


def _load_enabled_sources() -> list[dict]:
    rows = query("SELECT * FROM sources WHERE enabled = 1 ORDER BY id")
    return [dict(r) for r in rows]


def _update_source(source_id: int, **kw) -> None:
    if not kw:
        return
    sets = ", ".join(f"{k} = ?" for k in kw)
    execute(f"UPDATE sources SET {sets} WHERE id = ?", list(kw.values()) + [source_id])


def _save_document(doc: dict, source: dict, cls: dict, score: float) -> tuple[str, int | None]:
    """入库或更新，返回 (动作, document_id)。"""
    uid = compute_uid(doc)
    c_hash = content_hash(doc.get("full_text"), doc.get("title"))
    existing = query_one("SELECT * FROM documents WHERE doc_uid = ?", (uid,))
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    themes_json = json.dumps(cls.get("themes") or [], ensure_ascii=False)

    if existing is None:
        doc_id = execute(
            """INSERT INTO documents(
                 doc_uid, doc_type, title, doc_no, issuer, region, status, standard_kind,
                 ics, pub_date, effect_date, supersedes, source_id, source_key, source_url,
                 snapshot_path, content_hash, raw_excerpt, full_text, fetched_at,
                 published_at, relevance, themes, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (uid, doc["doc_type"], doc["title"], doc["doc_no"], doc["issuer"], doc["region"],
             doc["status"], doc["standard_kind"], doc["ics"], doc["pub_date"], doc["effect_date"],
             doc["supersedes"], source["id"], source["key"], doc["source_url"],
             doc.get("snapshot_path"), c_hash, doc["raw_excerpt"], doc["full_text"],
             doc["fetched_at"], doc["published_at"], score, themes_json, now),
        )
        index_document(doc_id, doc["title"], doc.get("doc_no") or "",
                       doc.get("issuer") or "", doc.get("full_text") or "",
                       " ".join(cls.get("themes") or []))
        execute("""INSERT INTO doc_changes(document_id, change_type, new_hash)
                   VALUES (?,?,?)""", (doc_id, "new", c_hash))
        return "new", doc_id

    # 已存在：检测变更
    old = dict(existing)
    changes = diff_fields(old, {**doc, "status": doc["status"]}, CHANGE_FIELDS)
    if old.get("content_hash") != c_hash and not changes:
        changes.append({"field": "content", "old": old.get("content_hash"), "new": c_hash})

    if not changes:
        execute("UPDATE documents SET fetched_at = ?, relevance = MAX(relevance, ?) WHERE id = ?",
                (doc["fetched_at"], score, old["id"]))
        return "skip", old["id"]

    # 更新主表
    execute(
        """UPDATE documents SET title=?, status=?, effect_date=?, supersedes=?, pub_date=?,
               full_text=COALESCE(NULLIF(?,''), full_text),
               raw_excerpt=COALESCE(NULLIF(?,''), raw_excerpt),
               content_hash=?, relevance=MAX(relevance, ?), themes=?, updated_at=?
           WHERE id=?""",
        (doc["title"], doc["status"], doc["effect_date"], doc["supersedes"], doc["pub_date"],
         doc.get("full_text") or "", doc.get("raw_excerpt") or "",
         c_hash, score, themes_json, now, old["id"]),
    )
    for ch in changes:
        ctype = "status_change" if ch["field"] == "status" else "content_change"
        execute(
            """INSERT INTO doc_changes(document_id, change_type, field, old_value, new_value,
                                       prev_hash, new_hash) VALUES (?,?,?,?,?,?,?)""",
            (old["id"], ctype, ch["field"], str(ch["old"]), str(ch["new"]),
             old.get("content_hash"), c_hash),
        )
    index_document(old["id"], doc["title"], doc.get("doc_no") or "",
                   doc.get("issuer") or "", doc.get("full_text") or "",
                   " ".join(cls.get("themes") or []))
    return "updated", old["id"]


def fetch_source(source: dict, do_detail: bool = True) -> dict:
    """抓取单个源并入库。返回统计信息。"""
    started = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    stats = {"source": source["key"], "found": 0, "new": 0, "updated": 0,
             "filtered": 0, "skipped": 0, "status": "ok", "message": ""}
    run_id = execute(
        "INSERT INTO fetch_runs(source_id, source_key, started_at, status) VALUES (?,?,?,?)",
        (source["id"], source["key"], started, "running"),
    )

    threshold = float(settings.get("analysis.relevance_threshold", 2))
    detail_limit = int(settings.get("fetch.detail_limit", 40))
    fetcher = None
    try:
        fetcher = build_fetcher(source)
        result = fetcher.fetch()
        stats["status"] = result.status
        stats["message"] = result.message
        stats["found"] = len(result.items)

        # 详情抓取（仅需要且有正文能力的源），限制条数控制耗时
        if do_detail and result.items:
            need = [it for it in result.items if it.extra.get("need_detail")][:detail_limit]
            detail_fn = getattr(fetcher, "fetch_detail", None)
            if detail_fn:
                for it in need:
                    try:
                        detail_fn(it)
                        if it.raw_html:
                            snap, digest = fetcher.save_snapshot(it.raw_html)
                            it.extra["snapshot_path"] = snap
                    except Exception as e:
                        _log(f"详情失败 {it.url[:70]}: {e}")

        for item in result.items:
            try:
                doc = to_document_dict(item)
                doc["snapshot_path"] = item.extra.get("snapshot_path")

                # 源级白名单（行业标准平台量大，先做前缀/机构白名单）
                if source["key"] == "hbba_std" and not hbba_whitelist(item):
                    stats["filtered"] += 1
                    continue

                # 国标全量库近一年约 5500 条，启用安全生产关键词强过滤避免无关标准淹没工作台
                if (source["key"] == "openstd_gb"
                        and settings.get("fetch.gb_safety_only", True)
                        and not gb_safety_related(doc.get("title") or "",
                                                  doc.get("ics"), doc.get("doc_no"))):
                    stats["filtered"] += 1
                    continue

                ok, score, why = rel.is_relevant(doc, threshold)
                if not ok:
                    stats["filtered"] += 1
                    continue

                cls = classify(doc)
                action, doc_id = _save_document(doc, source, cls, score)
                if action == "new":
                    stats["new"] += 1
                    # 新增即分析
                    if settings.get("analysis.auto_analyze", True) and doc_id:
                        from app.analysis.engine import analyze_document
                        analyze_document(doc_id)
                elif action == "updated":
                    stats["updated"] += 1
                    if doc_id:
                        from app.analysis.engine import analyze_document
                        analyze_document(doc_id)
                else:
                    stats["skipped"] += 1
            except Exception as e:
                _log(f"入库失败 {item.title[:50]}: {type(e).__name__}: {e}")

        # 源健康度
        fail_threshold = int(settings.get("fetch.fail_threshold", 3))
        fail_count = 0 if stats["status"] in ("ok", "partial") else int(source.get("fail_count") or 0) + 1
        enabled = source.get("enabled", 1)
        auto_disabled = ""
        if fail_count >= fail_threshold and enabled:
            enabled = 0
            auto_disabled = f"（连续失败 {fail_count} 次，已自动禁用）"
        _update_source(
            source["id"],
            last_run_at=started, last_status=stats["status"],
            last_error=(stats["message"] or "")[:500],
            fail_count=fail_count, enabled=enabled,
            items_total=int(source.get("items_total") or 0) + stats["new"],
        )
        if auto_disabled:
            stats["message"] += auto_disabled

    except Exception as e:
        stats["status"] = "fail"
        stats["message"] = f"{type(e).__name__}: {e}"
        _log(f"源 {source['key']} 失败: {traceback.format_exc()}")
        _update_source(source["id"], last_run_at=started, last_status="fail",
                       last_error=stats["message"][:500],
                       fail_count=int(source.get("fail_count") or 0) + 1)
    finally:
        if fetcher:
            fetcher.close()

    finished = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    execute(
        """UPDATE fetch_runs SET finished_at=?, status=?, items_found=?, items_new=?,
               items_updated=?, items_filtered=?, message=? WHERE id=?""",
        (finished, stats["status"], stats["found"], stats["new"], stats["updated"],
         stats["filtered"], (stats["message"] or "")[:500], run_id),
    )
    return stats


def run_all(sources: list[dict] | None = None, do_detail: bool = True,
            analyze: bool = True) -> dict:
    """全量抓取。返回汇总统计。"""
    if not _run_lock.acquire(blocking=False):
        return {"status": "busy", "message": "已有抓取任务在运行中", "sources": []}

    summary = {"status": "ok", "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "sources": [], "new": 0, "updated": 0, "filtered": 0}
    try:
        RUN_STATE.update(running=True, current="", progress="准备中", started_at=summary["started_at"])
        srcs = sources if sources is not None else _load_enabled_sources()
        for i, s in enumerate(srcs, 1):
            RUN_STATE.update(current=s["key"], progress=f"[{i}/{len(srcs)}] {s['name']}")
            _log(f"抓取 {s['key']} ...")
            st = fetch_source(s, do_detail=do_detail)
            summary["sources"].append(st)
            summary["new"] += st["new"]
            summary["updated"] += st["updated"]
            summary["filtered"] += st["filtered"]
            _log(f"  → {st['status']} 新增{st['new']} 更新{st['updated']} 过滤{st['filtered']}")

        if analysis_needed := (analyze and summary["new"] + summary["updated"] > 0):
            from app.analysis.trend import rebuild_trends
            rebuild_trends()

        failed = [s for s in summary["sources"] if s["status"] == "fail"]
        summary["status"] = "fail" if failed and len(failed) == len(summary["sources"]) else \
                            ("partial" if failed else "ok")
        summary["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        set_setting("last_fetch_at", summary["finished_at"])
        set_setting("last_fetch_status", summary["status"])
    finally:
        RUN_STATE.update(running=False, current="", progress="")
        _run_lock.release()
    return summary


def pending_analysis_count() -> int:
    row = query_one("""SELECT COUNT(*) AS c FROM documents d
                       LEFT JOIN analyses a ON a.document_id = d.id
                       WHERE a.id IS NULL""")
    return row["c"] if row else 0
