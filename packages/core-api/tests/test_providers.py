import io
import json
from unittest.mock import patch

from app.providers import get_provider, MockLLMProvider, OllamaProvider


def test_mock_provider():
    assert MockLLMProvider().generate("Hello") == "Mock response: Hello"


def test_ollama_provider_uses_qwen_model():
    response_data = json.dumps({"response": "Ollama answer"}).encode("utf-8")
    response = io.BytesIO(response_data)

    with patch("urllib.request.urlopen", return_value=response) as urlopen:
        result = OllamaProvider().generate("Fix this code")

    assert result == "Ollama answer"
    request = urlopen.call_args.args[0]
    body = json.loads(request.data.decode("utf-8"))
    assert body["model"] == "qwen2.5-coder:1.5b"
    assert body["prompt"] == "Fix this code"
    assert body["stream"] is False


def test_ollama_stream_uses_qwen_model_and_yields_chunks():
    stream = io.BytesIO(
        b'{"message":{"role":"assistant","content":"First "},"done":false}\n'
        b'{"message":{"role":"assistant","content":"second"},"done":false}\n'
        b'{"response":"","done":true}\n'
    )

    with patch("urllib.request.urlopen", return_value=stream) as urlopen:
        result = list(OllamaProvider().generate_chat_stream([
            {"role": "user", "content": "Stream this"},
        ]))

    assert result == ["First ", "second"]
    request = urlopen.call_args.args[0]
    body = json.loads(request.data.decode("utf-8"))
    assert body["model"] == "qwen2.5-coder:1.5b"
    assert body["messages"] == [{"role": "user", "content": "Stream this"}]
    assert body["stream"] is True
    assert body["options"]["num_ctx"] == 32768
    assert request.full_url == "http://localhost:11434/api/chat"


def test_provider_model_choice_is_allowlisted(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    assert get_provider("qwen2.5-coder:7b").model == "qwen2.5-coder:7b"
    assert get_provider("bad-model").model == "qwen2.5-coder:1.5b"
