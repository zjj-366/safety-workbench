"""通道2：国家标准全文公开系统（GB / GB-T）。

实测列表 URL：
  https://openstd.samr.gov.cn/bzgk/gb/std_list_type
    ?r=<rand>&page=1&pageSize=25&p.p90=circulation_date&p.p91=desc
需 Referer: https://openstd.samr.gov.cn/bzgk/gb/
数据行：<tr> 内 showInfo('<guid>')，td 为
  [序号, 标准号, 是否采标, 标准名称, 状态, 发布日期, 实施日期, 操作]
详情页：https://openstd.samr.gov.cn/bzgk/gb/newGbInfo?hcno=<guid>
"""
from __future__ import annotations

import random
import re
from datetime import date, timedelta

from app.config import settings
from app.db import get_setting, set_setting
from app.fetchers.base import BaseFetcher, FetchResult, RawItem, parse_date

_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_TD_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)
_GUID_RE = re.compile(r"showInfo\('([^']+)'\)")
_STD_NO_RE = re.compile(r"^(GB/?T?|GBZ|GB)\s*(\d{3,5})(?:\.(\d+))?[-—](\d{4})$", re.I)


class OpenstdGbFetcher(BaseFetcher):
    key = "openstd_gb"
    channel = "openstd_gb"

    def _list_url(self, page: int) -> str:
        base = self.source["url"]
        page_size = int(self.cfg.get("page_size") or 25)
        return (f"{base}?r={random.random()}&page={page}&pageSize={page_size}"
                f"&p.p90=circulation_date&p.p91=desc")

    def fetch(self) -> FetchResult:
        items: list[RawItem] = []
        seen: set[str] = set()
        errors: list[str] = []
        referer = self.cfg.get("referer", "https://openstd.samr.gov.cn/bzgk/gb/")
        headers = {"Referer": referer}

        # 近一年留存窗口 + 断点记忆：
        #   首次运行：从最新一直翻到一年前，补齐历史缺口；
        #   之后每天：只翻到「上次成功运行日」之前，通常 1~20 页即可完成增量。
        #   若间隔很久未运行，cutoff 会把起点拉回近一年窗口，不会漏。
        today = date.today()
        retention = int(settings.get("fetch.retention_days", 365) or 365)
        cutoff = (today - timedelta(days=retention)).isoformat()
        try:
            last_done = get_setting("gb_backfill_date", "")
        except Exception:  # noqa: BLE001  数据库尚未初始化时退化为只用 cutoff
            last_done = ""
        stop_date = max(cutoff, last_done) if last_done else cutoff
        max_pages = int(settings.get("fetch.gb_max_pages", 240) or 240)
        reached_boundary = False

        for page in range(1, max_pages + 1):
            url = self._list_url(page)
            try:
                html = self.get_html(url, headers=headers)
            except Exception as e:
                errors.append(f"p{page}: {e}")
                if page == 1:
                    return FetchResult(status="fail", message="; ".join(errors))
                break

            found = 0
            page_min_pub = ""
            page_beyond = False
            for row in _ROW_RE.findall(html):
                if "showInfo(" not in row:
                    continue
                guid_m = _GUID_RE.search(row)
                tds = [self._clean(t) for t in _TD_RE.findall(row)]
                if len(tds) < 5 or not guid_m:
                    continue
                # [序号, 标准号, 是否采标, 标准名称, 状态, 发布日期, 实施日期, 操作]
                std_no, name = tds[1], tds[3] if len(tds) > 3 else ""
                status = tds[4] if len(tds) > 4 else "现行"
                pub = parse_date(tds[5]) if len(tds) > 5 else None
                effect = parse_date(tds[6]) if len(tds) > 6 else None
                if not std_no or not name:
                    continue
                if pub:
                    if not page_min_pub or pub < page_min_pub:
                        page_min_pub = pub
                    if pub < stop_date:
                        page_beyond = True
                        continue
                if std_no in seen:
                    continue
                seen.add(std_no)
                found += 1
                items.append(self._build_item(std_no, name, status, pub, effect, guid_m.group(1)))

            if found == 0 and not page_beyond:
                break
            # 本页已触及留存窗口/上次断点：区间已完整抓完，记录本次运行日作为下次增量起点
            if page_beyond:
                reached_boundary = True
                break

        if reached_boundary:
            try:
                set_setting("gb_backfill_date", today.isoformat())
            except Exception:  # noqa: BLE001
                pass

        status = "ok" if not errors else "partial"
        return FetchResult(items=items, status=status, message="; ".join(errors))

    @staticmethod
    def _clean(raw: str) -> str:
        t = re.sub(r"<[^>]+>", "", raw or "")
        t = re.sub(r"&nbsp;|&#160;", " ", t)
        return re.sub(r"\s+", " ", t).strip()

    def _build_item(self, std_no: str, name: str, status: str,
                    pub: str | None, effect: str | None, guid: str) -> RawItem:
        m = _STD_NO_RE.match(std_no.replace(" ", ""))
        kind = "推荐性" if (m and "T" in m.group(1).upper()) else ("强制性" if m else None)
        doc_type = "gb_t" if kind == "推荐性" else "gb"
        detail_base = self.cfg.get("detail_base", "https://openstd.samr.gov.cn/bzgk/gb/newGbInfo?hcno=")

        return RawItem(
            title=f"{std_no} {name}",
            url=f"{detail_base}{guid}",
            published_at=pub,
            effect_date=effect,
            doc_no=std_no,
            doc_type=doc_type,
            status=status or "现行",
            issuer="国家市场监督管理总局 / 国家标准化管理委员会",
            region="国家级",
            standard_kind=kind,
            extra={"guid": guid, "std_name": name, "need_detail": False},
        )


# ----------------------------------------------------------------------
# 安全生产相关性关键词（用于国标全量库的强过滤，7万+条必须过滤）
# ----------------------------------------------------------------------
SAFETY_KEYWORDS = [
    # 安全基础
    "安全", "危险", "危害", "风险", "事故", "应急", "救援", "防灾", "减灾",
    "防护", "个体防护", "劳保", "职业健康", "职业病",
    # 高危行业
    "消防", "火灾", "防爆", "爆炸", "易燃", "可燃", "化学品", "危险化学品",
    "化工", "石化", "石油", "天然气", "燃气", "矿山", "煤矿", "非煤矿山",
    "尾矿", "井下", "爆破", "烟花爆竹", "民爆", "金属冶炼", "粉尘",
    "有限空间", "高处作业", "动火", "吊装", "检修", "电气安全",
    # 设备与工程
    "特种设备", "压力容器", "压力管道", "锅炉", "起重机械", "电梯",
    "建筑施工", "施工安全", "脚手架", "基坑", "模板",
    # 管理与培训
    "安全生产", "安全管理", "安全评价", "安全标志", "安全规程",
    "安全培训", "安全帽", "安全带", "安全网", "安全阀", "检测报警",
    "泄漏", "通风", "除尘", "噪声", "照明安全", "接地", "静电",
]
_SAFETY_RE = re.compile("|".join(re.escape(k) for k in SAFETY_KEYWORDS))


def is_safety_related(title: str, ics: str | None, doc_no: str | None) -> bool:
    """判断标准是否与安全生产相关。ICS 13=环保/保健/安全。"""
    if ics and str(ics).strip().startswith("13"):
        return True
    if title and _SAFETY_RE.search(title):
        return True
    return False
