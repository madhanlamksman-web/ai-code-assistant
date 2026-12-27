import io
import json

from fastapi.testclient import TestClient
from app import main as main_module

from app.main import app

client = TestClient(app)


def test_chat_page():
    response = client.get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert 'id="chat-form"' in response.text
    assert 'id="agent-form"' in response.text
    assert 'id="agent-stop"' in response.text
    assert 'id="agent-steps"' in response.text
    assert 'id="message"' in response.text
    assert 'id="send"' in response.text
    assert 'id="chat-log"' in response.text
    assert 'id="new-chat"' in response.text
    assert "copy-button" in response.text
    assert "Copy" in response.text
    assert "conversation.slice(-5)" in response.text
    assert "chatLog.replaceChildren()" in response.text
    assert 'addMessage("assistant", "Thinking...", false)' in response.text
    assert "code.textContent" in response.text
    assert "Sorry, I could not get an answer." in response.text
    assert 'fetch("/chat/stream"' in response.text
    assert "streamText += data.text" in response.text
    assert "white-space: pre-wrap" in response.text
    assert "replace(/^\\r?\\n/" in response.text
    assert 'id="ask-about-code"' in response.text
    assert 'id="code-file"' in response.text
    assert 'autoOption.textContent = "Auto"' in response.text
    assert "Suggest a change" in response.text
    assert 'id="approve-change"' in response.text
    assert 'id="reject-change"' in response.text
    assert 'id="undo-change"' in response.text
    assert 'fetch("/project-files")' in response.text
    assert "data.notice" in response.text


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_chat_uses_mock_by_default(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    response = client.post("/chat", json={"message": "Write a Python function"})

    assert response.status_code == 200
    assert response.json() == {
        "response": "Mock response: Write a Python function",
        "provider": "MockLLMProvider",
    }


def test_chat_stream_uses_mock(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    response = client.post(
        "/chat/stream",
        json={"message": "Write a Python function"},
    )

    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    assert '"text":' in response.text
    assert '"text": "Mock "' in response.text
    assert '"text": "function"' in response.text
    assert '"done": true' in response.text


def test_chat_stream_sends_last_six_messages(monkeypatch):
    captured = {}

    class RecordingProvider:
        def generate_chat_stream(self, messages):
            captured["messages"] = messages
            yield "Remembered"

    monkeypatch.setattr(main_module, "get_provider", lambda model=None: RecordingProvider())
    history = []
    for index in range(8):
        role = "assistant" if index % 2 else "user"
        history.append({"role": role, "content": f"old-{index}"})

    response = client.post(
        "/chat/stream",
        json={"message": "current", "history": history},
    )

    assert response.status_code == 200
    messages = captured["messages"]
    assert len(messages) == 7
    assert messages[0]["role"] == "system"
    assert "Short plan" in messages[0]["content"]
    assert "Full code" in messages[0]["content"]
    assert "How to run" in messages[0]["content"]
    assert "Two useful suggestions" in messages[0]["content"]
    assert messages[1] == {"role": "assistant", "content": "old-3"}
    assert messages[-2] == {"role": "assistant", "content": "old-7"}
    assert messages[-1] == {"role": "user", "content": "current"}
    assert all("user:" not in message["content"] for message in messages)


def test_agent_creates_files_only_in_new_workspace(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    calls = []

    def fake_agent(prompt):
        calls.append(prompt)
        return (
            '{"files":[{"path":"src/hello.py","content":"def hello():\\n'
            '    return \\"hello\\"\\n"}],"plan":"Create hello"}'
        )

    monkeypatch.setattr(main_module, "call_agent_ollama", fake_agent)
    response = client.post(
        "/agent/run",
        json={"task": "Create a hello function"},
    )
    assert response.status_code == 200
    events = [
        json.loads(line.removeprefix("data: "))
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]
    steps = [event["step"] for event in events if "step" in event]
    assert "Planning the task" in steps
    assert "Finished" in steps

    workspace_dir = tmp_path / "workspace"
    created = list(workspace_dir.rglob("*.py"))
    assert len(created) == 1
    assert created[0].read_text() == 'def hello():\n    return "hello"\n'
    assert created[0].is_relative_to(workspace_dir)
    assert tmp_path.joinpath("src").exists() is False


def test_agent_retries_invalid_plan_three_times(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    answers = iter([
        "not json",
        '{"files":[{"path":"../escape.py","content":"bad"}]}',
        '{"files":[{"path":".env","content":"bad"}]}',
    ])
    monkeypatch.setattr(
        main_module,
        "call_agent_ollama",
        lambda prompt: next(answers),
    )

    response = client.post(
        "/agent/run",
        json={"task": "Try invalid files"},
    )
    assert response.status_code == 200
    assert response.text.count('"Generation check') == 3
    assert "after 3 tries" in response.text
    assert not (tmp_path / "escape.py").exists()
    assert not (tmp_path / ".env").exists()


def test_agent_uses_qwen_7b_only(monkeypatch):
    captured = {}
    response_data = json.dumps({
        "message": {"role": "assistant", "content": '{"files":[]}'},
    }).encode("utf-8")

    class Response:
        def __enter__(self):
            return io.BytesIO(response_data)

        def __exit__(self, *args):
            return False

    def fake_urlopen(request, timeout):
        captured["request"] = request
        return Response()

    monkeypatch.setattr(main_module.urllib.request, "urlopen", fake_urlopen)
    main_module.call_agent_ollama("Create one file")

    body = json.loads(captured["request"].data.decode("utf-8"))
    assert body["model"] == "qwen2.5-coder:7b"
    assert body["stream"] is False


def test_project_files_excludes_private_and_external_paths():
    response = client.get("/project-files")
    assert response.status_code == 200
    files = response.json()["files"]

    assert ".env" not in files
    assert not any(path == ".git" or path.startswith(".git/") for path in files)
    assert not any(path == ".venv" or path.startswith(".venv/") for path in files)
    assert "README.md" in files
    assert "practice/practice.py" in files


def test_project_files_exclude_temporary_and_generated_files(monkeypatch, tmp_path):
    generated = tmp_path / "package" / "__pycache__"
    generated.mkdir(parents=True)
    (generated / "module.cpython-311.pyc").write_text("bytecode")
    pytest_cache = tmp_path / ".pytest_cache"
    pytest_cache.mkdir()
    (pytest_cache / "nodeids").write_text("test")
    (tmp_path / "standalone.pyc").write_text("bytecode")
    (tmp_path / "visible.py").write_text("print('visible')")

    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)

    response = client.get("/project-files")
    assert response.status_code == 200
    files = response.json()["files"]
    assert files == ["visible.py"]

    for path in (
        ".pytest_cache/nodeids",
        "package/__pycache__/module.cpython-311.pyc",
        "standalone.pyc",
    ):
        try:
            main_module.read_project_file(path)
            assert False, f"{path} should have been rejected"
        except ValueError:
            pass


def test_chat_stream_includes_selected_file(monkeypatch):
    captured = {}

    class RecordingProvider:
        def generate_chat_stream(self, messages):
            captured["messages"] = messages
            yield "I read the file"

    monkeypatch.setattr(main_module, "get_provider", lambda model=None: RecordingProvider())
    response = client.post(
        "/chat/stream",
        json={"message": "Explain this", "code_file": "README.md"},
    )

    assert response.status_code == 200
    user_message = captured["messages"][-1]
    assert user_message["role"] == "user"
    assert "Here is the file README.md:" in user_message["content"]
    assert "Question: Explain this" in user_message["content"]


def test_auto_search_picks_top_three_allowed_files(monkeypatch, tmp_path):
    (tmp_path / "search.py").write_text(
        "def search_orders():\n    return 'search order results'\n"
    )
    (tmp_path / "orders.py").write_text(
        "def place_order():\n    search_orders()\n"
    )
    (tmp_path / "billing.py").write_text("def charge_invoice():\n    pass\n")
    (tmp_path / "fourth.py").write_text("search order\n" * 20)
    (tmp_path / ".env").write_text("SECRET=hidden")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("hidden")
    (tmp_path / "package").mkdir()
    (tmp_path / "package" / "__pycache__").mkdir()
    (tmp_path / "package" / "__pycache__" / "hidden.pyc").write_text("hidden")

    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(main_module, "FILE_LIMIT", 400)

    selected = main_module.find_relevant_project_files("search order")

    assert len(selected) <= 3
    assert [relative for relative, _code, _truncated in selected] == [
        "fourth.py",
        "search.py",
        "orders.py",
    ]
    assert sum(len(code) for _relative, code, _truncated in selected) <= 400
    assert all(
        relative not in {".env", ".git/config"}
        and "__pycache__" not in relative
        for relative, _code, _truncated in selected
    )


def test_chat_stream_auto_search_shows_used_files(monkeypatch, tmp_path):
    (tmp_path / "alpha.py").write_text("def alpha_search():\n    pass\n")
    (tmp_path / "beta.py").write_text("def beta_payment():\n    pass\n")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(main_module, "FILE_LIMIT", 100)

    captured = {}

    class RecordingProvider:
        def generate_chat_stream(self, messages):
            captured["messages"] = messages
            yield "I used the relevant file"

    monkeypatch.setattr(main_module, "get_provider", lambda model=None: RecordingProvider())
    response = client.post(
        "/chat/stream",
        json={"message": "Explain alpha search", "code_file": "Auto"},
    )

    assert response.status_code == 200
    assert "Used files: alpha.py" in response.text
    user_message = captured["messages"][-1]["content"]
    assert "Here is the file alpha.py:" in user_message
    assert "Question: Explain alpha search" in user_message


def test_auto_search_finds_ollama_timeout(monkeypatch):
    monkeypatch.setattr(
        main_module,
        "PROJECT_ROOT",
        main_module.PROJECT_ROOT,
    )

    selected = main_module.find_relevant_project_files(
        "Where is the timeout for Ollama set?"
    )
    names = [relative for relative, _code, _truncated in selected]

    assert "packages/core-api/app/providers.py" in names


def test_suggest_approve_reject_and_undo_change(monkeypatch, tmp_path):
    practice = tmp_path / "practice"
    practice.mkdir()
    target = practice / "practice.py"
    target.write_text("def add(a, b):\n    return a + b\n")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)

    class RecordingProvider:
        def generate(self, prompt):
            return "def add(a, b):\n    return a + b + 1\n"

    monkeypatch.setattr(main_module, "get_provider", lambda model=None: RecordingProvider())
    response = client.post(
        "/suggest-change",
        json={"file": "practice/practice.py", "instruction": "Add one"},
    )
    assert response.status_code == 200
    suggestion = response.json()
    assert suggestion["before"].startswith("def add")
    assert suggestion["after"].endswith("+ 1")
    assert "a/practice/practice.py" in suggestion["diff"]

    approved = client.post(
        "/approve-change",
        json={"suggestion_id": suggestion["suggestion_id"]},
        headers={"Origin": "http://testserver"},
    )
    assert approved.status_code == 200
    assert target.read_text().endswith("+ 1")

    undone = client.post(
        "/undo-change",
        json={"file": "practice/practice.py"},
        headers={"Origin": "http://testserver"},
    )
    assert undone.status_code == 200
    assert target.read_text() == suggestion["before"]


def test_suggest_change_rejects_changed_empty_and_cross_site(monkeypatch, tmp_path):
    target = tmp_path / "practice.py"
    target.write_text("def add(a, b):\n    return a + b\n")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)

    class RecordingProvider:
        def generate(self, prompt):
            return " "

    monkeypatch.setattr(main_module, "get_provider", lambda model=None: RecordingProvider())
    empty = client.post(
        "/suggest-change",
        json={"file": "practice.py", "instruction": "Change it"},
    )
    assert empty.status_code == 422

    class ContentProvider:
        def generate(self, prompt):
            return "def add(a, b):\n    return a + b + 1\n"

    monkeypatch.setattr(main_module, "get_provider", ContentProvider)
    suggestion = client.post(
        "/suggest-change",
        json={"file": "practice.py", "instruction": "Add one"},
    ).json()
    target.write_text("changed outside the suggestion")
    conflict = client.post(
        "/approve-change",
        json={"suggestion_id": suggestion["suggestion_id"]},
        headers={"Origin": "http://testserver"},
    )
    assert conflict.status_code == 409

    target.write_text("def add(a, b):\n    return a + b\n")
    second = client.post(
        "/suggest-change",
        json={"file": "practice.py", "instruction": "Add one"},
    ).json()
    foreign = client.post(
        "/approve-change",
        json={"suggestion_id": second["suggestion_id"]},
        headers={"Origin": "https://evil.example"},
    )
    assert foreign.status_code == 403


def test_suggest_change_rejects_cutoff(monkeypatch, tmp_path):
    target = tmp_path / "practice.py"
    target.write_text("def add(a, b):\n    return a + b\n")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)

    class CutoffProvider:
        def generate(self, prompt):
            return "def add(a, b):\n    return a + b\n..."

    monkeypatch.setattr(main_module, "get_provider", CutoffProvider)
    response = client.post(
        "/suggest-change",
        json={"file": "practice.py", "instruction": "Finish the function"},
    )
    assert response.status_code == 422


