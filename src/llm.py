"""LLM 工厂：统一走 OpenAI 兼容端点（DashScope / DeepSeek 都支持）。

Sql_generation 场景要 temperature=0，且不要让模型"思考"很久——
温度高会让它偶尔改写列名，生成看起来对但跑不通的 SQL。
"""
from __future__ import annotations

import os

import config


class MissingAPIKey(RuntimeError):
    pass


def require_api_key() -> str:
    key = os.getenv(config.LLM_API_KEY_ENV)
    if not key or key.startswith("sk-xxxx"):
        raise MissingAPIKey(
            f"未找到 {config.LLM_API_KEY_ENV}。\n"
            f"复制 .env.example 为 .env，填入你的密钥；或先跑不依赖大模型的冒烟测试：\n"
            f"    python scripts/smoke_test.py"
        )
    return key


def get_llm(temperature: float | None = None, model: str | None = None,
            base_url: str | None = None, api_key: str | None = None):
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=model or config.LLM_MODEL,
        base_url=base_url or config.LLM_BASE_URL,
        api_key=api_key or require_api_key(),
        temperature=config.LLM_TEMPERATURE if temperature is None else temperature,
        timeout=config.LLM_TIMEOUT,
        max_retries=config.LLM_MAX_RETRIES,
    )


def chat_text(llm, system: str, user: str) -> str:
    from langchain_core.messages import HumanMessage, SystemMessage

    resp = llm.invoke([SystemMessage(content=system), HumanMessage(content=user)])
    return (resp.content or "").strip()
