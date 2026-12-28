import hashlib
import json
import os
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from collections import OrderedDict

FAST_MODEL = "qwen2.5-coder:1.5b"
SMART_MODEL = "qwen2.5-coder:7b"
ALLOWED_MODELS = {FAST_MODEL, SMART_MODEL}
# Keep the model loaded in RAM between requests so the next answer does not
# pay the model-load time again. Override with OLLAMA_KEEP_ALIVE (e.g. "5m").
KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")


def pick_num_ctx(text_chars: int) -> int:
    """Smallest context window that fits the prompt plus room to answer.

    A fixed 32768 window makes Ollama reserve a huge KV cache and slows
    every request on a laptop. Most prompts fit in 2048-4096.
    """
    override = os.getenv("OLLAMA_NUM_CTX", "").strip()
    if override.isdigit() and int(override) > 0:
        return int(override)
    estimated_tokens = text_chars // 3 + 1024  # prompt + answer room
    for size in (2048, 4096, 8192, 16384):
        if estimated_tokens <= size:
            return size
    return 16384


def speed_options(text_chars: int, num_predict: int = 1536) -> dict:
    return {
        "num_ctx": pick_num_ctx(text_chars),
        "num_predict": num_predict,
        "temperature": 0.2,
    }


def tokens_per_second(result: dict) -> float | None:
    count = result.get("eval_count")
    duration_ns = result.get("eval_duration")
    if count and duration_ns:
        return round(count / (duration_ns / 1e9), 1)
    return None


class LLMProvider(ABC):
    last_tokens_per_second: float | None = None

    @abstractmethod
    def generate(self, prompt: str) -> str:
        raise NotImplementedError

    def generate_stream(self, prompt: str):
        yield self.generate(prompt)

    def generate_chat_stream(self, messages: list[dict[str, str]]):
        prompt = "\n".join(
            f"{message['role']}: {message['content']}"
            for message in messages
        )
        yield from self.generate_stream(prompt)


class MockLLMProvider(LLMProvider):
    def generate(self, prompt: str) -> str:
        if prompt.startswith("PPT_OUTLINE_JSON"):
            # Deterministic offline outline so tests / no-Ollama use still work.
            import re

            topic_match = re.search(r"^Topic:\s*(.+)$", prompt, re.MULTILINE)
            count_match = re.search(r"^Slides:\s*(\d+)$", prompt, re.MULTILINE)
            topic = topic_match.group(1).strip() if topic_match else "My Topic"
            count = int(count_match.group(1)) if count_match else 5
            headings = [
                "Introduction", "Problem", "Solution", "Features", "How It Works",
                "Benefits", "Example", "Advantages", "Challenges", "Future Scope",
                "Summary", "Conclusion", "Questions", "References", "Thank You",
            ]
            slides = [
                {
                    "title": heading,
                    "points": [
                        f"{heading} of {topic}",
                        "Simple point to explain",
                        "Example for the audience",
                    ],
                }
                for heading in headings[:count]
            ]
            return json.dumps(slides)
        return f"Mock response: {prompt}"

    def generate_stream(self, prompt: str):
        response = self.generate(prompt)
        words = response.split(" ")
        for index, word in enumerate(words):
            yield word if index == len(words) - 1 else word + " "

    def generate_chat_stream(self, messages: list[dict[str, str]]):
        current_message = messages[-1]["content"] if messages else ""
        yield from self.generate_stream(current_message)


class OllamaProvider(LLMProvider):
    # Same prompt + model asked again (PPT outline, resume summary, explain
    # error retries) returns instantly instead of regenerating.
    _cache: OrderedDict[str, str] = OrderedDict()
    _CACHE_MAX = 32

    def __init__(
        self,
        model: str = FAST_MODEL,
        base_url: str = "http://localhost:11434",
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.last_tokens_per_second = None

    def _post(self, path: str, payload: dict):
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            return urllib.request.urlopen(request, timeout=300)
        except urllib.error.URLError as exc:
            raise RuntimeError(
                "Cannot connect to Ollama. Start Ollama and install "
                "qwen2.5-coder:1.5b."
            ) from exc

    def generate(self, prompt: str) -> str:
        cache_key = hashlib.sha256(
            f"{self.model}\n{prompt}".encode("utf-8")
        ).hexdigest()
        cached = self._cache.get(cache_key)
        if cached is not None:
            self._cache.move_to_end(cache_key)
            return cached
        with self._post("/api/generate", {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": KEEP_ALIVE,
            "options": speed_options(len(prompt), num_predict=1024),
        }) as response:
            result = json.loads(response.read().decode("utf-8"))
        self.last_tokens_per_second = tokens_per_second(result)
        answer = result.get("response", "")
        if answer:
            self._cache[cache_key] = answer
            while len(self._cache) > self._CACHE_MAX:
                self._cache.popitem(last=False)
        return answer

    def generate_stream(self, prompt: str):
        with self._post("/api/generate", {
            "model": self.model,
            "prompt": prompt,
            "stream": True,
            "keep_alive": KEEP_ALIVE,
            "options": speed_options(len(prompt)),
        }) as response:
            for raw_line in response:
                if not raw_line.strip():
                    continue
                result = json.loads(raw_line.decode("utf-8"))
                chunk = result.get("response")
                if chunk:
                    yield chunk
                if result.get("done"):
                    self.last_tokens_per_second = tokens_per_second(result)
                    break

    def generate_chat_stream(self, messages: list[dict[str, str]]):
        total_chars = sum(len(m.get("content", "")) for m in messages)
        with self._post("/api/chat", {
            "model": self.model,
            "messages": messages,
            "stream": True,
            "keep_alive": KEEP_ALIVE,
            "options": speed_options(total_chars),
        }) as response:
            for raw_line in response:
                if not raw_line.strip():
                    continue
                result = json.loads(raw_line.decode("utf-8"))
                message = result.get("message", {})
                chunk = message.get("content")
                if chunk:
                    yield chunk
                if result.get("done"):
                    self.last_tokens_per_second = tokens_per_second(result)
                    break

    def warm_up(self) -> None:
        """Load the model into RAM now so the first real answer is fast."""
        try:
            with self._post("/api/generate", {
                "model": self.model,
                "prompt": "hi",
                "stream": False,
                "keep_alive": KEEP_ALIVE,
                "options": {"num_predict": 1, "num_ctx": 2048},
            }) as response:
                response.read()
        except Exception:
            pass  # Warm-up is best-effort; real requests report errors.


def get_provider(model: str | None = None) -> LLMProvider:
    provider_name = os.getenv("LLM_PROVIDER", "mock").lower()
    if provider_name == "ollama":
        model = model if model in ALLOWED_MODELS else os.getenv("OLLAMA_MODEL", FAST_MODEL)
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        return OllamaProvider(model=model, base_url=base_url)
    return MockLLMProvider()