def test_project_file_reader_rejects_private_and_outside_paths():
    for path in (".env", ".env.local", ".git/config", ".venv/bin/python", "../README.md"):
        try:
            main_module.read_project_file(path)
            assert False, f"{path} should have been rejected"
        except ValueError:
            pass


def test_large_project_file_is_reported(monkeypatch):
    monkeypatch.setattr(main_module, "FILE_LIMIT", 20)
    text, truncated = main_module.read_project_file("README.md")

    assert len(text) == 20
    assert truncated is True


def test_home_page_has_three_tabs():
    response = client.get("/")
    assert response.status_code == 200
    for label in ("Chat", "Agent", "Edit file"):
        assert label in response.text
    for panel in ('id="tab-chat"', 'id="tab-agent"', 'id="tab-edit"'):
        assert panel in response.text



def test_preview_only_serves_workspace_html_sandboxed(monkeypatch, tmp_path):
    workspace = tmp_path / "workspace" / "abc123"
    workspace.mkdir(parents=True)
    (workspace / "index.html").write_text("<h1>Hello</h1>")
    (workspace / "secret.txt").write_text("secret")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)

    response = client.get("/preview/abc123/index.html")
    assert response.status_code == 200
    assert "Hello" in response.text
    assert response.headers["content-security-policy"] == "sandbox allow-scripts"
    assert client.get("/preview/abc123/secret.txt").status_code == 404
    assert client.get("/preview/abc123/../secret.txt").status_code == 404


