import asyncio
import json

import httpx
import pytest

from app.db import AppSetting, DB
from app.providers import OutputLengthLimit, complete, complete_with_tools, stream
from tests.test_application import provider_config
from tests.test_native_agent import completion, mock_provider


def test_length_terminated_tool_calls_are_never_dispatched(monkeypatch):
    mock_provider(monkeypatch, lambda request: httpx.Response(200, json={"choices": [{
        "message": {"tool_calls": [{"type": "function", "id": "a", "function": {"name": "lookup", "arguments": "{"}}]},
        "finish_reason": "length",
    }]}))
    with pytest.raises(OutputLengthLimit):
        asyncio.run(complete_with_tools({"model": "m", "base_url": "http://model.test/v1"}, [], []))


def test_model_generation_settings_round_trip(admin_client):
    cfg = provider_config(admin_client)
    chat = next(provider for provider in cfg["providers"] if provider["kind"] == "chat")
    cfg["providers"].append({**chat, "id": "images", "api_key": ""})
    chat["generation"] = {
        "temperature": 0,
        "top_p": 0.9,
        "max_output_tokens": 2048,
        "enable_thinking": False,
        "vision_provider_id": "images",
        "answer_instructions": "املا را بازبینی کن.",
    }
    response = admin_client.put("/api/admin/settings", json=cfg)
    assert response.status_code == 200
    saved = admin_client.get("/api/admin/settings").json()
    assert saved["providers"][0]["generation"] == chat["generation"]
    assert "generation" not in saved["providers"][-1]
    assert "private-fixture-key" not in response.text

    for key, invalid in [("top_p", 0), ("max_output_tokens", 3.5), ("vision_provider_id", chat["id"])]:
        broken = {**chat, "generation": {**chat["generation"], key: invalid}}
        response = admin_client.put("/api/admin/settings", json={
            **cfg, "providers": [broken, *cfg["providers"][1:]],
        })
        assert response.status_code == 422
    assert admin_client.get("/api/admin/settings").json()["providers"][0]["generation"] == chat["generation"]
    cleared = {**chat, "generation": {"temperature": None, "top_p": None, "max_output_tokens": None}}
    response = admin_client.put("/api/admin/settings", json={**cfg, "providers": [cleared, cfg["providers"][1]]})
    assert response.status_code == 200
    assert "generation" not in response.json()["providers"][0]



def test_obsolete_engine_settings_are_removed_on_read_and_save(admin_client):
    cfg = provider_config(admin_client)
    with DB() as db:
        row = db.get(AppSetting, "runtime")
        row.value = {**row.value, "agent_engine": "custom", "providers": [
            {**profile, "agent_engine": "custom"} for profile in row.value["providers"]
        ]}
        db.commit()

    latest = admin_client.get("/api/admin/settings").json()
    assert "agent_engine" not in latest and "agent_engine" not in latest["providers"][0]
    cfg["providers"][0]["agent_engine"] = "custom"
    saved = admin_client.put("/api/admin/settings", json=cfg)
    assert saved.status_code == 200 and "agent_engine" not in saved.json()["providers"][0]
    with DB() as db:
        stored = db.get(AppSetting, "runtime").value
        assert "agent_engine" not in stored and "agent_engine" not in stored["providers"][0]



def test_all_models_use_native_research_and_ignore_obsolete_chat_switches(admin_client, monkeypatch):
    cfg = provider_config(admin_client)
    cfg["providers"].append({**cfg["providers"][0], "id": "second", "model": "second-model"})
    assert admin_client.put("/api/admin/settings", json=cfg).status_code == 200
    seen = []

    async def research(db, user, cfg, provider, *args, **kwargs):
        seen.append((provider["id"], kwargs["knowledge"]))
        yield "result", {"reply": "Native reply", "sources": [], "scope": {}, "assets": [],
                         "limitations": [], "routing_mode": "disabled"}

    monkeypatch.setattr("app.main.native_agent_research", research)
    conversation = admin_client.post("/api/conversations", json={}).json()["id"]
    for model in ["second", "plant-chat"]:
        response = admin_client.post(f"/api/conversations/{conversation}/messages", json={
            "mode": "legacy", "knowledge": False, "message": "Question", "model_id": model,
        })
        assert "event: done" in response.text and "Native reply" in response.text
    assert seen == [("second", True), ("plant-chat", True)]


@pytest.mark.parametrize("tuned", [False, True])
def test_structured_native_and_streaming_model_requests(monkeypatch, tuned):
    requests = []

    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        if body["stream"]:
            return httpx.Response(200, text='data: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: [DONE]\n')
        return completion('{"ok":true}')

    mock_provider(monkeypatch, respond)
    provider = {"model": "model", "base_url": "http://model.test/v1"}
    if tuned:
        provider["generation"] = {
            "temperature": 0.3, "top_p": 0.85, "max_output_tokens": 6000,
            "enable_thinking": False, "answer_instructions": "املا را بازبینی کن.",
        }
    messages = [{"role": "system", "content": "Evidence rules."}, {"role": "user", "content": "Question."}]
    tools = [{"type": "function", "function": {"name": "lookup"}}]

    async def run():
        await complete(provider, messages, json_mode=True, max_tokens=80)
        await complete_with_tools(provider, messages, tools)
        assert [token async for token in stream(provider, messages)] == ["OK"]

    asyncio.run(run())
    structured, native, answer = requests
    assert structured["messages"] == native["messages"] == messages
    assert structured["temperature"] == 0 and structured["max_tokens"] == 80
    assert structured["response_format"] == {"type": "json_object"}
    assert native["tools"] == tools and native["tool_choice"] == "auto"
    assert messages[0]["content"] == "Evidence rules."
    if tuned:
        assert all(body["chat_template_kwargs"] == {"enable_thinking": False} for body in requests)
        assert native["temperature"] == answer["temperature"] == 0.3
        assert native["top_p"] == answer["top_p"] == 0.85
        assert native["max_tokens"] == answer["max_tokens"] == 6000
        assert "املا را بازبینی کن." in answer["messages"][0]["content"]
    else:
        assert all("chat_template_kwargs" not in body and "top_p" not in body for body in requests)
        assert all("temperature" not in body and "max_tokens" not in body for body in (native, answer))
        assert answer["messages"] == messages
