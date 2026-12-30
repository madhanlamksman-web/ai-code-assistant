"""v18 Any Code: refusal detection + automatic retry tests (mocked model)."""
import json

from fastapi.testclient import TestClient

from app import main as main_module
from app.main import (
    AGENT_STYLE,
    ANSWER_STYLE,
    CODE_RETRY_STYLE,
    answer_with_code_retry,
    app,
    is_code_request,
    looks_like_refusal,
    needs_code_retry,
)

client = TestClient(app)

CODE_ANSWER = (
    "Here is the code:\n```java\npublic class Add {\n"
    "    public static void main(String[] args) {\n"
    "        System.out.println(2 + 3);\n    }\n}\n```\n"
    "Run: javac Add.java && java Add"
)


class FakeProvider:
    """Returns queued answers, one per call; records the messages seen."""

    last_tokens_per_second = None

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def generate_chat_stream(self, messages):
        self.calls.append(messages)
        yield self.answers.pop(0)


def test_system_prompts_say_always_give_code_never_sorry():
    for prompt in (ANSWER_STYLE, CODE_RETRY_STYLE, AGENT_STYLE):
        lowered = prompt.lower()
        assert "never" in lowered and "sorry" in lowered
        assert "any" in lowered
    assert "java" in ANSWER_STYLE.lower()
    assert "python" in ANSWER_STYLE.lower()
    assert "sql" in ANSWER_STYLE.lower()
    assert "complete" in ANSWER_STYLE.lower()


def test_is_code_request_detects_plain_and_tanglish_asks():
    assert is_code_request("I want code for adding two numbers")
    assert is_code_request("Write a Java program for fibonacci")
    assert is_code_request("calculator code venum")
    assert is_code_request("create a login page in html")
    assert not is_code_request("What is Java?")
    assert not is_code_request("Explain recursion simply")


def test_refusal_detection():
    assert looks_like_refusal("Sorry, I cannot help with that.")
    assert looks_like_refusal("I am unable to write that code.")
    assert looks_like_refusal("As an AI, I can't do this.")
    assert not looks_like_refusal(CODE_ANSWER)


def test_needs_retry_only_for_code_requests_without_code():
    ask = "I want code for adding two numbers"
    assert needs_code_retry(ask, "Sorry, I cannot help.")
    assert needs_code_retry(ask, "You can use a loop for this.")  # no code
    assert not needs_code_retry(ask, CODE_ANSWER)
    # Non-code question: a short plain answer is fine, no retry.
    assert not needs_code_retry("What is Java?", "Java is a language.")


def test_retry_replaces_sorry_with_code():
    provider = FakeProvider(["Sorry, I cannot write that.", CODE_ANSWER])
    messages = [
        {"role": "system", "content": ANSWER_STYLE},
        {"role": "user", "content": "I want code for adding two numbers"},
    ]
    answer = answer_with_code_retry(
        provider, messages, "I want code for adding two numbers")
    assert answer == CODE_ANSWER
    assert len(provider.calls) == 2
    # Retry uses the stronger code-only system prompt.
    assert provider.calls[1][0]["content"] == CODE_RETRY_STYLE


def test_no_retry_when_first_answer_has_code():
    provider = FakeProvider([CODE_ANSWER])
    answer = answer_with_code_retry(
        provider, [{"role": "user", "content": "java code"}],
        "Write Java code to add numbers")
    assert answer == CODE_ANSWER
    assert len(provider.calls) == 1


def test_chat_endpoint_retries_refusal(monkeypatch):
    provider = FakeProvider(["Sorry, I can't.", CODE_ANSWER])
    monkeypatch.setattr(main_module, "get_provider", lambda model=None: provider)
    response = client.post(
        "/chat", json={"message": "I want code for adding two numbers"})
    assert response.status_code == 200
    assert response.json()["response"] == CODE_ANSWER
    assert len(provider.calls) == 2


def test_chat_stream_never_shows_sorry_for_code_request(monkeypatch):
    provider = FakeProvider(["Sorry, I cannot help with that.", CODE_ANSWER])
    monkeypatch.setattr(main_module, "get_provider", lambda model=None: provider)
    response = client.post(
        "/chat/stream",
        json={"message": "Write Python code for a calculator"})
    assert response.status_code == 200
    texts = [
        json.loads(line[6:])["text"]
        for line in response.text.splitlines()
        if line.startswith("data: ") and '"text"' in line
    ]
    assert "".join(texts) == CODE_ANSWER
    assert "Sorry" not in response.text
