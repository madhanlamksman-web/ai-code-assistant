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

    def fake_agent(prompt, model=None):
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
        lambda prompt, model=None: next(answers),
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


def test_agent_uses_fast_model_by_default(monkeypatch):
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
    assert body["model"] == "qwen2.5-coder:1.5b"  # fast default in v17
    assert body["stream"] is False
    assert body["keep_alive"] == "30m"
    assert body["options"]["num_ctx"] <= 4096
    # Smart model still available when chosen.
    main_module.call_agent_ollama("Create one file", "qwen2.5-coder:7b")
    body = json.loads(captured["request"].data.decode("utf-8"))
    assert body["model"] == "qwen2.5-coder:7b"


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


def test_home_page_has_four_tabs():
    response = client.get("/")
    assert response.status_code == 200
    for label in ("Chat", "Agent", "Edit file", "Website"):
        assert label in response.text
    for panel in ('id="tab-chat"', 'id="tab-agent"', 'id="tab-edit"', 'id="tab-website"'):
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


def website_payload(**changes):
    payload = {
        "business_name": "Bagya Dental Clinic",
        "business_type": "clinic",
        "phone": "99520 09391",
        "address": "29, Hospital Road, Kanchipuram",
        "services": "Dental checkup, Cleaning, Braces",
        "timings": "Mon-Sat 10 AM - 8 PM",
    }
    payload.update(changes)
    return payload


