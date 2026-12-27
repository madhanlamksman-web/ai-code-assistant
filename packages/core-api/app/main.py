from pathlib import Path
import difflib
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.providers import get_provider

app = FastAPI(title="AI Code Assistant")
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
FILE_LIMIT = 20_000
BLOCKED_NAMES = {
    ".env",
    ".git",
    ".venv",
    ".pytest_cache",
    "__pycache__",
}
BLOCKED_SUFFIXES = {".pyc", ".pyo"}
TEXT_SUFFIXES = {
    ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".html", ".css",
    ".json", ".md", ".txt", ".yml", ".yaml", ".toml", ".ini", ".cfg",
    ".csv", ".xml", ".sh", ".sql",
}
ANSWER_STYLE = (
    "You are a patient coding assistant for a beginner. Use simple English. "
    "For a coding request, answer in this order: 1) Short plan, "
    "2) Full code in a code block, 3) How to run, 4) Two useful suggestions. "
    "If the request is unclear, ask one short question before giving code. "
    "Do not invent files, commands, or results."
)
pending_changes: dict[str, dict] = {}
undo_changes: dict[str, dict[str, str]] = {}
agent_stopped: set[str] = set()


class ChatMessage(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    message: str
    history: list[ChatMessage] = Field(default_factory=list)
    code_file: str | None = None
    model: str | None = None


class ChatResponse(BaseModel):
    response: str
    provider: str


class SuggestChangeRequest(BaseModel):
    file: str
    instruction: str


class ChangeRequest(BaseModel):
    suggestion_id: str


class UndoRequest(BaseModel):
    file: str


class AgentRequest(BaseModel):
    task: str


class AgentStopRequest(BaseModel):
    agent_id: str


class GitSaveRequest(BaseModel):
    message: str


def is_safe_project_file(relative_path: str) -> bool:
    if not relative_path:
        return False
    if relative_path.startswith(".env") or relative_path.startswith(".env."):
        return False

    parts = Path(relative_path).parts
    if any(part in BLOCKED_NAMES for part in parts):
        return False
    if any(part == ".env" or part.startswith(".env.") for part in parts):
        return False
    if parts[-1].lower().endswith(tuple(BLOCKED_SUFFIXES)):
        return False

    project = PROJECT_ROOT.resolve()
    candidate = (project / relative_path).resolve()
    return candidate.is_relative_to(project)


def read_project_file(relative_path: str) -> tuple[str, bool]:
    if not is_safe_project_file(relative_path):
        raise ValueError("That file is not allowed.")

    path = (PROJECT_ROOT / relative_path).resolve()
    if not path.is_file():
        raise ValueError("That file could not be found.")

    text = path.read_text(encoding="utf-8", errors="replace")
    if len(text) > FILE_LIMIT:
        return text[:FILE_LIMIT], True
    return text, False


def keyword_tokens(text: str) -> set[str]:
    stop_words = {
        "about",
        "from",
        "for",
        "is",
        "that",
        "the",
        "this",
        "what",
        "where",
        "which",
        "with",
    }
    expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    return {
        token
        for token in re.findall(r"[A-Za-z0-9]+", expanded.lower())
        if len(token) >= 3 and token not in stop_words
    }


SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("GitHub token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b")),
    ("AWS key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer token", re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._-]{16,}")),
    ("secret assignment", re.compile(r"(?i)\b(?:api[_-]?key|password|secret|token)\s*[:=]\s*[\"'][^\"']{8,}[\"']")),
]


def redact_secrets(text: str) -> str:
    redacted = text
    for _name, pattern in SECRET_PATTERNS:
        redacted = pattern.sub("[REDACTED SECRET]", redacted)
    return redacted


