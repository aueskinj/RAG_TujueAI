import json
from types import SimpleNamespace

import huggingface_hub
import pytest

from src.tujue import config, extract, llm


@pytest.fixture(autouse=True)
def fresh_backend():
    llm.backend.cache_clear()
    yield
    llm.backend.cache_clear()


def test_local_model_wins(monkeypatch):
    monkeypatch.setattr(llm, "_has_local", lambda model: True)
    assert llm.backend() == ("ollama", config.load("pipeline")["models"]["llm"])


def test_falls_back_to_hugging_face(monkeypatch):
    sent = {}

    class Client:
        def __init__(self, **kwargs):
            sent.update(kwargs)

        def chat_completion(self, **kwargs):
            sent.update(kwargs)
            message = SimpleNamespace(content="hello")
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    monkeypatch.setattr(llm, "_has_local", lambda model: False)
    monkeypatch.setattr(config, "env", lambda name, default="": "token")
    monkeypatch.setattr(huggingface_hub, "InferenceClient", Client)

    assert llm.chat("hi", schema={"type": "object"}) == "hello"
    assert sent["api_key"] == "token"
    assert sent["model"] == config.load("pipeline")["models"]["hf_llm"]
    assert sent["response_format"]["type"] == "json_schema"


def test_no_model_and_no_token(monkeypatch):
    monkeypatch.setattr(llm, "_has_local", lambda model: False)
    monkeypatch.setattr(config, "env", lambda name, default="": "")
    with pytest.raises(SystemExit, match="HF_TOKEN"):
        llm.backend()


def test_cached_local_answer_needs_no_model(tmp_path, monkeypatch):
    paper = {"title": "T", "abstract": "A"}
    monkeypatch.setattr(config, "CACHE", tmp_path)
    prompt = extract.PROMPT.format(**paper)
    path = extract.cache_path("local", ["USES"], prompt)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps([{"name": "x"}]))
    monkeypatch.setattr(llm, "chat", None)      # any model call would fail
    monkeypatch.setattr(llm, "_has_local", None)
    assert extract.ask_model("local", paper, ["USES"]) == [{"name": "x"}]
