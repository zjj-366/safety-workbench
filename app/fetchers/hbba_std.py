"""通道3：全国标准信息公共服务平台 · 行业标准（JSON 接口）★最高价值

实测：
  POST https://hbba.sacinfo.org.cn/stdQueryList
  data: limit / offset / sort / order / search
  头: Referer https://hbba.sacinfo.org.cn/stdList, X-Requested-With XMLHttpRequest
  返回: {"current":1,"pages":11907,"records":[{code,chName,industry,chargeDept,
        issueDate(ms),actDate(ms),status,reviseStdCodes,...}]}

注意：
- 服务端 industry / code 过滤无效 → 客户端按标准号前缀 + 关键词过滤
- offset 语义经实测为"第几页"（limit=20&offset=1 返回 current=1）
"""
from __future__ import annotations

from app.fetchers.base import BaseFetcher, FetchResult, RawItem, ts_to_date

# ============ 强白名单（行业标准平台的准入依据）============
# 平台单次返回量有限且多为无关行业（有色/稀土/食品等），必须用标准号前缀严格准入。

# 安全专有前缀：直接准入
SAFETY_PREFIXES: tuple[str, ...] = (
    "AQ",     # 安全生产行业标准（应急管理部）
    "AQ/T",
    "KA",     # 矿山安全
    "YJ",     # 减灾救灾与综合性应急管理
    "XF",     # 消防救援
    "TSG",    # 特种设备安全技术规范
)

# 高危行业标准前缀：需叠加安全关键词才准入
HIGH_RISK_PREFIXES: tuple[str, ...] = (
    "HG", "SH", "SY", "MT", "JG", "JGJ", "CJJ",
    "DL", "NB", "GA", "DB",
)

# 归口部委强白名单：仅应急管理部系统
STRICT_ISSUERS: tuple[str, ...] = (
    "应急管理部",
    "国家矿山安全监察局",
    "国家矿山安全监察",
    "国家消防救援局",
    "消防救援局",
    "国家安全生产",
)

# 行业字段强白名单
STRICT_INDUSTRIES: tuple[str, ...] = (
    "安全生产", "矿山安全", "消防救援", "减灾救灾",
    "应急管理", "职业安全",
)

# 前缀 → 行业标签（用于分类展示）
STD_PREFIXES: dict[str, str] = {
    "AQ": "安全生产", "KA": "矿山安全", "MT": "煤炭", "HG": "化工",
    "SH": "石油化工", "SY": "石油天然气", "JG": "建筑工程", "JGJ": "建筑工程",
    "CJJ": "城镇建设", "GB": "国家标准", "GBZ": "职业卫生",
    "YJ": "应急管理", "XF": "消防救援", "DL": "电力", "NB": "能源",
    "TSG": "特种设备", "GA": "公共安全", "DB": "地方标准",
    "JTS": "水运工程",
}

_STRONG_SAFETY = (
    "安全", "危险", "事故", "应急", "消防", "防护", "防爆", "爆炸",
    "职业健康", "职业病", "有害", "毒", "风险", "隐患",
)


def _prefix_of(code: str) -> str:
    c = (code or "").upper().replace(" ", "")
    for p in sorted(set(SAFETY_PREFIXES + HIGH_RISK_PREFIXES), key=len, reverse=True):
        if c.startswith(p):
            return p
    return ""


def passes_whitelist(item: RawItem) -> bool:
    """行业标准准入判定（严格）。

    准入路径：
      A. 标准号前缀属安全专有（AQ/KA/YJ/XF/TSG 等）→ 直接准入
      B. 归口部委属应急管理部系统          → 直接准入
      C. 行业字段属安全应急类              → 直接准入
      D. 高危行业前缀 + 标题含强安全关键词 → 准入
      E. 其他                              → 拒绝
    """
    code = item.doc_no or ""
    prefix = _prefix_of(code)
    title = item.title or ""
    issuer = item.issuer or ""
    industry = str(item.extra.get("industry") or "")

    # A
    if prefix in SAFETY_PREFIXES:
        return True
    # B
    if any(w in issuer for w in STRICT_ISSUERS):
        return True
    # C
    if any(w in industry for w in STRICT_INDUSTRIES):
        return True
    # D：高危行业前缀需叠加强安全关键词
    if prefix in HIGH_RISK_PREFIXES:
        if any(w in title for w in _STRONG_SAFETY):
            return True
    return False


class HbbaStdFetcher(BaseFetcher):
    key = "hbba_std"
    channel = "hbba_json"

    def fetch(self) -> FetchResult:
        items: list[RawItem] = []
        seen: set[str] = set()
        errors: list[str] = []
        referer = self.cfg.get("referer", "https://hbba.sacinfo.org.cn/stdList")
        headers = {
            "Referer": referer,
            "X-Requested-With": "XMLHttpRequest",
            "Content-Type": "application/x-www-form-urlencoded",
            "Origin": "https://hbba.sacinfo.org.cn",
        }
        page_size = int(self.cfg.get("page_size") or 200)
        # 平台单页上限约 200；行业标准前 N 条多为有色/稀土等无关行业，
        # 靠客户端白名单过滤，因此适当多翻几页（内部上限不受源配置限制）
        max_pages = max(self.max_pages, 5)

        for page in range(1, max_pages + 1):
            payload = {"limit": page_size, "offset": page, "sort": "", "order": "", "search": ""}
            try:
                resp = self._request("POST", self.source["url"], data=payload, headers=headers)
                data = resp.json()
            except Exception as e:
                errors.append(f"p{page}: {e}")
                if page == 1:
                    return FetchResult(status="fail", message="; ".join(errors))
                break

            records = (data or {}).get("records") or []
            if not records:
                break
            for rec in records:
                code = (rec.get("code") or "").strip()
                if not code or code in seen:
                    continue
                name = (rec.get("chName") or "").strip()
                if not name:
                    continue
                seen.add(code)
                items.append(self._build_item(rec, code, name))

        status = "ok" if not errors else "partial"
        return FetchResult(items=items, status=status, message="; ".join(errors))

    def _build_item(self, rec: dict, code: str, name: str) -> RawItem:
        industry = (rec.get("industry") or "").strip()
        charge = (rec.get("chargeDept") or "").strip()
        is_recommended = "/T" in code.upper().replace(" ", "")
        detail_base = self.cfg.get("detail_base", "https://hbba.sacinfo.org.cn/stdDetail/")
        pk = rec.get("pk") or ""

        # 细化到前缀（如 AQ/T）以便行业归类
        code_u = code.upper().replace(" ", "")
        std_kind = "推荐性" if is_recommended else "强制性"

        return RawItem(
            title=f"{code} {name}",
            url=f"{detail_base}{pk}" if pk else "",
            published_at=ts_to_date(rec.get("issueDate")),
            effect_date=ts_to_date(rec.get("actDate")),
            doc_no=code,
            doc_type="hb",
            status=self._norm_status(rec.get("status")),
            issuer=charge,
            region="行业级",
            standard_kind=std_kind,
            supersedes=(rec.get("reviseStdCodes") or "").strip() or None,
            extra={
                "industry": industry,
                "prefix": _prefix_of(code_u),
                "charge_dept": charge,
                "record_no": rec.get("recordNo"),
                "need_detail": False,
            },
        )

    @staticmethod
    def _norm_status(raw) -> str:
        s = str(raw or "").strip()
        if not s:
            return "现行"
        if "废止" in s:
            return "废止"
        if "即将" in s or "未实施" in s:
            return "即将实施"
        if "现行" in s or "有效" in s:
            return "现行"
        return s
