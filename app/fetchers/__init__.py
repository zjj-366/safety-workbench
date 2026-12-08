"""抓取器注册表：按 channel 分发。新增同类源只需在 sources 表插一条记录。"""
from __future__ import annotations

from app.fetchers.base import BaseFetcher, FetchResult, RawItem
from app.fetchers.hbba_std import HbbaStdFetcher
from app.fetchers.mem_tzgg import MemTzggFetcher
from app.fetchers.mem_zcfg import MemZcfgFetcher
from app.fetchers.npc_law import NpcLawFetcher
from app.fetchers.openstd_gb import OpenstdGbFetcher

REGISTRY: dict[str, type[BaseFetcher]] = {
    "mem_list": MemTzggFetcher,
    "mem_tzgg": MemTzggFetcher,
    "mem_zcfg": MemZcfgFetcher,
    "npc_law": NpcLawFetcher,
    "openstd_gb": OpenstdGbFetcher,
    "hbba_json": HbbaStdFetcher,
    "hbba_std": HbbaStdFetcher,
}


def build_fetcher(source_row: dict) -> BaseFetcher:
    channel = (source_row.get("channel") or "").strip()
    cls = REGISTRY.get(channel)
    if cls is None:
        raise ValueError(f"未知的抓取通道: {channel}（可用: {', '.join(sorted(REGISTRY))}）")
    return cls(source_row)


__all__ = [
    "REGISTRY", "build_fetcher", "BaseFetcher", "FetchResult", "RawItem",
    "MemTzggFetcher", "MemZcfgFetcher", "NpcLawFetcher", "OpenstdGbFetcher", "HbbaStdFetcher",
]
