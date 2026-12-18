"""Provider 测试：mock 决策、llm 响应解析（不联网）、工具清单。"""

import json

import pytest

from app.agent.provider import (
    TOOL_SCHEMAS,
    LLMProvider,
    MockProvider,
    ModelReply,
    ProviderError,
    get_provider,
)
from app.reliability.executor import TOOL_REGISTRY


def test_mock_provider_emits_tool_call():
    reply = MockProvider().decide(
        [{"role": "user", "content": "create_refund order-001 500 rf-1"}],
        TOOL_SCHEMAS,
    )
    assert reply.content == ""
    assert len(reply.tool_calls) == 1
    call = reply.tool_calls[0]
    assert call.tool_name == "create_refund"
    assert call.tool_args == {
        "order_no": "order-001",
        "amount_cents": 500,
        "idempotency_key": "rf-1",
    }
    assert call.id == "mock-call-1"


def test_mock_provider_answers_after_tool_result():
    messages = [
        {"role": "user", "content": "get_order order-001"},
        {
            "role": "tool",
            "content": json.dumps({"order_no": "order-001", "status": "paid", "total_cents": 4990}),
        },
    ]
    reply = MockProvider().decide(messages, TOOL_SCHEMAS)
    assert reply.tool_calls == []
    assert "order-001" in reply.content


def test_mock_provider_rejects_unknown_request():
    with pytest.raises(ValueError):
        MockProvider().decide([{"role": "user", "content": "hello"}], TOOL_SCHEMAS)


def test_tool_schemas_match_registry():
    names = {schema["function"]["name"] for schema in TOOL_SCHEMAS}
    assert names == set(TOOL_REGISTRY)
    assert "save_memory" not in names


def test_llm_parse_reply_with_tool_call():
    data = {
        "choices": [
            {
                "message": {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_abc",
                            "function": {
                                "name": "get_order",
                                "arguments": json.dumps({"order_no": "order-001"}),
                            },
                        }
                    ],
                }
            }
        ]
    }
    reply = LLMProvider._parse_reply(data)
    assert reply.content == ""
    assert len(reply.tool_calls) == 1
    assert reply.tool_calls[0].id == "call_abc"
    assert reply.tool_calls[0].tool_name == "get_order"
    assert reply.tool_calls[0].tool_args == {"order_no": "order-001"}


def test_llm_parse_reply_final_answer():
    data = {"choices": [{"message": {"content": "订单 order-001 已查到"}}]}
    reply = LLMProvider._parse_reply(data)
    assert reply == ModelReply(content="订单 order-001 已查到")


def test_llm_parse_reply_empty_raises():
    data = {"choices": [{"message": {"content": ""}}]}
    with pytest.raises(ProviderError):
        LLMProvider._parse_reply(data)


def test_llm_parse_reply_invalid_json_raises():
    data = {
        "choices": [
            {"message": {"tool_calls": [{"function": {"name": "get_order", "arguments": "{oops"}}]}}
        ]
    }
    with pytest.raises(ProviderError):
        LLMProvider._parse_reply(data)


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


def test_mock_provider_extracts_preference():
    facts = MockProvider().extract_memories(
        [{"role": "user", "content": "我喜欢用中文回答。顺便查一下订单 order-001。"}]
    )
    assert facts == [{"kind": "preference", "content": "我喜欢用中文回答"}]


def test_mock_provider_summarize():
    text = MockProvider().summarize([{"role": "user", "content": "查订单 order-001"}])
    assert "查订单 order-001" in text


def test_llm_parse_memory_list():
    text = (
        '```json\n[{"kind": "preference", "content": "用户喜欢中文回答"}, '
        '{"kind": "profile", "content": "用户在上海工作"}, '
        '{"kind": "preference", "content": "用户喜欢中文回答"}]\n```'
    )
    assert LLMProvider._parse_memory_list(text) == [
        {"kind": "preference", "content": "用户喜欢中文回答"},
        {"kind": "profile", "content": "用户在上海工作"},
    ]


def test_llm_parse_memory_list_accepts_strings():
    assert LLMProvider._parse_memory_list('["用户喜欢中文"]') == [
        {"kind": "fact", "content": "用户喜欢中文"}
    ]


def test_llm_parse_memory_list_invalid_raises():
    with pytest.raises(ProviderError):
        LLMProvider._parse_memory_list("没有数组")
