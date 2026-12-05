"""抓取器基类：HTTP 会话、重试退避、正文提取、快照留存。"""
from __future__ import annotations

import hashlib
import json
import random
import re
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.config import settings

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


@dataclass
class RawItem:
    """抓取器产出的原始条目（未归一、未分析）。"""
    title: str
    url: str = ""
    published_at: str | None = None
    doc_no: str | None = None
    doc_type: str | None = None
    status: str | None = None
    issuer: str | None = None
    region: str | None = None
    effect_date: str | None = None
    standard_kind: str | None = None
    ics: str | None = None
    supersedes: str | None = None
    raw_excerpt: str | None = None
    full_text: str | None = None
    raw_html: str | None = None
    extra: dict = field(default_factory=dict)


@dataclass
class FetchResult:
    items: list[RawItem] = field(default_factory=list)
    status: str = "ok"
    message: str = ""


# 公文抬头特征词（用于过滤发文对象列举段，避免污染正文与引用）
_HEADER_HINTS = ("各省、自治区、直辖市", "新疆生产建设兵团", "现将有关事项通知如下",
                 "现通知如下", "请认真贯彻执行", "各有关单位", "各省级")


def _strip_leading_title_block(paras: list[str], doc_title: str, max_join: int = 6) -> list[str]:
    """剥离被拆散在连续多个段落里的标题块。

    公文页面常把标题逐行拆成多个 <p>（如标题分 3~4 行渲染），
    单段剥离无法识别，需要先拼接前几段再判断。
    取"最长可匹配前缀"对应的段数，确保整块标题都被移除。
    """
    if not paras or not doc_title:
        return paras
    tk = re.sub(r"\s+", "", doc_title)
    if len(tk) < 12:
        return paras

    best_n = 0
    joined = ""
    for n in range(1, min(max_join, len(paras)) + 1):
        joined = re.sub(r"\s+", "", "".join(paras[:n]))
        if len(joined) < 12 or joined[:12] != tk[:12]:
            break
        if _char_overlap_ratio(joined, tk) < 0.9:
            break
        if len(joined) <= len(tk) * 1.02:
            best_n = n          # 完全覆盖在标题范围内，记下最长匹配
        else:
            break               # 已超出标题长度，末段混入正文，停止

    if best_n == 0:
        return paras
    # 若末段超出标题长度，交给 _strip_embedded_title 逐段处理
    return paras[best_n:]


def _char_overlap_ratio(a: str, b: str) -> float:
    """字符集重合度：a 中有多少比例的字符出现在 b 中。"""
    if not a or not b:
        return 0.0
    sa, sb = set(a), set(b)
    return len(sa & sb) / len(sa)


def _strip_embedded_title(t: str, doc_title: str) -> str:
    """剥离段首的标题重复块。

    公文页面常把标题与正文挤在同一段落（标题还可能被换行拆散），
    因此采用"最长前缀匹配"：从最长候选开始尝试，命中即剥离。
    """
    if not t or not doc_title:
        return t
    tk = re.sub(r"\s+", "", doc_title)
    tc = re.sub(r"\s+", "", t)
    if not tk or not tc:
        return t

    # 从长到短尝试：正文中重复出现的标题前缀
    hi = min(len(tc) - 1, len(tk))
    for L in range(hi, 11, -1):
        cand = tc[:L]
        # 候选须与标题开头高度一致（前 12 字相同即认为同源）
        if cand[:12] != tk[:12]:
            continue
        ratio = _char_overlap_ratio(cand, tk)
        if ratio < 0.9:
            continue
        # 在原文中定位该前缀的字符结束位置，保留其后内容
        count = 0
        for idx, ch in enumerate(t):
            if not ch.isspace():
                count += 1
                if count == L:
                    return t[idx + 1:]
        return ""
    return t


