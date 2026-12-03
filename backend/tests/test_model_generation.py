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


def test_legacy_engine_moves_to_existing_models_without_seeding_new_models(admin_client):
    client = admin_client
    provider_config(client)
    with DB() as db:
        row = db.get(AppSetting, "runtime")
        legacy = {**row.value, "agent_engine": "native"}
        legacy["providers"] = [
            {key: value for key, value in provider.items() if key != "agent_engine"}
            for provider in row.value["providers"]
        ]
        row.value = legacy
        db.commit()

    cfg = client.get("/api/admin/settings").json()
    assert "agent_engine" not in cfg
    assert cfg["providers"][0]["agent_engine"] == "native"
    cfg["providers"].append({
        "id": "new-chat", "kind": "chat", "model": "untuned-model", "base_url": "http://model.internal/v1",
    })
    saved = client.put("/api/admin/settings", json=cfg)
    assert saved.status_code == 200
    assert [model["agent_engine"] for model in saved.json()["providers"]] == ["native", "custom"]
    assert all("generation" not in model for model in saved.json()["providers"])
    with DB() as db:
        assert "agent_engine" not in db.get(AppSetting, "runtime").value


def test_agent_mode_uses_the_selected_models_engine(admin_client, monkeypatch):
    client = admin_client
    cfg = provider_config(client)
    cfg["providers"].append({**cfg["providers"][0], "id": "qwen-chat", "model": "qwen", "agent_engine": "native"})
    assert client.put("/api/admin/settings", json=cfg).status_code == 200

    async def custom(db, user, cfg, provider, *args, **kwargs):
        assert provider["id"] == "plant-chat"
        yield "result", {"reply": "Custom reply", "sources": [], "scope": {}, "assets": [],
                         "limitations": [], "routing_mode": "disabled"}

    async def native(db, user, cfg, provider, *args, **kwargs):
        assert provider["id"] == "qwen-chat"
        yield "result", {"reply": "Native reply", "sources": [], "scope": {}, "assets": [],
                         "limitations": [], "routing_mode": "disabled"}

    monkeypatch.setattr("app.main.agent_research", custom)
    monkeypatch.setattr("app.main.native_agent_research", native)
    conversation = client.post("/api/conversations", json={}).json()["id"]
    for model, engine, reply in [("qwen-chat", "native", "Native reply"), ("plant-chat", "custom", "Custom reply")]:
        response = client.post(f"/api/conversations/{conversation}/messages", json={
            "mode": "agent", "knowledge": False, "message": "Question", "model_id": model,
        })
        assert "event: done" in response.text and reply in response.text
        answer = client.get(f"/api/conversations/{conversation}").json()["messages"][-1]
        assert answer["attributes"]["agent_engine"] == engine


@pytest.mark.parametrize("tuned", [False, True])
def test_custom_and_native_model_requests(monkeypatch, tuned):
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
