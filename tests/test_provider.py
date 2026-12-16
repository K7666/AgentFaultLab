"""Provider 测试：mock 解析、llm 响应解析（不联网）、工具清单。"""

import json

import pytest

from app.agent.provider import (
    TOOL_SCHEMAS,
    LLMProvider,
    MockProvider,
    ProviderError,
    get_provider,
)
from app.reliability.executor import TOOL_REGISTRY


def test_mock_provider_parses_refund():
    call = MockProvider().plan("create_refund order-001 500 rf-1")
    assert call.tool_name == "create_refund"
    assert call.tool_args == {
        "order_no": "order-001",
        "amount_cents": 500,
        "idempotency_key": "rf-1",
    }


def test_mock_provider_rejects_unknown_request():
    with pytest.raises(ValueError):
        MockProvider().plan("hello")


def test_tool_schemas_match_registry():
    names = {schema["function"]["name"] for schema in TOOL_SCHEMAS}
    assert names == set(TOOL_REGISTRY)


def test_llm_parse_tool_call():
    data = {
        "choices": [
            {
                "message": {
                    "tool_calls": [
                        {
                            "function": {
                                "name": "get_order",
                                "arguments": json.dumps({"order_no": "order-001"}),
                            }
                        }
                    ]
                }
            }
        ]
    }
    call = LLMProvider._parse(data)
    assert call.tool_name == "get_order"
    assert call.tool_args == {"order_no": "order-001"}


def test_llm_parse_without_tool_call_raises():
    data = {"choices": [{"message": {"content": "我不太明白"}}]}
    with pytest.raises(ProviderError):
        LLMProvider._parse(data)


def test_llm_parse_invalid_json_raises():
    data = {
        "choices": [
            {"message": {"tool_calls": [{"function": {"name": "get_order", "arguments": "{oops"}}]}}
        ]
    }
    with pytest.raises(ProviderError):
        LLMProvider._parse(data)


def test_llm_provider_requires_api_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(ProviderError):
        LLMProvider()


def test_get_provider_modes(monkeypatch):
    monkeypatch.setenv("AGENT_MODEL_MODE", "mock")
    assert isinstance(get_provider(), MockProvider)
    monkeypatch.setenv("AGENT_MODEL_MODE", "llm")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    assert isinstance(get_provider(), LLMProvider)
    monkeypatch.setenv("AGENT_MODEL_MODE", "bogus")
    with pytest.raises(ProviderError):
        get_provider()
