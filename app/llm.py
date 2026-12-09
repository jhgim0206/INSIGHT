"""LLM 호출 래퍼 (OpenAI GPT-5 mini 우선). 테스트에서는 가짜 클라이언트로 바꿔 끼운다."""
import json
from dataclasses import dataclass
from typing import Protocol

from . import config


class LLMError(Exception):
    pass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


class LLM(Protocol):
    model: str

    def complete_json(self, system: str, user: str) -> tuple[dict, Usage]: ...


class OpenAILLM:
    def __init__(self, client, model: str = config.OPENAI_MODEL):
        self.client = client
        self.model = model

    def complete_json(self, system: str, user: str) -> tuple[dict, Usage]:
        kwargs = dict(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_object"},
        )
        if self.model.startswith(("gpt-5", "o")) and config.OPENAI_REASONING_EFFORT:
            kwargs["reasoning_effort"] = config.OPENAI_REASONING_EFFORT
        try:
            res = self.client.chat.completions.create(**kwargs)
        except Exception as e:  # 네트워크, 인증, 한도 등
            raise LLMError(f"{type(e).__name__}: {e}") from e
        text = res.choices[0].message.content or ""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise LLMError("LLM 응답이 JSON 형식이 아닙니다") from e
        u = res.usage
        return data, Usage(getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0)


def make_openai_client():
    if not config.OPENAI_API_KEY:
        return None
    from openai import OpenAI
    return OpenAI(api_key=config.OPENAI_API_KEY, timeout=config.LLM_TIMEOUT_SEC, max_retries=1)


def cost_usd(usage: Usage, embed_tokens: int = 0) -> float:
    return (usage.input_tokens / 1e6 * config.PRICE_INPUT_PER_M
            + usage.output_tokens / 1e6 * config.PRICE_OUTPUT_PER_M
            + embed_tokens / 1e6 * config.PRICE_EMBED_PER_M)
