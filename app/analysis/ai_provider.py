"""AI 抽象层：未配置 Key 时无缝降级为本地规则引擎。

兼容 OpenAI /chat/completions 格式，可对接通义千问、文心一言、DeepSeek、
智谱 GLM 等提供 OpenAI 兼容网关的服务。
"""
from __future__ import annotations

import json
import re

import httpx

from app.config import settings


class AIProvider:
    name = "base"
    available = False

    def analyze(self, doc: dict, rule_result: dict) -> dict | None:
        return None

    def summarize_trend(self, trend: dict) -> str | None:
        return None


class NullProvider(AIProvider):
    """未配置时的空实现：返回 None，调用方自动使用规则结果。"""
    name = "null"
    available = False


SYSTEM_PROMPT = """你是企业安全生产合规领域的资深专家，服务于企业安全管理人员的日常合规台账工作。

你的任务：基于给定的法规/标准原文，输出结构化的合规解读。

铁律（必须遵守）：
1. 只能依据提供的原文内容作答，严禁编造原文不存在的信息
2. 原文未提及的内容，必须明确写"原文未提供"，不得推测填充
3. 解读要具体、可执行，避免"加强管理""提高认识"这类空话
4. 必须严格输出 JSON，不要输出任何其他文字

输出 JSON 结构：
{
  "summary": "一句话摘要（60字内）",
  "reason": "出台动因解读，须引用原文依据，150-300字",
  "key_points": ["条文要点，每条一句话"],
  "impact_industries": ["受影响行业"],
  "impact_roles": ["受影响岗位"],
  "actions": ["企业需落实的具体动作，可执行、可检查"],
  "risk_level": "高|中|低",
  "risk_basis": "风险等级判定依据"
}"""


class OpenAICompatProvider(AIProvider):
    name = "openai_compat"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: int = 60):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.available = bool(base_url and api_key and model)
        self._client = httpx.Client(timeout=httpx.Timeout(float(timeout), connect=15.0))

    def _chat(self, system: str, user: str, json_mode: bool = True) -> str | None:
        url = f"{self.base_url}/chat/completions"
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.2,
            "max_tokens": 1600,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        resp = self._client.post(url, json=payload, headers=headers)
        if resp.status_code != 200:
            raise RuntimeError(f"AI 接口返回 {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    @staticmethod
    def _parse_json(text: str | None) -> dict | None:
        if not text:
            return None
        t = text.strip()
        # 剥离 markdown 代码围栏
        t = re.sub(r"^```(?:json)?\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
        try:
            return json.loads(t)
        except Exception:
            m = re.search(r"\{.*\}", t, re.S)
            if m:
                try:
                    return json.loads(m.group(0))
                except Exception:
                    return None
        return None

    def analyze(self, doc: dict, rule_result: dict) -> dict | None:
        text = (doc.get("full_text") or doc.get("raw_excerpt") or "")[:6000]
        user = f"""请分析以下安全生产相关文件，输出规定格式的 JSON。

【文件标题】{doc.get('title')}
【文号/标准号】{doc.get('doc_no') or '无'}
【发布机关】{doc.get('issuer') or '未标注'}
【文档类型】{doc.get('doc_type')}
【状态】{doc.get('status')}
【发布日期】{doc.get('pub_date') or '未标注'}
【实施日期】{doc.get('effect_date') or '未标注'}

【原文内容】
{text or '（未获取到正文，仅有标题信息，请仅基于标题谨慎判断，并在 reason 中说明信息有限）'}

注意：原文中若无背景描述，reason 字段请明确写"原文未提供明确背景描述"。"""
        raw = self._chat(SYSTEM_PROMPT, user, json_mode=True)
        return self._parse_json(raw)

    def summarize_trend(self, trend: dict) -> str | None:
        themes = trend.get("themes") or []
        lines = [f"- {t['theme']}：{t['doc_count']}条（环比 {t.get('delta_pct', 0):+.0f}%）"
                 for t in themes[:8]]
        titles = trend.get("sample_titles") or []
        user = f"""以下是安全生产领域法规标准的更新统计：

时间范围：{trend.get('period_key')}
主题分布：
{chr(10).join(lines) if lines else '无数据'}

代表性文件：
{chr(10).join('- ' + t for t in titles[:10]) if titles else '无'}

请用 150 字以内总结这一周期的更新趋势与背后可能的监管信号，语言精炼、具体，不要空话。直接输出总结文字，不要 JSON。"""
        try:
            raw = self._chat("你是安全生产合规领域的资深分析师，分析精炼、具体、不空话。",
                             user, json_mode=False)
            return (raw or "").strip()[:600] or None
        except Exception:
            return None


def get_provider() -> AIProvider:
    """根据配置返回可用的 Provider，未配置则返回 NullProvider。"""
    if not settings.ai_configured:
        return NullProvider()
    try:
        return OpenAICompatProvider(
            base_url=settings.get("ai.base_url", ""),
            api_key=settings.get("ai.api_key", ""),
            model=settings.get("ai.model", ""),
            timeout=int(settings.get("ai.timeout", 60)),
        )
    except Exception:
        return NullProvider()
