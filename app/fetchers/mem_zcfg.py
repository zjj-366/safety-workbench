"""通道4：应急管理部 · 政策法规栏目（自动探测有效子栏目）。

实测：https://www.mem.gov.cn/gk/ 可访问且含栏目导航；
      zdlyxx / flfg 等猜测路径 404。
策略：从 /gk/ 页面自动发现命中"法规/规章/规范性文件/法律"关键词的子栏目，
      逐个抓取；找不到任何有效栏目则返回 fail（不阻塞主流程）。
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from app.fetchers.base import BaseFetcher, FetchResult, RawItem
from app.fetchers.mem_tzgg import MemTzggFetcher

_COLUMN_HINTS = ["法律法规", "法规", "规章", "规范性文件", "政策", "文件", "标准"]
_LINK_RE = re.compile(r"href=[\"']([^\"']+)[\"'][^>]*>\s*([^<]{2,40}?)\s*</a>", re.S | re.I)
_DETAIL_RE = re.compile(r"href=[\"']([^\"']*t\d{8}_\d+\.shtml)[\"']\s*[^>]*>(.*?)</a>", re.S | re.I)


class MemZcfgFetcher(BaseFetcher):
    key = "mem_zcfg"
    channel = "mem_zcfg"

    def fetch(self) -> FetchResult:
        base = self.source["url"]
        errors: list[str] = []
        try:
            html = self.get_html(base)
        except Exception as e:
            return FetchResult(status="fail", message=f"栏目入口不可达: {e}")

        columns = self._discover_columns(html, base)
        if not columns:
            return FetchResult(
                status="fail",
                message="未自动发现有效法规栏目，可在「源管理」中手动填写栏目地址后启用",
            )

        items: list[RawItem] = []
        seen: set[str] = set()
        for col_url, col_name in columns[:3]:
            try:
                sub_html = self.get_html(col_url)
            except Exception as e:
                errors.append(f"{col_name}: {e}")
                continue
            for href, raw_title in _DETAIL_RE.findall(sub_html):
                abs_url = urljoin(col_url, href)
                if abs_url in seen:
                    continue
                title = MemTzggFetcher._clean_title(raw_title)
                if not title or len(title) < 6:
                    continue
                seen.add(abs_url)
                item = MemTzggFetcher._build_item(self, title, abs_url, "应急管理部") \
                    if False else self._mk_item(title, abs_url)
                items.append(item)

        status = "ok" if items and not errors else ("partial" if items else "fail")
        return FetchResult(items=items, status=status,
                           message="; ".join(errors) or f"栏目: {[c[1] for c in columns[:3]]}")

    # ------------------------------------------------------------------
    def _discover_columns(self, html: str, base: str) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for href, text in _LINK_RE.findall(html):
            t = re.sub(r"\s+", "", text)
            if not t or not any(h in t for h in _COLUMN_HINTS):
                continue
            url = urljoin(base, href)
            if url in seen or url.rstrip("/") == base.rstrip("/"):
                continue
            if not url.startswith("http"):
                continue
            seen.add(url)
            out.append((url, t))
        return out

    @staticmethod
    def _mk_item(title: str, url: str) -> RawItem:
        pub = None
        m = re.search(r"t(\d{4})(\d{2})(\d{2})_", url)
        if m:
            pub = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        doc_type, status = MemTzggFetcher._infer_type(title)
        return RawItem(
            title=title, url=url, published_at=pub,
            doc_no=MemTzggFetcher._extract_doc_no(title),
            doc_type=doc_type, status=status,
            issuer="应急管理部", region="国家级",
            extra={"need_detail": True},
        )

    def fetch_detail(self, item: RawItem) -> None:
        # 复用通道1的详情解析逻辑（注意 _clean_title 是静态方法，需通过类调用）
        MemTzggFetcher.fetch_detail(self, item)
