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
    assert body["options"]["num_ctx"] == 2048  # small prompt, small window = fast
    assert body["keep_alive"] == "30m"
    assert request.full_url == "http://localhost:11434/api/chat"


def test_provider_model_choice_is_allowlisted(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    assert get_provider("qwen2.5-coder:7b").model == "qwen2.5-coder:7b"
    assert get_provider("bad-model").model == "qwen2.5-coder:1.5b"


def test_pick_num_ctx_grows_only_when_needed():
    from app.providers import pick_num_ctx
    assert pick_num_ctx(100) == 2048
    assert pick_num_ctx(6000) == 4096
    assert pick_num_ctx(20000) == 8192
    assert pick_num_ctx(200000) == 16384


def test_ollama_generate_caches_repeat_prompt():
    OllamaProvider._cache.clear()
    response_data = json.dumps(
        {"response": "cached answer", "eval_count": 50,
         "eval_duration": 1_000_000_000}).encode("utf-8")
    calls = []

    def fake_urlopen(request, timeout=300):
        calls.append(request)
        return io.BytesIO(response_data)

    provider = OllamaProvider()
    with patch("urllib.request.urlopen", side_effect=fake_urlopen):
        assert provider.generate("same prompt v17") == "cached answer"
        assert provider.generate("same prompt v17") == "cached answer"
    assert len(calls) == 1  # second answer came from cache, no regeneration
    assert provider.last_tokens_per_second == 50.0
    body = json.loads(calls[0].data.decode("utf-8"))
    assert body["keep_alive"] == "30m"
    assert body["options"]["num_ctx"] == 2048
