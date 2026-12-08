"""通道：全国人大网 · 法律公布 / 修改决定 / 草案征求意见。

覆盖效力层级最高的「法律」（全国人大及其常委会制定）：
  - 《安全生产法》《职业病防治法》等法律的修正决定
  - 新法公布（主席令）
  - 法律草案公开征求意见

入口策略（实测 2026-12）：
  - http://www.npc.gov.cn/c2/kgfb/          快稿发布（含法律草案征求意见公告，30+ 详情链接）
  - http://www.npc.gov.cn/npc/c2/c30834/    常委会公报/法律修改决定详情页所在栏目
  列表页混杂时政新闻，故用「法律关键词白名单 + 负面词」严格过滤，宁缺毋滥。
  详情页链接形如 ./202611/t20261106_458549.html，正文 <p> 提取效果良好。

相关法律法规修正频率低（一年数次），即使列表页翻动较快，每日抓取足以覆盖。
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from app.fetchers.base import BaseFetcher, FetchResult, RawItem
from app.fetchers.mem_tzgg import MemTzggFetcher

# 详情页链接：t20261106_458549.html / .shtml
_DETAIL_RE = re.compile(
    r"href=[\"']([^\"']*t\d{8}_\d+\.s?html?)[\"']\s*[^>]*>(.*?)</a>", re.S | re.I
)
_TAIL_DATE = re.compile(r"\s*\d{4}[-/]\d{1,2}[-/]\d{1,2}\s*$")

# 法律类强信号词（命中任一即认为是法律条目）
_LAW_POSITIVE = (
    "中华人民共和国", "主席令", "全国人民代表大会常务委员会", "全国人大常委会",
    "法律草案", "草案公开征求意见", "修改《", "修改《中华人民共和国",
    "关于修改", "立法法", "安全生产法", "职业病防治法", "突发事件应对法",
    "消防法", "特种设备安全法", "矿山安全法", "煤炭法", "道路交通安全法",
)
# 明确排除的时政噪音（即使含"全国人大常委会"等词也排除）
_LAW_NEGATIVE = (
    "习近平", "李强", "赵乐际", "王沪宁", "蔡奇", "丁薛祥", "李希",
    "中共中央政治局", "中全会", "代表会议", "会见", "出席", "茶叙", "复信",
    "《求是》", "《中国人大》", "记者会", "座谈会讲话",
    "访问", "出访", "率团", "执法检查", "检查组", "举行会议", "召开会议",
    "调研", "考察", "致辞", "贺信", "电贺", "当选", "辞去", "任免",
    "委员长会议", "专题询问", "专题调研", "座谈会", "研讨班",
)

# 法律条目的强特征：必须以法律动作/法律名为核心
# 标题须命中其中之一，避免把"全国人大常委会XX会议"之类误判为法律
_LAW_STRONG = (
    "主席令", "法律草案", "草案公开征求意见", "征求意见", "修改《", "关于修改",
    "法》", "保护法》", "条例》", "决定》",  # 书名号内的法律名
    "中华人民共和国",   # 新法公布通常以此开头
)


class NpcLawFetcher(BaseFetcher):
    key = "npc_law"
    channel = "npc_law"

    def _entry_urls(self) -> list[str]:
        """入口页列表：主 URL + extra_json 中可配置的额外入口。"""
        urls = [self.source["url"]]
        for extra in (self.cfg.get("extra_entries") or []):
            if extra and extra not in urls:
                urls.append(extra)
        return urls

    def fetch(self) -> FetchResult:
        items: list[RawItem] = []
        seen: set[str] = set()
        errors: list[str] = []
        issuer = self.cfg.get("issuer") or "全国人民代表大会常务委员会"

        for entry in self._entry_urls():
            try:
                html = self.get_html(entry)
            except Exception as e:
                errors.append(f"入口 {entry}: {e}")
                continue
            found = 0
            for href, raw_title in _DETAIL_RE.findall(html):
                abs_url = urljoin(entry, href)
                if abs_url in seen:
                    continue
                title = self._clean_title(raw_title)
                if not title or len(title) < 8:
                    continue
                if not self._is_law_related(title):
                    continue
                seen.add(abs_url)
                found += 1
                items.append(self._build_item(title, abs_url, issuer))

            # 入口自身是详情页（钉住的重要法律）：从 <title> 解析标题后入库
            if found == 0 and re.search(r"t\d{8}_\d+\.s?html?$", entry):
                m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
                title = self._clean_title(m.group(1)) if m else ""
                title = re.sub(r"[-_|]\s*中国人大网\s*$", "", title).strip()
                if title and self._is_law_related(title):
                    seen.add(entry)
                    items.append(self._build_item(title, entry, issuer))

        status = "ok" if items and not errors else ("partial" if items else "fail")
        msg = "; ".join(errors) if errors else f"命中法律条目 {len(items)} 条"
        return FetchResult(items=items, status=status, message=msg)

    @staticmethod
    def _is_law_related(title: str) -> bool:
        # 先排除明确的时政噪音
        if any(neg in title for neg in _LAW_NEGATIVE):
            return False
        # 必须命中强特征（法律名/法律动作），避免"常委会访问XX"误入
        if not any(pos in title for pos in _LAW_STRONG):
            return False
        # 再叠加正向信号
        return any(pos in title for pos in _LAW_POSITIVE)

    @staticmethod
    def _clean_title(raw: str) -> str:
        t = re.sub(r"<[^>]+>", "", raw or "")
        t = (t.replace("&nbsp;", " ").replace("&amp;", "&")
              .replace("&ldquo;", "“").replace("&rdquo;", "”")
              .replace("&quot;", '"'))
        t = re.sub(r"\s+", " ", t).strip()
        return _TAIL_DATE.sub("", t).strip()

    def _build_item(self, title: str, url: str, issuer: str) -> RawItem:
        pub = None
        m = re.search(r"t(\d{4})(\d{2})(\d{2})_", url)
        if m:
            pub = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"

        doc_type, status = self._infer_type(title)
        return RawItem(
            title=title, url=url, published_at=pub,
            doc_no=MemTzggFetcher._extract_doc_no(title),
            doc_type=doc_type, status=status, issuer=issuer, region="国家级",
            extra={"need_detail": True},
        )

    @staticmethod
    def _infer_type(title: str) -> tuple[str, str]:
        if "征求意见" in title or "草案" in title:
            return "draft", "征求意见"
        if "主席令" in title or "公布" in title:
            return "law", "现行"
        return "law", "现行"

    def fetch_detail(self, item: RawItem) -> None:
        """抓取详情页正文 —— 人大网正文在 .TRS_Editor / div.Zoom 内。"""
        html = self.get_html(item.url)
        item.raw_html = html

        # 人大网专用正文容器（按优先级）
        body = ""
        for pat in (
            r'<div[^>]*class=["\']?[^"\']*TRS_Editor[^"\']*["\']?[^>]*>(.*?)</div>\s*</div>',
            r'<div[^>]*class=["\']?Zoom["\']?[^>]*>(.*?)</div>',
            r'<div[^>]*class=["\']?[^"\']*pages_content[^"\']*["\']?[^>]*>(.*?)</div>',
        ):
            m = re.search(pat, html, re.S | re.I)
            if m:
                text = self._html_to_text(m.group(1))
                if len(text) > len(body):
                    body = text
        if not body:
            body = self.extract_article_text(html, doc_title=item.title)

        item.full_text = body
        item.raw_excerpt = body[:400]

        # 详情页标题更准确：去掉 "_中国人大网" 后缀
        m = re.search(r"<title>(.*?)</title>", html, re.S | re.I)
        if m:
            t = self._clean_title(m.group(1))
            t = re.sub(r"[-_|]\s*中国人大网\s*$", "", t).strip()
            if len(t) >= 8:
                item.title = t

        # 生效日期：自YYYY年M月D日起施行 / 公布之日起施行
        m = re.search(r"自\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日起(?:施行|实施)", body)
        if m:
            item.effect_date = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
        elif "公布之日起施行" in body and item.published_at:
            item.effect_date = item.published_at

        # 发布日期兜底：正文开头"YYYY年M月D日"
        if not item.published_at:
            m = re.search(r"（\s*(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日", body[:300])
            if m:
                item.published_at = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"

    @staticmethod
    def _html_to_text(fragment: str) -> str:
        """HTML 片段转纯文本（段落换行），去脚本/样式。"""
        import html as html_mod
        t = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", fragment, flags=re.S | re.I)
        t = re.sub(r"</(p|div|br|li|h\d)>", "\n", t, flags=re.I)
        t = re.sub(r"<br\s*/?>", "\n", t, flags=re.I)
        t = re.sub(r"<[^>]+>", "", t)
        t = html_mod.unescape(t)
        lines = [re.sub(r"[ \t\xa0]+", " ", ln).strip() for ln in t.split("\n")]
        return "\n".join(ln for ln in lines if ln)
