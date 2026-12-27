import json
import os
import urllib.error
import urllib.request
from abc import ABC, abstractmethod


class LLMProvider(ABC):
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
    def __init__(
        self,
        model: str = "qwen2.5-coder:1.5b",
        base_url: str = "http://localhost:11434",
    ) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")

    def generate(self, prompt: str) -> str:
        payload = json.dumps(
            {"model": self.model, "prompt": prompt, "stream": False}
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                result = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(
                "Cannot connect to Ollama. Start Ollama and install "
                "qwen2.5-coder:1.5b."
            ) from exc

        return result.get("response", "")

    def generate_stream(self, prompt: str):
        payload = json.dumps(
            {"model": self.model, "prompt": prompt, "stream": True}
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                for raw_line in response:
                    if not raw_line.strip():
                        continue
                    result = json.loads(raw_line.decode("utf-8"))
                    chunk = result.get("response")
                    if chunk:
                        yield chunk
                    if result.get("done"):
                        break
        except urllib.error.URLError as exc:
            raise RuntimeError(
                "Cannot connect to Ollama. Start Ollama and install "
                "qwen2.5-coder:1.5b."
            ) from exc

    def generate_chat_stream(self, messages: list[dict[str, str]]):
        payload = json.dumps(
            {
                "model": self.model,
                "messages": messages,
                "stream": True,
                "options": {"num_ctx": 32768},
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                for raw_line in response:
                    if not raw_line.strip():
                        continue
                    result = json.loads(raw_line.decode("utf-8"))
                    message = result.get("message", {})
                    chunk = message.get("content")
                    if chunk:
                        yield chunk
                    if result.get("done"):
                        break
        except urllib.error.URLError as exc:
            raise RuntimeError(
                "Cannot connect to Ollama. Start Ollama and install "
                "qwen2.5-coder:1.5b."
            ) from exc


ALLOWED_MODELS = {"qwen2.5-coder:1.5b", "qwen2.5-coder:7b"}


def get_provider(model: str | None = None) -> LLMProvider:
    provider_name = os.getenv("LLM_PROVIDER", "mock").lower()
    if provider_name == "ollama":
        model = model if model in ALLOWED_MODELS else os.getenv("OLLAMA_MODEL", "qwen2.5-coder:1.5b")
        base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
        return OllamaProvider(model=model, base_url=base_url)
    return MockLLMProvider()