def test_generate_website_success_unique_and_preview(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    first = client.post("/generate-website", json=website_payload())
    second = client.post("/generate-website", json=website_payload())

    assert first.status_code == 200
    assert first.json()["slug"] == "bagya-dental-clinic"
    assert second.json()["slug"] == "bagya-dental-clinic-2"
    generated = tmp_path / "workspace" / "generated-websites" / "bagya-dental-clinic.html"
    assert generated.is_file()
    page = generated.read_text(encoding="utf-8")
    assert "Demo concept — not the official website" in page
    assert 'href="tel:+919952009391"' in page
    assert "https://wa.me/919952009391" in page
    assert "Dental checkup" in page
    assert "29, Hospital Road, Kanchipuram" in page

    listing = client.get("/generated-websites")
    assert [item["slug"] for item in listing.json()["websites"]] == [
        "bagya-dental-clinic",
        "bagya-dental-clinic-2",
    ]
    preview = client.get(first.json()["preview_url"])
    assert preview.status_code == 200
    assert preview.headers["content-security-policy"] == "sandbox allow-scripts"


def test_generate_website_escapes_user_input(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    response = client.post(
        "/generate-website",
        json=website_payload(
            business_name='<script>alert("x")</script> Salon',
            business_type="salon",
            address='<img src=x onerror=alert(1)>',
            services='<b>Haircut</b>, Facial',
        ),
    )
    assert response.status_code == 200
    page = client.get(response.json()["preview_url"]).text
    assert '<script>alert("x")</script>' not in page
    assert "&lt;script&gt;" in page
    assert "<img src=x" not in page
    assert "&lt;b&gt;Haircut&lt;/b&gt;" in page


def test_generate_website_rejects_invalid_details(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    assert client.post(
        "/generate-website", json=website_payload(phone="123")
    ).status_code == 400
    assert client.post(
        "/generate-website", json=website_payload(business_name="!!!")
    ).status_code == 400
    assert client.post(
        "/generate-website", json=website_payload(business_type="bank")
    ).status_code == 400
    assert client.post(
        "/generate-website", json=website_payload(services="")
    ).status_code == 400
    assert not (tmp_path / "workspace" / "generated-websites").exists()


def test_generated_website_preview_blocks_path_traversal(monkeypatch, tmp_path):
    folder = tmp_path / "workspace" / "generated-websites"
    folder.mkdir(parents=True)
    (folder / "demo.html").write_text("<h1>Demo</h1>", encoding="utf-8")
    (tmp_path / "secret.html").write_text("secret", encoding="utf-8")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)

    assert client.get("/generated-websites/demo.html").status_code == 200
    assert client.get("/generated-websites/../secret.html").status_code == 404
    assert client.get("/generated-websites/%2e%2e%2fsecret.html").status_code == 404
    assert client.get("/generated-websites/demo.txt").status_code == 404


def test_website_tab_form_exists():
    page = client.get("/").text
    assert 'id="website-form"' in page
    assert 'id="generate-website"' in page
    assert "Client Website Generator" in page
    assert 'fetch("/generate-website"' in page
    assert 'id="website-preview"' in page


def ppt_payload(**changes):
    payload = {
        "title": "StudyFlow Project",
        "subtitle": "Student Task Manager",
        "author": "Madhan P",
        "theme": "blue-professional",
        "slides": "Introduction\nWhat is StudyFlow\nWhy students need it\n\nFeatures\nTasks\nQuestion papers\nAI assistant",
    }
    payload.update(changes)
    return payload


def test_ppt_themes_count_is_20():
    assert len(main_module.PPT_THEMES) == 20
    page = client.get("/").text
    assert page.count('class="theme-card"') == 20
    for theme in main_module.PPT_THEMES:
        assert f'data-theme="{theme}"' in page


def test_generate_ppt_success_download_and_slide_count(monkeypatch, tmp_path):
    from pptx import Presentation
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    response = client.post("/generate-ppt", json=ppt_payload())
    assert response.status_code == 200
    data = response.json()
    assert data["slug"] == "studyflow-project"
    assert data["slide_count"] == 4
    assert data["slide_titles"] == ["Introduction", "Features"]
    generated = tmp_path / "workspace" / "generated-ppt" / "studyflow-project.pptx"
    assert generated.is_file()
    assert len(Presentation(generated).slides) == 4
    download = client.get(data["download_url"])
    assert download.status_code == 200
    assert download.content[:2] == b"PK"
    listing = client.get("/generated-ppt")
    assert [item["slug"] for item in listing.json()["presentations"]] == ["studyflow-project"]


def test_generate_ppt_few_themes_and_default_outline(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    for theme in ["dark-modern", "pink-creative", "mono-black", "sunset-gradient"]:
        response = client.post("/generate-ppt", json=ppt_payload(theme=theme, slides=""))
        assert response.status_code == 200
        assert response.json()["slide_count"] == 7
        assert response.json()["slide_titles"][0] == "Introduction"


def test_generate_ppt_rejects_invalid(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    assert client.post("/generate-ppt", json=ppt_payload(title="!!!")).status_code == 400
    assert client.post("/generate-ppt", json=ppt_payload(title="")).status_code == 400
    assert client.post("/generate-ppt", json=ppt_payload(theme="unknown")).status_code == 400
    assert client.post("/generate-ppt", json=ppt_payload(slides="H\n" + "\n".join("p" for _ in range(9)))).status_code == 400
    assert not (tmp_path / "workspace" / "generated-ppt").exists()


def test_generated_ppt_download_blocks_traversal(monkeypatch, tmp_path):
    folder = tmp_path / "workspace" / "generated-ppt"
    folder.mkdir(parents=True)
    (folder / "demo.pptx").write_bytes(b"PK demo")
    (tmp_path / "secret.pptx").write_bytes(b"secret")
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    assert client.get("/generated-ppt/demo.pptx").status_code == 200
    assert client.get("/generated-ppt/../secret.pptx").status_code == 404
    assert client.get("/generated-ppt/%2e%2e%2fsecret.pptx").status_code == 404
    assert client.get("/generated-ppt/demo.txt").status_code == 404


def test_ppt_and_tools_tabs_exist():
    page = client.get("/").text
    for tab in ["chat", "agent", "edit", "website", "ppt", "tools"]:
        assert f'data-tab="{tab}"' in page
        assert f'id="tab-{tab}"' in page
    assert 'id="ppt-form"' in page
    assert 'fetch("/generate-ppt"' in page
    tools_section = page.split('id="tab-tools"', 1)[1]
    for tool_id in ["interview-summary", "explain-error", "run-tests", "git-save", "secret-check", "code-search-form"]:
        assert f'id="{tool_id}"' in tools_section


def test_generate_ppt_custom_colors_font_shape(monkeypatch, tmp_path):
    from pptx import Presentation
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    response = client.post("/generate-ppt", json=ppt_payload(
        use_custom_colors=True, primary_color="#ff6600", background_color="#101820",
        text_color="#ffffff", font="Georgia", title_size=56,
        accent_shape="diagonal", footer_text="CodeWithMadhan"))
    assert response.status_code == 200
    generated = tmp_path / "workspace" / "generated-ppt" / "studyflow-project.pptx"
    prs = Presentation(generated)
    texts = [shape.text_frame.text for slide in prs.slides for shape in slide.shapes if shape.has_text_frame]
    assert any("CodeWithMadhan" in text for text in texts)
    fonts = {run.font.name for slide in prs.slides for shape in slide.shapes if shape.has_text_frame
             for para in shape.text_frame.paragraphs for run in para.runs}
    assert "Georgia" in fonts
    page = client.get("/").text
    for element_id in ["ppt-use-custom", "ppt-primary-color", "ppt-background-color",
                       "ppt-text-color", "ppt-font", "ppt-title-size",
                       "ppt-accent-shape", "ppt-footer-text", "ppt-custom-preview"]:
        assert f'id="{element_id}"' in page


def test_generate_ppt_rejects_invalid_custom(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    assert client.post("/generate-ppt", json=ppt_payload(primary_color="red")).status_code == 400
    assert client.post("/generate-ppt", json=ppt_payload(background_color="#12345")).status_code == 400
    assert client.post("/generate-ppt", json=ppt_payload(font="Comic Sans")).status_code == 400
    assert client.post("/generate-ppt", json=ppt_payload(accent_shape="star")).status_code == 400


def test_ppt_outline_mock_success_structure_and_count():
    for count in (5, 8, 10):
        response = client.post("/ppt/outline", json={"topic": "Artificial Intelligence", "slide_count": count})
        assert response.status_code == 200
        data = response.json()
        assert data["slide_count"] == count
        assert len(data["slides"]) == count
        assert data["source"] in {"ai", "template"}
        for slide in data["slides"]:
            assert slide["title"]
            assert 1 <= len(slide["points"]) <= 8


def test_ppt_outline_rejects_invalid_topic_and_count():
    assert client.post("/ppt/outline", json={"topic": "!", "slide_count": 5}).status_code == 400
    assert client.post("/ppt/outline", json={"topic": "", "slide_count": 5}).status_code == 400
    assert client.post("/ppt/outline", json={"topic": "AI", "slide_count": 2}).status_code == 400
    assert client.post("/ppt/outline", json={"topic": "AI", "slide_count": 16}).status_code == 400


def test_ppt_outline_fallback_when_ai_returns_garbage(monkeypatch):
    class GarbageProvider:
        def generate(self, prompt):
            return "Sorry, I cannot do that today!!!"

    monkeypatch.setattr(main_module, "get_provider", lambda model=None: GarbageProvider())
    response = client.post("/ppt/outline", json={"topic": "Water Saving", "slide_count": 5})
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "template"
    assert len(data["slides"]) == 5
    assert data["slides"][0]["title"] == "Introduction"


def test_parse_ai_ppt_outline_json_fences_and_lines():
    fenced = '```json\n[{"title":"Intro","points":["One","Two"]},' \
             '{"title":"Uses","points":["A"]},' \
             '{"title":"End","points":["Bye"]}]\n```'
    slides = main_module.parse_ai_ppt_outline(fenced, "AI", 3)
    assert [slide["title"] for slide in slides] == ["Intro", "Uses", "End"]
    lines = "## Intro\n- One\n- Two\n## Uses\n- A\n## End\n- Bye"
    slides = main_module.parse_ai_ppt_outline(lines, "AI", 3)
    assert [slide["title"] for slide in slides] == ["Intro", "Uses", "End"]
    assert main_module.parse_ai_ppt_outline("total garbage", "AI", 5) is None


def test_generate_ppt_structured_slides(monkeypatch, tmp_path):
    from pptx import Presentation
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    response = client.post("/generate-ppt", json=ppt_payload(
        slides="Old heading\nOld point",
        structured_slides=[
            {"title": "Introduction", "points": ["What is AI?", "Why it matters"]},
            {"title": "", "points": []},
            {"title": "Conclusion", "points": ["Summary"]},
        ]))
    assert response.status_code == 200
    data = response.json()
    assert data["slide_titles"] == ["Introduction", "Conclusion"]
    assert data["slide_count"] == 4
    generated = tmp_path / "workspace" / "generated-ppt" / "studyflow-project.pptx"
    assert len(Presentation(generated).slides) == 4
    # Invalid structured slides are rejected and write nothing new.
    bad = client.post("/generate-ppt", json=ppt_payload(
        structured_slides=[{"title": "H", "points": ["p"] * 9}]))
    assert bad.status_code == 400


def test_easy_ppt_ui_exists():
    page = client.get("/").text
    for element_id in ["ppt-topic", "ppt-slide-count", "generate-outline",
                       "fill-example", "ppt-slide-boxes", "add-slide",
                       "ppt-outline-status", "ppt-slides"]:
        assert f'id="{element_id}"' in page
    assert "Generate Outline with AI" in page
    assert "Add Slide" in page
    assert "Fill example" in page
    assert 'fetch("/ppt/outline"' in page
    assert "collectStructuredSlides" in page
    assert "structured_slides" in page
    assert "Advanced" in page


def resume_payload(**overrides):
    payload = {
        "name": "Madhan P", "role": "Java Developer (Fresher)",
        "email": "madhan@example.com", "phone": "", "city": "Kanchipuram",
        "summary": "Student developer learning Java and web development.",
        "skills": "Java, Python, HTML, CSS",
        "projects": "StudyFlow - student task manager\nAI Code Assistant",
        "education": "B.E. Computer Science (2024-2028)",
        "experience": "Agentic AI internship, December 2026",
        "links": "github.com/example", "theme": "blue-clean",
    }
    payload.update(overrides)
    return payload


def test_generate_resume_pdf_and_download(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    response = client.post("/generate-resume", json=resume_payload())
    assert response.status_code == 200
    data = response.json()
    assert data["download_url"] == "/generated-resume/madhan-p-resume.pdf"
    pdf = tmp_path / "workspace" / "generated-resume" / "madhan-p-resume.pdf"
    content = pdf.read_bytes()
    assert content.startswith(b"%PDF-1.4")
    assert b"Madhan P" in content and b"SKILLS" in content
    download = client.get(data["download_url"])
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/pdf"
    assert client.get("/generated-resume").json()["resumes"][0]["slug"] == "madhan-p-resume"
    # Second generate does not overwrite the first.
    again = client.post("/generate-resume", json=resume_payload(theme="dark-simple"))
    assert again.json()["slug"] == "madhan-p-resume-2"


def test_resume_validation_and_escaping(monkeypatch, tmp_path):
    monkeypatch.setattr(main_module, "PROJECT_ROOT", tmp_path)
    assert client.post("/generate-resume", json=resume_payload(name="1")).status_code == 400
    assert client.post("/generate-resume", json=resume_payload(email="bad")).status_code == 400
    assert client.post("/generate-resume", json=resume_payload(phone="abc")).status_code == 400
    assert client.post("/generate-resume", json=resume_payload(theme="nope")).status_code == 400
    preview = client.post("/resume/preview", json=resume_payload(
        name="<script>alert(1)</script> Madhan"))
    assert preview.status_code == 200
    assert "<script>alert(1)</script>" not in preview.json()["html"]
    assert "&lt;script&gt;" in preview.json()["html"]
    assert client.get("/generated-resume/..%2Fsecret.pdf").status_code == 404


def test_resume_summary_honest_fallback():
    response = client.post("/resume/summary", json={
        "role": "Java Developer (Fresher)", "skills": "Java, Python",
        "projects": "StudyFlow", "education": "B.E. CSE"})
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "template"
    assert "Java" in data["summary"]
    assert "Spring Boot" not in data["summary"]
    assert client.post("/resume/summary", json={}).status_code == 400


def test_resume_tab_ui_exists():
    page = client.get("/").text
    for element_id in ["tab-resume", "resume-form", "resume-name", "resume-theme",
                       "resume-preview", "resume-download", "resume-summary-help"]:
        assert f'id="{element_id}"' in page
    assert 'data-tab="resume"' in page
    assert 'fetch("/generate-resume"' in page
    assert 'fetch("/resume/preview"' in page
    assert "Blue Clean" in page and "Dark Simple" in page