def test_smart_code_search_returns_line_ranges():
    response = client.get("/code-search", params={"q": "preview workspace html"})
    assert response.status_code == 200
    results = response.json()["results"]
    assert results
    assert any(result["file"].endswith("main.py") for result in results)
    assert results[0]["start_line"] >= 1
    assert results[0]["end_line"] >= results[0]["start_line"]
    assert "preview" in results[0]["snippet"].lower()


def test_run_tests_button_endpoint(monkeypatch):
    class Result:
        returncode = 0
        stdout = "27 passed"
        stderr = ""
    monkeypatch.setattr(main_module.subprocess, "run", lambda *args, **kwargs: Result())
    response = client.post("/run-tests")
    assert response.status_code == 200
    assert response.json() == {"passed": True, "output": "27 passed"}


def test_secret_check_never_returns_secret_value(monkeypatch, tmp_path):
    fake = "ghp_" + "A" * 30
    (tmp_path / "app.py").write_text(f"token = '{fake}'\n")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    response = client.get("/secret-check")
    assert response.status_code == 200
    assert response.json()["safe"] is False
    assert fake not in response.text
    assert main_module.redact_secrets(fake) == "[REDACTED SECRET]"


def test_git_status_and_save(monkeypatch):
    calls = []
    class Result:
        returncode = 0
        stdout = " M app.py\n"
        stderr = ""
    def fake_run(command, **kwargs):
        calls.append(command)
        return Result()
    monkeypatch.setattr(main_module.subprocess, "run", fake_run)
    monkeypatch.setattr(main_module, "secret_check", lambda: [])
    assert client.get("/git-status").json()["clean"] is False
    assert client.post("/git-save", json={"message": "Save work"}).json()["saved"] is True
    assert ["git", "add", "."] in calls
    assert ["git", "commit", "-m", "Save work"] in calls


def test_explain_error_button_exists():
    page = client.get("/").text
    assert 'id="error-text"' in page
    assert 'id="explain-error"' in page
    assert "Explain this error in simple English" in page


def test_interview_summary_button_exists():
    page = client.get("/").text
    assert 'id="interview-summary"' in page
    assert "Explain my AI Code Assistant project for an interview" in page