def secret_check() -> list[dict]:
    findings = []
    project = PROJECT_ROOT.resolve()
    for path in sorted(project.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(project).as_posix()
        if not is_safe_project_file(relative) or Path(relative).suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for number, line in enumerate(lines, 1):
            for name, pattern in SECRET_PATTERNS:
                if pattern.search(line) and "REDACTED" not in line and "example" not in line.lower():
                    findings.append({"file": relative, "line": number, "type": name})
    return findings


def search_code_chunks(question: str, limit: int = 5) -> list[dict]:
    """Rank small code chunks with BM25 so answers cite exact line ranges."""
    keywords = keyword_tokens(question)
    if not keywords:
        return []
    project = PROJECT_ROOT.resolve()
    chunks = []
    for path in sorted(project.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(project).as_posix()
        if not is_safe_project_file(relative) or Path(relative).suffix.lower() not in TEXT_SUFFIXES:
            continue
        if "/tests/" in f"/{relative.lower()}" and not (keywords & {"test", "tests", "pytest", "testing"}):
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for start in range(0, max(len(lines), 1), 30):
            part = lines[start:start + 40]
            if not part:
                continue
            text = "\n".join(part)
            tokens = []
            expanded = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
            tokens = re.findall(r"[a-z0-9]+", expanded.lower())
            chunks.append({
                "file": relative,
                "start_line": start + 1,
                "end_line": start + len(part),
                "snippet": text[:1200],
                "tokens": tokens,
            })
    if not chunks:
        return []
    average_length = sum(len(c["tokens"]) for c in chunks) / len(chunks)
    document_frequency = {
        keyword: sum(keyword in c["tokens"] for c in chunks)
        for keyword in keywords
    }
    results = []
    for chunk in chunks:
        score = 0.0
        length = max(len(chunk["tokens"]), 1)
        for keyword in keywords:
            frequency = chunk["tokens"].count(keyword)
            if not frequency:
                continue
            df = document_frequency[keyword]
            idf = math.log(1 + (len(chunks) - df + 0.5) / (df + 0.5))
            score += idf * frequency * 2.2 / (frequency + 1.2 * (0.25 + 0.75 * length / max(average_length, 1)))
            if keyword in chunk["file"].lower():
                score += 1.5
        if score > 0:
            snippet = chunk["snippet"]
            lower_snippet = snippet.lower()
            positions = [lower_snippet.find(keyword) for keyword in keywords if keyword in lower_snippet]
            if positions and min(positions) > 300:
                start = max(0, min(positions) - 300)
                snippet = snippet[start:start + 1200]
            results.append({
                "file": chunk["file"],
                "start_line": chunk["start_line"],
                "end_line": chunk["end_line"],
                "snippet": redact_secrets(snippet),
                "score": round(score, 3),
            })
    results.sort(key=lambda item: (-item["score"], item["file"], item["start_line"]))
    return results[:max(1, min(limit, 10))]


def find_relevant_project_files(question: str) -> list[tuple[str, str, bool]]:
    keywords = keyword_tokens(question)
    if not keywords:
        return []

    project = PROJECT_ROOT.resolve()
    documents: list[tuple[str, str, str, bool]] = []
    for path in sorted(project.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(project).as_posix()
        if not is_safe_project_file(relative):
            continue
        try:
            text, truncated = read_project_file(relative)
        except (OSError, ValueError):
            continue
        documents.append((relative, text.lower(), text, truncated))

    document_frequency = {
        keyword: sum(
            1
            for _relative, text, _original, _truncated in documents
            if keyword in text
        )
        for keyword in keywords
    }
    asks_about_tests = bool(
        keyword_tokens(question) & {"test", "tests", "pytest", "testing"}
    )
    asks_about_docs = bool(
        keyword_tokens(question) & {
            "doc",
            "docs",
            "documentation",
            "readme",
        }
    )

    ranked: list[tuple[int, str, str, bool]] = []
    for relative, lower_text, original_text, truncated in documents:
        lower_relative = relative.lower()
        score = 0
        for keyword in keywords:
            frequency = document_frequency[keyword]
            rarity_weight = 20 + (40 // max(frequency, 1))
            occurrences = lower_text.count(keyword)
            if occurrences:
                score += min(occurrences, 5) * rarity_weight
        score += sum(
            10
            for keyword in keywords
            if keyword in lower_relative
        )

        is_test_file = (
            "/test" in f"/{lower_relative}"
            or lower_relative.startswith("test")
            or "/tests/" in f"/{lower_relative}"
        )
        is_readme = "readme" in lower_relative
        is_app_code = (
            "/app/" in f"/{lower_relative}"
            and lower_relative.endswith((".py", ".js", ".ts", ".tsx", ".html"))
        )
        if is_app_code:
            score += 100
        if (
            "/tests/" in f"/{lower_relative}"
            or lower_relative.startswith("test")
            or "/test_" in f"/{lower_relative}"
            or lower_relative.endswith("_test.py")
        ) and not asks_about_tests:
            continue
        if is_test_file and not asks_about_tests:
            score -= 35
        if is_readme and not asks_about_docs:
            score -= 35
        if score > 0:
            ranked.append((score, relative, original_text, truncated))

    ranked.sort(key=lambda item: (
        0 if (
            "/app/" in f"/{item[1].lower()}"
            and item[1].lower().endswith((".py", ".js", ".ts", ".tsx", ".html"))
        ) else 1,
        -item[0],
        item[1],
    ))

    selected: list[tuple[str, str, bool]] = []
    remaining = FILE_LIMIT
    per_file_limit = max(1, FILE_LIMIT // 3)
    for _score, relative, text, truncated in ranked[:3]:
        if remaining <= 0:
            break
        code = text[:min(per_file_limit, remaining)]
        selected.append((relative, code, truncated or len(code) < len(text)))
        remaining -= len(code)
    return selected


def is_small_text_project_file(relative_path: str) -> bool:
    if not is_safe_project_file(relative_path):
        return False
    path = (PROJECT_ROOT / relative_path).resolve()
    if not path.is_file() or path.stat().st_size > FILE_LIMIT:
        return False
    if Path(relative_path).suffix.lower() not in TEXT_SUFFIXES:
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return False
    return "\x00" not in text


def file_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def clean_suggested_content(answer: str) -> str | None:
    if not answer or not answer.strip():
        return None
    text = answer.strip()
    lower = text.lower()
    cutoff_markers = (
        "[cut off]", "[truncated]", "<truncated>", "truncated",
        "continues below", "continues here", "...",
    )
    if any(marker in lower for marker in cutoff_markers):
        return None

    fenced = re.match(
        r"^```(?:[A-Za-z0-9_-]+)?\s*\n(.*?)\n?```$",
        text,
        flags=re.DOTALL,
    )
    if fenced:
        text = fenced.group(1)
    if not text.strip():
        return None
    if len(text) > FILE_LIMIT:
        return None
    return text


def reject_cross_site_write(request: Request) -> None:
    origin = request.headers.get("origin")
    referer = request.headers.get("referer")
    source = origin or referer
    if not source:
        return
    source_host = urlsplit(source).hostname
    request_host = request.url.hostname
    if not source_host or source_host != request_host:
        raise HTTPException(status_code=403, detail="Write request rejected.")


def call_agent_ollama(task_prompt: str) -> str:
    base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    payload = json.dumps({
        "model": "qwen2.5-coder:7b",
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are a file-writing coding agent. "
                    "Do not run shell commands or execute code. "
                    "Return only valid JSON."
                ),
            },
            {"role": "user", "content": task_prompt},
        ],
        "stream": False,
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url}/api/chat",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            result = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, json.JSONDecodeError, OSError) as exc:
        raise RuntimeError("Could not reach Ollama for Agent mode.") from exc
    return result.get("message", {}).get("content", "")


def parse_agent_json(answer: str) -> dict | None:
    text = answer.strip()
    fenced = re.match(
        r"^```(?:json)?\s*\n(.*?)\n?```$",
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )
    if fenced:
        text = fenced.group(1).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def validate_agent_files(plan: dict, workspace: Path) -> tuple[list[tuple[str, str]], list[str]]:
    if not isinstance(plan.get("files"), list) or not plan["files"]:
        return [], ["The plan did not contain a files list."]

    safe_files: list[tuple[str, str]] = []
    errors: list[str] = []
    seen: set[str] = set()
    for item in plan["files"]:
        if not isinstance(item, dict):
            errors.append("A file entry was not an object.")
            continue
        relative = item.get("path")
        content = item.get("content")
        if not isinstance(relative, str) or not isinstance(content, str):
            errors.append("A file entry needs a text path and content.")
            continue
        relative = relative.strip().replace("\\", "/")
        parts = Path(relative).parts
        if (
            not relative
            or relative.startswith("/")
            or ".." in parts
            or any(part in BLOCKED_NAMES for part in parts)
            or parts[-1].lower().endswith(tuple(BLOCKED_SUFFIXES))
            or Path(relative).suffix.lower() not in TEXT_SUFFIXES
            or relative in seen
        ):
            errors.append(f"Unsafe or duplicate file path: {relative}")
            continue
        if "\x00" in content or len(content) > FILE_LIMIT:
            errors.append(f"File is too large or not text: {relative}")
            continue
        target = (workspace / relative).resolve()
        if not target.is_relative_to(workspace.resolve()):
            errors.append(f"File escapes the workspace: {relative}")
            continue
        seen.add(relative)
        safe_files.append((relative, content))
    return safe_files, errors


@app.get("/project-files")
def project_files() -> dict[str, list[str]]:
    files: list[str] = []
    project = PROJECT_ROOT.resolve()

    for path in sorted(project.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(project).as_posix()
        if not is_safe_project_file(relative):
            continue
        files.append(relative)

    return {"files": files}


@app.post("/run-tests")
def run_tests(http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-q"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"passed": False, "output": "Tests timed out after 120 seconds."}
    output = (result.stdout + result.stderr)[-4000:]
    return {"passed": result.returncode == 0, "output": output}


@app.get("/git-status")
def git_status() -> dict:
    result = subprocess.run(
        ["git", "status", "--short"], cwd=PROJECT_ROOT,
        capture_output=True, text=True, timeout=30, check=False,
    )
    return {"clean": not result.stdout.strip(), "output": result.stdout[-4000:]}


@app.post("/git-save")
def git_save(request: GitSaveRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    message = request.message.strip()
    if not message or len(message) > 100 or "\n" in message:
        raise HTTPException(status_code=400, detail="Write a short save message.")
    if secret_check():
        raise HTTPException(status_code=409, detail="Secret found. Remove it before Git save.")
    subprocess.run(["git", "add", "."], cwd=PROJECT_ROOT, timeout=30, check=False)
    result = subprocess.run(
        ["git", "commit", "-m", message], cwd=PROJECT_ROOT,
        capture_output=True, text=True, timeout=30, check=False,
    )
    return {"saved": result.returncode == 0, "output": (result.stdout + result.stderr)[-4000:]}


@app.get("/secret-check")
def get_secret_check() -> dict:
    findings = secret_check()
    return {"safe": not findings, "findings": findings}


@app.get("/code-search")
def code_search(q: str, limit: int = 5) -> dict:
    return {"query": q, "results": search_code_chunks(q, limit)}


@app.post("/agent/run")
def agent_run(request: AgentRequest) -> StreamingResponse:
    task = request.task.strip()
    agent_id = uuid.uuid4().hex
    agent_stopped.discard(agent_id)

    def events() -> Iterator[str]:
        yield f"data: {json.dumps({'step': 'Planning the task', 'agent_id': agent_id})}\n\n"
        if not task:
            yield 'data: {"step":"Stopped","error":"Type a task first."}\n\n'
            return

        workspace_root = (PROJECT_ROOT / "workspace").resolve()
        workspace = workspace_root / agent_id
        try:
            workspace.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            yield f"data: {json.dumps({'step':'Stopped','error':str(exc)})}\n\n"
            return

        previous_answer = ""
        previous_errors: list[str] = []
        safe_files: list[tuple[str, str]] = []
        for attempt in range(1, 4):
            if agent_id in agent_stopped:
                yield f"data: {json.dumps({'step':'Stopped','agent_id':agent_id})}\n\n"
                return
            if attempt == 1:
                prompt = (
                    "Create files for this task in a new workspace. "
                    "Use no shell commands and do not execute code. "
                    "Return valid JSON only in this form:\n"
                    '{"files":[{"path":"relative/file.txt","content":"file text"}],'
                    '"plan":"short plan"}\n\n'
                    f"Task: {task}"
                )
            else:
                prompt = (
                    "Fix the previous JSON file plan. "
                    "Use no shell commands and do not execute code. "
                    "Return valid JSON only with files and content. "
                    f"Errors: {'; '.join(previous_errors)}\n"
                    f"Previous answer: {previous_answer}"
                )
            yield f"data: {json.dumps({'step':f'Generation check {attempt} of 3','agent_id':agent_id})}\n\n"
            try:
                answer = call_agent_ollama(prompt)
            except RuntimeError as exc:
                yield f"data: {json.dumps({'step':'Stopped','error':str(exc),'agent_id':agent_id})}\n\n"
                return
            if agent_id in agent_stopped:
                yield f"data: {json.dumps({'step':'Stopped','agent_id':agent_id})}\n\n"
                return

            previous_answer = answer
            plan = parse_agent_json(answer)
            if plan is None:
                previous_errors = ["The answer was not valid JSON."]
                continue
            safe_files, previous_errors = validate_agent_files(plan, workspace)
            if not previous_errors:
                break

        if previous_errors:
            yield f"data: {json.dumps({'step':'Stopped','error':'The plan could not be checked after 3 tries.','agent_id':agent_id})}\n\n"
            return
        if not safe_files:
            yield f"data: {json.dumps({'step':'Stopped','error':'No valid files were produced.','agent_id':agent_id})}\n\n"
            return

        yield f"data: {json.dumps({'step':'Writing checked files','agent_id':agent_id})}\n\n"
        created: list[str] = []
        try:
            for relative, content in safe_files:
                if agent_id in agent_stopped:
                    yield f"data: {json.dumps({'step':'Stopped','agent_id':agent_id})}\n\n"
                    return
                target = (workspace / relative).resolve()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                created.append(relative)
        except OSError as exc:
            yield f"data: {json.dumps({'step':'Stopped','error':str(exc),'agent_id':agent_id})}\n\n"
            return

        yield f"data: {json.dumps({'step':'Checking created files','agent_id':agent_id})}\n\n"
        check_errors: list[str] = []
        for relative in created:
            target = (workspace / relative).resolve()
            if not target.is_file():
                check_errors.append(f"Missing file: {relative}")
                continue
            try:
                checked = target.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError) as exc:
                check_errors.append(f"Could not read {relative}: {exc}")
                continue
            if not checked or "\x00" in checked or len(checked) > FILE_LIMIT:
                check_errors.append(f"Invalid text file: {relative}")

        if check_errors:
            yield f"data: {json.dumps({'step':'Stopped','error':'; '.join(check_errors),'agent_id':agent_id})}\n\n"
            return

        yield f"data: {json.dumps({'step':'Finished','agent_id':agent_id,'workspace':str(workspace.relative_to(PROJECT_ROOT)),'files':created})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


@app.post("/agent/stop")
def agent_stop(request: AgentStopRequest) -> dict:
    agent_stopped.add(request.agent_id)
    return {"status": "stopped", "agent_id": request.agent_id}


@app.post("/suggest-change")
def suggest_change(request: SuggestChangeRequest) -> dict:
    relative_path = request.file
    if not is_small_text_project_file(relative_path):
        raise HTTPException(
            status_code=400,
            detail="Choose a small text file inside the project.",
        )
    try:
        before, truncated = read_project_file(relative_path)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if truncated:
        raise HTTPException(
            status_code=400,
            detail="That file is too large.",
        )
    if not request.instruction.strip():
        raise HTTPException(status_code=400, detail="Describe the change.")

    prompt = (
        "Return the complete updated text file only. "
        "Do not include a diff, code fences, or explanations. "
        "Never stop with an ellipsis or say that text is truncated.\n\n"
        f"File: {relative_path}\n"
        f"Change request: {request.instruction.strip()}\n\n"
        f"Current file content:\n{before}"
    )
    try:
        answer = get_provider().generate(prompt)
    except (RuntimeError, OSError) as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    after = clean_suggested_content(answer)
    if after is None:
        raise HTTPException(
            status_code=422,
            detail="The suggested answer was empty or incomplete.",
        )

    suggestion_id = uuid.uuid4().hex
    diff = "".join(difflib.unified_diff(
        before.splitlines(keepends=True),
        after.splitlines(keepends=True),
        fromfile=f"a/{relative_path}",
        tofile=f"b/{relative_path}",
    ))
    pending_changes[suggestion_id] = {
        "file": relative_path,
        "before": before,
        "after": after,
        "before_hash": file_hash(before),
    }
    return {
        "suggestion_id": suggestion_id,
        "file": relative_path,
        "before": before,
        "after": after,
        "diff": diff,
    }


@app.post("/approve-change")
def approve_change(change_request: ChangeRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    pending = pending_changes.get(change_request.suggestion_id)
    if pending is None:
        raise HTTPException(status_code=404, detail="Suggestion not found.")

    relative_path = pending["file"]
    if not is_small_text_project_file(relative_path):
        raise HTTPException(status_code=400, detail="The file is not allowed.")
    try:
        current, _truncated = read_project_file(relative_path)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if file_hash(current) != pending["before_hash"]:
        raise HTTPException(
            status_code=409,
            detail="The file changed after the suggestion.",
        )

    undo_changes[relative_path] = {
        "previous": current,
        "approved": pending["after"],
    }
    path = (PROJECT_ROOT / relative_path).resolve()
    path.write_text(pending["after"], encoding="utf-8")
    del pending_changes[change_request.suggestion_id]
    return {
        "status": "approved",
        "file": relative_path,
        "content": pending["after"],
    }


@app.post("/reject-change")
def reject_change(change_request: ChangeRequest) -> dict:
    if pending_changes.pop(change_request.suggestion_id, None) is None:
        raise HTTPException(status_code=404, detail="Suggestion not found.")
    return {"status": "rejected"}


@app.post("/undo-change")
def undo_change(change_request: UndoRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    relative_path = change_request.file
    if not is_small_text_project_file(relative_path):
        raise HTTPException(status_code=400, detail="The file is not allowed.")
    undo = undo_changes.pop(relative_path, None)
    if undo is None:
        raise HTTPException(status_code=404, detail="Nothing to undo.")

    try:
        current, _truncated = read_project_file(relative_path)
    except (ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if file_hash(current) != file_hash(undo["approved"]):
        raise HTTPException(
            status_code=409,
            detail="The file changed after approval.",
        )
    path = (PROJECT_ROOT / relative_path).resolve()
    path.write_text(undo["previous"], encoding="utf-8")
    return {"status": "undone", "file": relative_path}


@app.get("/preview/{workspace_id}/{file_path:path}")
def preview_workspace_file(workspace_id: str, file_path: str) -> FileResponse:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", workspace_id):
        raise HTTPException(status_code=404, detail="Preview not found.")
    workspace = (PROJECT_ROOT / "workspace" / workspace_id).resolve()
    target = (workspace / file_path).resolve()
    if (
        not target.is_relative_to(workspace)
        or target.suffix.lower() != ".html"
        or not target.is_file()
    ):
        raise HTTPException(status_code=404, detail="Preview not found.")
    return FileResponse(
        target,
        media_type="text/html",
        headers={
            "Content-Security-Policy": "sandbox allow-scripts",
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.get("/")
def chat_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> ChatResponse:
    provider = get_provider(request.model)
    return ChatResponse(
        response=provider.generate(request.message),
        provider=provider.__class__.__name__,
    )


@app.post("/chat/stream")
def chat_stream(request: ChatRequest) -> StreamingResponse:
    provider = get_provider(request.model)
    recent_messages = request.history[-5:]
    messages = [{"role": "system", "content": ANSWER_STYLE}] + [
        {"role": message.role, "content": message.content}
        for message in recent_messages
        if message.role in {"user", "assistant"}
    ]
    file_notice = ""
    user_content = request.message
    if request.code_file == "Auto":
        selected_files = find_relevant_project_files(request.message)
        if selected_files:
            sections = [
                f"Here is the file {relative}:\n```text\n{redact_secrets(code)}\n```"
                for relative, code, _truncated in selected_files
            ]
            user_content = (
                "\n\n".join(sections)
                + f"\n\nQuestion: {request.message}"
            )
            used_names = ", ".join(relative for relative, _code, _truncated in selected_files)
            file_notice = f"Used files: {used_names}"
            if any(truncated for _relative, _code, truncated in selected_files):
                file_notice += (
                    f"\nOnly the first {FILE_LIMIT:,} characters total were sent "
                    "because the project files were large."
                )
        else:
            file_notice = "No relevant project files were found."
    elif request.code_file:
        try:
            code, truncated = read_project_file(request.code_file)
            user_content = (
                f"Here is the file {request.code_file}:\n"
                f"```text\n{code}\n```\n\n"
                f"Question: {request.message}"
            )
            if truncated:
                file_notice = (
                    f"Only the first {FILE_LIMIT:,} characters of "
                    f"{request.code_file} were sent because the file is large."
                )
        except (ValueError, OSError):
            file_notice = "That file could not be opened. Please choose another file."

    messages.append({"role": "user", "content": user_content})

    def events() -> Iterator[str]:
        try:
            if file_notice:
                yield f"data: {json.dumps({'notice': file_notice})}\n\n"
            for chunk in provider.generate_chat_stream(messages):
                yield f"data: {json.dumps({'text': chunk})}\n\n"
            yield f"data: {json.dumps({'done': True})}\n\n"
        except RuntimeError as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