def _looks_like_header(t: str, title_key: str) -> bool:
    """识别公文抬头（发文对象列表）与标题残块。"""
    compact = re.sub(r"\s+", "", t)
    if len(compact) < 12:
        return False
    # 标题残块：与标题高度重合且长度接近
    if title_key and _char_overlap_ratio(compact, title_key) >= 0.9 \
            and len(compact) <= max(len(title_key) * 1.8, 60):
        return True
    if len(compact) <= 120 and any(h in compact for h in _HEADER_HINTS):
        if compact.endswith("：") and len(compact) < 200:
            return True
    # 纯发文对象列举（短、以"："结尾、含多个"各"）
    if len(compact) < 150 and compact.endswith("：") and compact.count("各") >= 2:
        return True
    return False


class BaseFetcher(ABC):
    key: str = ""
    channel: str = ""

    def __init__(self, source_row: dict):
        self.source = dict(source_row)
        cfg = self.source.get("extra_json") or "{}"
        if isinstance(cfg, str):
            try:
                cfg = json.loads(cfg)
            except Exception:
                cfg = {}
        self.cfg: dict = cfg or {}
        headers = {
            "User-Agent": DEFAULT_UA,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            **self.cfg.get("headers", {}),
        }
        self.client = httpx.Client(
            headers=headers,
            timeout=httpx.Timeout(float(settings.get("fetch.timeout", 30)), connect=15.0),
            follow_redirects=True,
            http2=False,
        )
        self.retries = int(settings.get("fetch.retries", 3))
        self.max_pages = int(self.source.get("max_pages") or settings.get("fetch.max_pages", 3))

    # ------------------------------------------------------------------
    def _request(self, method: str, url: str, *, retries: int | None = None, **kw) -> httpx.Response:
        """带指数退避重试的请求。"""
        n = retries if retries is not None else self.retries
        last_err = ""
        for attempt in range(n):
            try:
                resp = self.client.request(method, url, **kw)
                if resp.status_code == 200:
                    return resp
                last_err = f"HTTP {resp.status_code}"
                if resp.status_code in (403, 404, 410):
                    break  # 不可恢复，快速失败
            except Exception as e:  # 网络类异常
                last_err = f"{type(e).__name__}: {e}"
            if attempt < n - 1:
                time.sleep((2 ** attempt) + random.random())
        raise RuntimeError(f"请求失败({n}次): {last_err} :: {url}")

    def get_html(self, url: str, **kw) -> str:
        resp = self._request("GET", url, **kw)
        return self.decode(resp)

    @staticmethod
    def decode(resp: httpx.Response) -> str:
        """稳健解码：优先响应头声明，回退 utf-8/gbk。"""
        raw = resp.content
        enc = (resp.encoding or "").lower()
        for cand in (enc, "utf-8", "gb18030", "gbk"):
            if not cand:
                continue
            try:
                return raw.decode(cand)
            except (UnicodeDecodeError, LookupError):
                continue
        return raw.decode("utf-8", "ignore")

    # ------------------------------------------------------------------
    def save_snapshot(self, content: str, suffix: str = "html") -> tuple[str, str]:
        """保存原文快照，返回 (相对路径, sha256)。用于证据留存。"""
        digest = hashlib.sha256(content.encode("utf-8", "ignore")).hexdigest()
        if not settings.get("fetch.save_snapshot", True):
            return "", digest
        sub = datetime.now(timezone.utc).strftime("%Y%m")
        d: Path = settings.snapshot_dir / sub
        d.mkdir(parents=True, exist_ok=True)
        fname = f"{digest[:20]}.{suffix}"
        target = d / fname
        if not target.exists():
            target.write_text(content, encoding="utf-8")
        return str(Path(sub) / fname), digest

    # ------------------------------------------------------------------
    # 正文提取

    @staticmethod
    def extract_article_text(html: str, min_len: int = 15, max_len: int = 1200,
                             doc_title: str = "") -> str:
        """从详情页 HTML 提取正文段落。已对 mem.gov.cn 实测有效。

        - 过滤导航/脚本/样式噪声
        - 去重（页面常把标题重复输出多次）
        - 过滤公文抬头段落
        - 超长段落按句号切分，保证单段可读、可引用
        """
        if not html:
            return ""
        # 网页 <title> 常被站点嵌入正文容器，先整体剔除
        body = re.sub(r"<title[^>]*>.*?</title>", " ", html, flags=re.S | re.I)
        body = re.sub(r"<script.*?</script>", " ", body, flags=re.S | re.I)
        body = re.sub(r"<style.*?</style>", " ", body, flags=re.S | re.I)
        body = re.sub(r"<!--.*?-->", " ", body, flags=re.S)
        paras = re.findall(r"<p[^>]*>(.*?)</p>", body, re.S | re.I)
        if not paras:
            paras = re.findall(r"<div[^>]*>(.*?)</div>", body, re.S | re.I)

        title_key = re.sub(r"\s+", "", doc_title or "")[:20]
        out: list[str] = []
        seen: set[str] = set()

        # 预处理：收集清洗后的段落（丢弃空段，避免打断标题块识别）
        cleaned: list[str] = []
        for p in paras:
            t = re.sub(r"<[^>]+>", "", p)
            for a, b in (("&nbsp;", " "), ("&#160;", " "), ("&ldquo;", "“"),
                         ("&rdquo;", "”"), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">")):
                t = t.replace(a, b)
            t = re.sub(r"[\r\n]+", " ", t)
            t = re.sub(r"[ \t\u3000]+", " ", t).strip()
            if t:
                cleaned.append(t)

        # 剥离被拆散成多段的标题块，并跳过紧随其后的文号段
        cleaned = _strip_leading_title_block(cleaned, doc_title)
        doc_no_re = re.compile(r"^[\u4e00-\u9fa5]{2,12}[〔\[]\d{4}[〕\]]\s*\d+\s*号$")
        if cleaned and doc_no_re.match(re.sub(r"\s+", "", cleaned[0])):
            cleaned = cleaned[1:]

        for t in cleaned:
            t = _strip_embedded_title(t, doc_title).strip()
            if len(t) < min_len or not re.search(r"[\u4e00-\u9fa5]", t):
                continue

            compact = re.sub(r"\s+", "", t)
            if compact in seen or _looks_like_header(t, title_key):
                continue
            seen.add(compact)

            # 超长段落按句切分
            if len(t) > max_len:
                for piece in re.split(r"(?<=[。；])", t):
                    piece = piece.strip()
                    if len(piece) >= min_len and not _looks_like_header(piece, title_key):
                        key = re.sub(r"\s+", "", piece)
                        if key not in seen:
                            seen.add(key)
                            out.append(piece)
            else:
                out.append(t)

        return "\n".join(out)

    # ------------------------------------------------------------------
    @abstractmethod
    def fetch(self) -> FetchResult:
        """产出原始条目。"""
        raise NotImplementedError

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ----------------------------------------------------------------------
# 日期工具
# ----------------------------------------------------------------------
_DATE_PATTERNS = [
    (re.compile(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})"), "{0}-{1:02d}-{2:02d}"),
]


def parse_date(text: str | None) -> str | None:
    """从任意文本中抽取并规范化日期为 YYYY-MM-DD。"""
    if not text:
        return None
    for pat, _ in _DATE_PATTERNS:
        m = pat.search(str(text))
        if m:
            y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
            if 1900 <= int(y) <= 2200 and 1 <= mo <= 12 and 1 <= d <= 31:
                return f"{int(y):04d}-{mo:02d}-{d:02d}"
    return None


def ts_to_date(ms: int | str | None) -> str | None:
    """毫秒时间戳 → YYYY-MM-DD。"""
    if ms in (None, "", 0):
        return None
    try:
        v = int(ms)
        if v > 10_000_000_000:  # 毫秒
            v = v / 1000
        return datetime.fromtimestamp(v, tz=timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return None
