"""通道1：应急管理部 · 通知公告列表 + 详情正文。

实测：https://www.mem.gov.cn/gk/tzgg/ 列表可抓，链接形如
  ../zfxxgkpt/fdzdgknr/202609/t20260921_717182.shtml
详情页 <p> 段落提取效果良好（完整条文）。
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit, urlunsplit

from app.fetchers.base import BaseFetcher, FetchResult, RawItem, parse_date

# 详情页链接特征：t20260921_717182.shtml
_DETAIL_RE = re.compile(r"href=[\"']([^\"']*t\d{8}_\d+\.shtml)[\"']\s*[^>]*>(.*?)</a>", re.S | re.I)
_TAIL_DATE = re.compile(r"\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}\s*$")


class MemTzggFetcher(BaseFetcher):
    key = "mem_tzgg"
    channel = "mem_list"

    def _page_url(self, page: int) -> str:
        base = self.source["url"].rstrip("/") + "/"
        return base if page == 0 else urljoin(base, f"index_{page}.shtml")

    def fetch(self) -> FetchResult:
        items: list[RawItem] = []
        seen: set[str] = set()
        errors: list[str] = []
        issuer = self.cfg.get("issuer") or "应急管理部"
        max_pages = self.max_pages

        for page in range(max_pages):
            url = self._page_url(page)
            try:
                html = self.get_html(url)
            except Exception as e:
                errors.append(f"p{page}: {e}")
                if page == 0:
                    return FetchResult(status="fail", message="; ".join(errors))
                break

            found = 0
            for href, raw_title in _DETAIL_RE.findall(html):
                abs_url = urljoin(url, href)
                if abs_url in seen:
                    continue
                title = self._clean_title(raw_title)
                if not title or len(title) < 6:
                    continue
                seen.add(abs_url)
                found += 1
                items.append(self._build_item(title, abs_url, issuer))
            if found == 0:
                break

        status = "ok" if not errors else "partial"
        return FetchResult(items=items, status=status, message="; ".join(errors))

    # ------------------------------------------------------------------
    @staticmethod
    def _clean_title(raw: str) -> str:
        t = re.sub(r"<[^>]+>", "", raw or "")
        t = (t.replace("&nbsp;", " ").replace("&amp;", "&")
              .replace("&ldquo;", "“").replace("&rdquo;", "”")
              .replace("&quot;", '"'))
        t = re.sub(r"\s+", " ", t).strip()
        return _TAIL_DATE.sub("", t).strip()

    def _build_item(self, title: str, url: str, issuer: str) -> RawItem:
        # 从 URL 提取发布日期：t20260921_
        pub = None
        m = re.search(r"t(\d{4})(\d{2})(\d{2})_", url)
        if m:
            pub = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"

        doc_type, status = self._infer_type(title)
        doc_no = self._extract_doc_no(title)

        return RawItem(
            title=title,
            url=url,
            published_at=pub,
            doc_no=doc_no,
            doc_type=doc_type,
            status=status,
            issuer=issuer,
            region="国家级",
            extra={"need_detail": True},
        )

    @staticmethod
    def _infer_type(title: str) -> tuple[str, str]:
        """推断文档类型与状态。"""
        if "征求意见" in title or "征求意见稿" in title:
            return "draft", "征求意见"
        if "部令" in title or "令（第" in title or re.search(r"第\d+号.*令", title):
            return "rule", "现行"
        if "法" in title and "办法" not in title:
            return "law", "现行"
        if any(k in title for k in ("条例", "规定", "办法", "细则")):
            return "rule", "现行"
        if re.search(r"(GB|AQ|HG|JG|KA|MT|SH|YJ)\s*/?\s*T?\s*\d{3,}", title):
            return "hb", "现行"
        return "notice", "现行"

    @staticmethod
    def _extract_doc_no(title: str) -> str | None:
        # 应急管理部令（第23号） / 应急管理部令第23号
        m = re.search(r"([\u4e00-\u9fa5]{2,12}(?:部|局|委|院|会)?令)\s*[（(]?\s*第\s*(\d+)\s*号\s*[)）]?", title)
        if m:
            return f"{m.group(1)}第{m.group(2)}号"
        # 标准号 GB/T 12345-2026 / AQ 1234-2026
        m = re.search(r"((?:GB|GBZ|AQ|HG|JG|KA|MT|SH|SY|YJ|XF|DL|NB|TSG)(?:\s*/\s*T)?\s*\d{3,5}(?:\.\d+)?\s*[-—]\s*\d{4})", title, re.I)
        if m:
            return re.sub(r"\s+", " ", m.group(1)).strip()
        # 国发〔2026〕12号 类文号
        m = re.search(r"([\u4e00-\u9fa5]{2,10}[〔\[]\d{4}[〕\]]\s*\d+\s*号)", title)
        if m:
            return m.group(1)
        return None

    # ------------------------------------------------------------------
    def fetch_detail(self, item: RawItem) -> None:
        """抓取详情页，填充 full_text / raw_html / 生效日期。"""
        html = self.get_html(item.url)
        item.raw_html = html
        text = self.extract_article_text(html, doc_title=item.title)
        item.full_text = text
        item.raw_excerpt = text[:400]

        # 标题以详情页为准（列表页可能截断）
        m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        if m:
            t = MemTzggFetcher._clean_title(m.group(1))
            t = re.sub(r"[-_|]\s*(应急管理部|中华人民共和国应急管理部)\s*$", "", t).strip()
            if len(t) >= 8 and len(t) > len(item.title) - 4:
                item.title = t

        # 生效日期：自YYYY年M月D日起施行
        m = re.search(r"自\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日起(?:施行|实施)", text)
        if m:
            item.effect_date = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        else:
            m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日起(?:施行|实施)", text)
            if m:
                item.effect_date = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"

        # 发布日期：正文中"现予公布"附近的日期
        if not item.published_at:
            m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", text[:500])
            if m:
                item.published_at = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"

        # 被修订/代替信息
        m = re.search(r"(\d{4}年\d{1,2}月\d{1,2}日\s*[^\s]{0,20}令第\s*\d+\s*号\s*(?:公布|修订))", text[:800])
        if m:
            item.extra["revision_note"] = m.group(1)
