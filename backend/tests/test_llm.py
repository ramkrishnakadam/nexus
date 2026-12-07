import json

import httpx
import pytest

from nexus.llm.anthropic import AnthropicClient, to_wire_messages
from nexus.llm.base import ProviderError, ToolDef
from nexus.llm.openai_compat import OpenAICompatClient, to_wire_messages as oa_wire

TOOLS = [ToolDef("get_x", "gets x", {"type": "object", "properties": {"a": {"type": "string"}}})]
HISTORY = [
    {"role": "user", "content": "hi"},
    {"role": "assistant", "content": "calling", "tool_calls": [{"id": "t1", "name": "get_x", "args": {"a": "1"}},
                                                               {"id": "t2", "name": "get_x", "args": {"a": "2"}}]},
    {"role": "tool", "tool_call_id": "t1", "name": "get_x", "content": "r1"},
    {"role": "tool", "tool_call_id": "t2", "name": "get_x", "content": "r2"},
]


def sse(*events: dict, done=False) -> bytes:
    out = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return (out + ("data: [DONE]\n\n" if done else "")).encode()


async def collect(client, **kw):
    return [e async for e in client.stream("m", "sys", kw.get("messages", HISTORY[:1]), kw.get("tools", TOOLS))]


async def test_openai_stream_text_and_tool_calls():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, content=sse(
            {"choices": [{"delta": {"content": "Hel"}}]},
            {"choices": [{"delta": {"content": "lo"}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "get_x", "arguments": '{"a"'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ': "1"}'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 1, "id": "c2", "function": {"name": "get_x", "arguments": "{}"}}]}}]},
            done=True), headers={"content-type": "text/event-stream"})

    c = OpenAICompatClient("https://api.x.ai/v1", "KEY", "xai")
    c.transport = httpx.MockTransport(handler)
    evs = await collect(c)
    assert "".join(e.text for e in evs if e.kind == "text") == "Hello"
    calls = [e.call for e in evs if e.kind == "tool_call"]
    assert calls == [{"id": "c1", "name": "get_x", "args": {"a": "1"}}, {"id": "c2", "name": "get_x", "args": {}}]
    assert seen["url"] == "https://api.x.ai/v1/chat/completions" and seen["auth"] == "Bearer KEY"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert seen["body"]["tools"][0]["function"]["name"] == "get_x"


def test_openai_wire_history():
    w = oa_wire("s", HISTORY)
    assert w[2]["tool_calls"][0]["function"]["arguments"] == '{"a": "1"}'
    assert [m["role"] for m in w] == ["system", "user", "assistant", "tool", "tool"]


async def test_openai_error_is_friendly():
    c = OpenAICompatClient("https://api.openai.com/v1", "bad", "openai")
    c.transport = httpx.MockTransport(lambda r: httpx.Response(401, json={"error": "nope"}))
    with pytest.raises(ProviderError, match="invalid or missing API key"):
        await collect(c)


async def test_openai_model_filtering_and_gemini_prefix():
    body = {"data": [{"id": "gpt-4.1"}, {"id": "text-embedding-3"}, {"id": "whisper-1"}, {"id": "o3"}, {"id": "dall-e-3"}]}
    c = OpenAICompatClient("https://api.openai.com/v1", "k", "openai")
    c.transport = httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    assert await c.list_models() == ["gpt-4.1", "o3"]
    g = OpenAICompatClient("https://g/v1beta/openai", "k", "gemini")
    g.transport = httpx.MockTransport(lambda r: httpx.Response(200, json={"data": [{"id": "models/gemini-2.5-pro"}, {"id": "models/text-embedding-004"}]}))
    assert await g.list_models() == ["gemini-2.5-pro"]


def test_anthropic_wire_merges_tool_results_into_one_user_turn():
    w = to_wire_messages(HISTORY)
    assert [m["role"] for m in w] == ["user", "assistant", "user"]
    assert [b["type"] for b in w[1]["content"]] == ["text", "tool_use", "tool_use"]
    assert [b["tool_use_id"] for b in w[2]["content"]] == ["t1", "t2"]


async def test_anthropic_stream():
    seen = {}

    def handler(req: httpx.Request):
        seen["h"], seen["body"] = dict(req.headers), json.loads(req.content)
        return httpx.Response(200, content=sse(
            {"type": "message_start", "message": {"usage": {"input_tokens": 12}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hi "}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "there"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu1", "name": "get_x", "input": {}}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"a":'}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '"z"}'}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "usage": {"output_tokens": 7}}))

    c = AnthropicClient("", "sk-ant-x")
    c.transport = httpx.MockTransport(handler)
    evs = await collect(c)
    assert "".join(e.text for e in evs if e.kind == "text") == "Hi there"
    assert [e.call for e in evs if e.kind == "tool_call"] == [{"id": "tu1", "name": "get_x", "args": {"a": "z"}}]
    assert [e.usage for e in evs if e.kind == "usage"] == [{"input": 12, "output": 7}]
    assert seen["h"]["x-api-key"] == "sk-ant-x" and "anthropic-version" in seen["h"]
    assert seen["body"]["system"] == "sys" and seen["body"]["tools"][0]["input_schema"]["type"] == "object"


async def test_anthropic_error():
    c = AnthropicClient("", "k")
    c.transport = httpx.MockTransport(lambda r: httpx.Response(429, json={"error": "slow down"}))
    with pytest.raises(ProviderError, match="rate limited"):
        await collect(c)
