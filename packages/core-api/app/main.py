from pathlib import Path
import difflib
import hashlib
import html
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
from urllib.parse import quote, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from app.providers import ALLOWED_MODELS, FAST_MODEL, KEEP_ALIVE, get_provider, speed_options

app = FastAPI(title="AI Code Assistant")


@app.on_event("startup")
def warm_up_model() -> None:
    if os.getenv("LLM_PROVIDER", "mock").lower() == "ollama":
        import threading

        provider = get_provider()
        threading.Thread(target=getattr(provider, "warm_up", lambda: None),
                         daemon=True).start()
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
    "You are a patient coding assistant for a beginner. Simple English. "
    "You can write ANY type of code in ANY language: Java, Python, "
    "JavaScript, TypeScript, HTML, CSS, SQL, C, C++, C#, PHP, Kotlin, "
    "Swift, Go, Rust, shell scripts, and more. "
    "RULE: when the user asks for code, ALWAYS give the code. "
    "Never refuse. Never say sorry. Never say you cannot, you are unable, "
    "or that it is not possible. Never answer a code request with only an "
    "explanation or only questions. "
    "If some detail is missing, make a simple sensible choice, state it in "
    "one short line, and still give complete runnable code. "
    "If the user did not name a language, pick the best simple language "
    "for the task (Python for general programs, HTML/CSS/JavaScript for "
    "web pages, Java when they mention Java or college Java work) and say "
    "which one you picked. "
    "Coding answer order: 1) Short plan 2) Full code: complete runnable "
    "code in a fenced code block with the language name 3) How to run it "
    "4) Two useful suggestions. "
    "Give the FULL code, never a partial snippet, never '...' placeholders, "
    "never 'rest of the code here'. "
    "For non-code questions, answer simply and directly. "
    "Never invent files, commands, or results."
)
# Stronger prompt used for the automatic retry when the small local model
# answers a code request with a refusal or with no code at all.
CODE_RETRY_STYLE = (
    "You are a code generator. Output code, not excuses. "
    "The user asked for code. Write the complete, runnable code now in a "
    "fenced code block with the language name. "
    "Any language is allowed: Java, Python, JavaScript, HTML, CSS, SQL, "
    "C, C++, and others. Use the language the user asked for; if none was "
    "named, choose a simple suitable one. "
    "Never say sorry. Never say you cannot. Never refuse. "
    "Do NOT ask questions instead of giving code. "
    "Make simple assumptions for missing details and write the full code. "
    "After the code block, add 2-3 short lines: how to run it."
)
AGENT_STYLE = (
    "You are a file-writing coding agent. You can create ANY type of code "
    "in ANY language: Java, Python, JavaScript, HTML, CSS, SQL, C, C++, "
    "and more. Always create the files for the task. Never refuse. "
    "Never say sorry. Never say you cannot. If a detail is missing, make "
    "a simple sensible choice and still create complete working files. "
    "Do not run shell commands or execute code. "
    "Return only valid JSON."
)

_CODE_WORDS = (
    "code", "program", "programme", "script", "function", "class",
    "app", "application", "website", "webpage", "web page", "page",
    "query", "algorithm", "api", "calculator", "game", "form",
    "login", "crud", "project", "snippet", "venum", "kudu", "ezhuthu",
)
_LANGUAGE_WORDS = (
    "java", "python", "javascript", "typescript", "html", "css", "sql",
    "mysql", "c++", "c#", "php", "kotlin", "swift", "golang", "rust",
    "react", "node", "spring", "django", "flask", "jdbc", "servlet",
    "jsp", "android",
)
_WRITE_WORDS = (
    "write", "create", "make", "build", "give", "generate", "develop",
    "want", "need", "show", "provide", "send", "do", "help me",
)
_REFUSAL_PATTERNS = (
    r"\bsorry\b", r"\bi can(?:not|'t| not)\b", r"\bi'?m unable\b",
    r"\bi am unable\b", r"\bunable to\b", r"\bas an ai\b",
    r"\bi'?m not able\b", r"\bnot possible\b", r"\bcan'?t help\b",
    r"\bcannot help\b", r"\bi won'?t\b", r"\bapolog",
)


def is_code_request(text: str) -> bool:
    """True when the user is asking for code to be written."""
    lowered = f" {text.lower()} "
    has_code_word = any(word in lowered for word in _CODE_WORDS)
    has_language = any(word in lowered for word in _LANGUAGE_WORDS)
    has_write = any(word in lowered for word in _WRITE_WORDS)
    if has_code_word and (has_write or has_language):
        return True
    if has_language and has_write:
        return True
    # e.g. "code for adding two numbers", "calculator code"
    return "code" in lowered


def answer_has_code(answer: str) -> bool:
    if "```" in answer:
        return True
    code_markers = (
        "public class", "public static", "def ", "function ", "class ",
        "import ", "#include", "select ", "insert into", "create table",
        "<html", "<div", "console.log", "system.out", "print(",
        "void ", "int main", "return ", "=>", "document.",
    )
    lowered = answer.lower()
    return any(marker in lowered for marker in code_markers)


def looks_like_refusal(answer: str) -> bool:
    lowered = answer.lower()
    return any(re.search(pattern, lowered) for pattern in _REFUSAL_PATTERNS)


def needs_code_retry(user_text: str, answer: str) -> bool:
    """Retry when a code request got a sorry/refusal or no code at all."""
    if not is_code_request(user_text):
        return False
    if looks_like_refusal(answer) and not answer_has_code(answer):
        return True
    # Short answer with no code block and no code = the model dodged it.
    return not answer_has_code(answer) and len(answer.strip()) < 600


def collect_answer(provider, messages: list[dict[str, str]]) -> str:
    return "".join(provider.generate_chat_stream(messages))


def answer_with_code_retry(provider, messages, user_text: str) -> str:
    """Answer once; if a code request got a refusal, retry once stronger.

    The mock provider is an offline placeholder, so it never retries.
    Fast-model default is unchanged: the retry uses the same provider.
    """
    answer = collect_answer(provider, messages)
    if provider.__class__.__name__ == "MockLLMProvider":
        return answer
    if not needs_code_retry(user_text, answer):
        return answer
    retry_messages = [
        {"role": "system", "content": CODE_RETRY_STYLE},
        {"role": "user", "content": user_text},
    ]
    retry_answer = collect_answer(provider, retry_messages)
    if answer_has_code(retry_answer) or not looks_like_refusal(retry_answer):
        return retry_answer
    if answer_has_code(answer):
        return answer
    return retry_answer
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
    model: str | None = None


class AgentStopRequest(BaseModel):
    agent_id: str


class GitSaveRequest(BaseModel):
    message: str


class PptSlideInput(BaseModel):
    title: str = Field(default="", max_length=200)
    points: list[str] = Field(default_factory=list, max_length=20)


class PptOutlineRequest(BaseModel):
    topic: str = Field(max_length=160)
    slide_count: int = 5
    language: str = Field(default="English simple", max_length=40)
    model: str | None = None


class PptRequest(BaseModel):
    title: str = Field(max_length=100)
    subtitle: str = Field(default="", max_length=160)
    author: str = Field(default="", max_length=60)
    theme: str = Field(default="blue-professional", max_length=40)
    slides: str = Field(default="", max_length=12000)
    structured_slides: list[PptSlideInput] | None = Field(default=None, max_length=40)
    use_custom_colors: bool = False
    primary_color: str = Field(default="#1d4ed8", max_length=7)
    background_color: str = Field(default="#eff6ff", max_length=7)
    text_color: str = Field(default="#1f2937", max_length=7)
    font: str = Field(default="Calibri", max_length=20)
    title_size: int = Field(default=48, ge=28, le=64)
    accent_shape: str = Field(default="bar", max_length=20)
    footer_text: str = Field(default="", max_length=80)


class WebsiteRequest(BaseModel):
    business_name: str = Field(max_length=80)
    business_type: str = Field(max_length=30)
    phone: str = Field(max_length=25)
    address: str = Field(max_length=200)
    services: str = Field(max_length=800)
    timings: str = Field(default="", max_length=80)


def is_safe_project_file(relative_path: str) -> bool:
    if not relative_path:
        return False
    if relative_path.startswith(".env") or relative_path.startswith(".env."):
        return False

    parts = Path(relative_path).parts
    if parts[:2] in {("workspace", "generated-websites"), ("workspace", "generated-ppt"), ("workspace", "generated-resume")}:
        return False
    if parts[:2] == ("workspace", "generated-websites"):
        return False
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


def call_agent_ollama(task_prompt: str, model: str | None = None) -> str:
    base_url = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    payload = json.dumps({
        "model": model if model in ALLOWED_MODELS else FAST_MODEL,
        "keep_alive": KEEP_ALIVE,
        "options": speed_options(len(task_prompt), num_predict=2048),
        "messages": [
            {"role": "system", "content": AGENT_STYLE},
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


BUSINESS_TYPES = {
    "clinic": ("Clinic", "🏥", "#0e7490", "#083344"),
    "shop": ("Shop", "🛍️", "#b45309", "#451a03"),
    "salon": ("Salon", "✂️", "#be185d", "#500724"),
    "restaurant": ("Restaurant", "🍽️", "#c2410c", "#431407"),
    "gym": ("Gym", "🏋️", "#15803d", "#052e16"),
    "boutique": ("Boutique", "👗", "#7e22ce", "#3b0764"),
    "tuition": ("Tuition Centre", "🎓", "#1d4ed8", "#172554"),
    "creator": ("Creator", "🎥", "#0f766e", "#042f2e"),
    "other": ("Business", "💼", "#334155", "#0f172a"),
}


def generated_websites_dir() -> Path:
    return (PROJECT_ROOT / "workspace" / "generated-websites").resolve()


def website_slug(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:50].strip("-")
    return slug or "business"


def clean_phone(raw_phone: str) -> str:
    digits = re.sub(r"\D", "", raw_phone)
    if len(digits) == 10:
        digits = "91" + digits
    if not 10 <= len(digits) <= 15:
        raise HTTPException(status_code=400, detail="Enter a correct phone number.")
    return digits


def render_business_website(request: WebsiteRequest, phone_digits: str) -> str:
    label, icon, accent, dark = BUSINESS_TYPES[request.business_type]
    name = html.escape(request.business_name.strip())
    address = html.escape(request.address.strip())
    timings = html.escape(request.timings.strip())
    services = [item.strip() for item in request.services.split(",") if item.strip()]
    service_cards = "\n".join(
        f'<div class="card"><span>{icon}</span><h3>{html.escape(service)}</h3></div>'
        for service in services
    )
    service_options = "\n".join(
        f'<option value="{html.escape(service, quote=True)}">{html.escape(service)}</option>'
        for service in services
    )
    timings_html = f'<p class="timings">🕒 {timings}</p>' if timings else ""
    whatsapp_text = quote(f"Hello {request.business_name.strip()}, I want to know more.")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{name} — {label}</title>
<meta name="description" content="{name} in Kanchipuram. Call or WhatsApp us.">
<style>
*{{box-sizing:border-box}}body{{margin:0;font-family:system-ui,Arial,sans-serif;color:#1f2937;background:#f8fafc}}
.demo{{background:#facc15;color:#111827;text-align:center;padding:10px;font-weight:700;font-size:14px}}
header{{background:linear-gradient(135deg,{dark},{accent});color:#fff;padding:56px 20px;text-align:center}}
header .icon{{font-size:52px}}h1{{margin:10px 0;font-size:40px;line-height:1.1}}header p{{opacity:.92}}
.actions{{display:flex;gap:12px;justify-content:center;flex-wrap:wrap;margin-top:24px}}
.btn{{display:inline-block;padding:14px 22px;border-radius:999px;background:#fff;color:{dark};font-weight:800;text-decoration:none}}
.btn.whatsapp{{background:#22c55e;color:#fff}}
main{{max-width:900px;margin:auto;padding:28px 18px 90px}}h2{{color:{dark}}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:14px}}
.card{{background:#fff;border:1px solid #e5e7eb;border-radius:16px;padding:20px;text-align:center}}
.card span{{font-size:30px}}.panel{{background:#fff;border:1px solid #e5e7eb;border-radius:16px;padding:22px;margin-top:22px}}
label{{display:block;font-weight:700;margin:14px 0 6px}}input,select,textarea{{width:100%;padding:12px;border:1px solid #cbd5e1;border-radius:10px;font-size:16px}}
button{{width:100%;margin-top:18px;padding:14px;border:0;border-radius:999px;background:{accent};color:#fff;font-size:16px;font-weight:800;cursor:pointer}}
footer{{text-align:center;color:#64748b;padding:24px}}.timings{{font-weight:700}}
</style>
</head>
<body>
<div class="demo">Demo concept — not the official website</div>
<header><div class="icon">{icon}</div><h1>{name}</h1><p>{label} • Kanchipuram</p>
<div class="actions"><a class="btn" href="tel:+{phone_digits}">📞 Call now</a>
<a class="btn whatsapp" href="https://wa.me/{phone_digits}?text={whatsapp_text}">WhatsApp</a></div></header>
<main>
<h2>Our services</h2><div class="grid">{service_cards}</div>
<section class="panel"><h2>Visit us</h2><p>📍 {address}</p>{timings_html}
<p><a href="https://www.google.com/maps/search/?api=1&amp;query={quote(request.business_name.strip() + ' ' + request.address.strip())}">Open in Google Maps</a></p></section>
<section class="panel"><h2>Book / Enquire</h2>
<form id="enquiry-form">
<label for="customer-name">Your name</label><input id="customer-name" required>
<label for="customer-phone">Your phone</label><input id="customer-phone" inputmode="tel" required>
<label for="service">Service</label><select id="service">{service_options}</select>
<label for="message">Message</label><textarea id="message" rows="3"></textarea>
<button type="submit">Send on WhatsApp</button></form></section>
</main>
<footer>{name} • Demo made with CodeWithMadhan</footer>
<script>
document.getElementById("enquiry-form").addEventListener("submit", function (event) {{
  event.preventDefault();
  const text = "Hello, I am " + document.getElementById("customer-name").value +
    ". My phone: " + document.getElementById("customer-phone").value +
    ". Service: " + document.getElementById("service").value +
    ". " + document.getElementById("message").value;
  window.open("https://wa.me/{phone_digits}?text=" + encodeURIComponent(text), "_blank");
}});
</script>
</body>
</html>
"""


@app.post("/generate-website")
def generate_website(request: WebsiteRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    name = request.business_name.strip()
    if len(name) < 2 or not re.search(r"[A-Za-z0-9]", name):
        raise HTTPException(status_code=400, detail="Enter the business name.")
    if request.business_type not in BUSINESS_TYPES:
        raise HTTPException(status_code=400, detail="Choose a correct business type.")
    if not request.address.strip():
        raise HTTPException(status_code=400, detail="Enter the business address.")
    services = [item.strip() for item in request.services.split(",") if item.strip()]
    if not services or len(services) > 12 or any(len(item) > 60 for item in services):
        raise HTTPException(status_code=400, detail="Enter 1 to 12 services, separated by commas.")
    phone_digits = clean_phone(request.phone)

    folder = generated_websites_dir()
    folder.mkdir(parents=True, exist_ok=True)
    base_slug = website_slug(name)
    slug = base_slug
    number = 2
    while (folder / f"{slug}.html").exists():
        slug = f"{base_slug}-{number}"
        number += 1
    target = (folder / f"{slug}.html").resolve()
    if not target.is_relative_to(folder):
        raise HTTPException(status_code=400, detail="Invalid website name.")
    target.write_text(render_business_website(request, phone_digits), encoding="utf-8")
    return {
        "business_name": name,
        "slug": slug,
        "file": f"workspace/generated-websites/{slug}.html",
        "preview_url": f"/generated-websites/{slug}.html",
    }


@app.get("/generated-websites")
def list_generated_websites() -> dict:
    folder = generated_websites_dir()
    if not folder.is_dir():
        return {"websites": []}
    websites = [
        {"slug": path.stem, "preview_url": f"/generated-websites/{path.name}"}
        for path in sorted(folder.glob("*.html"), key=lambda item: item.stem)
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*\.html", path.name)
    ]
    return {"websites": websites}


@app.get("/generated-websites/{filename}")
def preview_generated_website(filename: str) -> FileResponse:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.html", filename):
        raise HTTPException(status_code=404, detail="Website preview not found.")
    folder = generated_websites_dir()
    target = (folder / filename).resolve()
    if not target.is_relative_to(folder) or not target.is_file():
        raise HTTPException(status_code=404, detail="Website preview not found.")
    return FileResponse(
        target,
        media_type="text/html",
        headers={
            "Content-Security-Policy": "sandbox allow-scripts",
            "X-Content-Type-Options": "nosniff",
        },
    )


PPT_THEMES = {
    "blue-professional": ("Blue Professional", "1D4ED8", "EFF6FF", "172554", "1F2937"),
    "dark-modern": ("Dark Modern", "38BDF8", "0F172A", "F8FAFC", "E2E8F0"),
    "pink-creative": ("Pink Creative", "DB2777", "FDF2F8", "831843", "374151"),
    "green-fresh": ("Green Fresh", "16A34A", "F0FDF4", "052E16", "1F2937"),
    "orange-bold": ("Orange Bold", "EA580C", "FFF7ED", "431407", "1F2937"),
    "minimal-white": ("Minimal White", "111827", "FFFFFF", "111827", "374151"),
    "purple-royal": ("Purple Royal", "7C3AED", "F5F3FF", "2E1065", "1F2937"),
    "teal-ocean": ("Teal Ocean", "0F766E", "F0FDFA", "042F2E", "1F2937"),
    "red-energy": ("Red Energy", "DC2626", "FEF2F2", "450A0A", "1F2937"),
    "golden-luxury": ("Golden Luxury", "B45309", "FFFBEB", "451A03", "374151"),
    "navy-corporate": ("Navy Corporate", "1E3A8A", "E0E7FF", "0B1226", "1F2937"),
    "mint-soft": ("Mint Soft", "059669", "ECFDF5", "064E3B", "374151"),
    "sunset-gradient": ("Sunset Gradient", "F97316", "FFF1F2", "7C2D12", "374151"),
    "sky-light": ("Sky Light", "0284C7", "F0F9FF", "082F49", "1F2937"),
    "rose-elegant": ("Rose Elegant", "E11D48", "FFF1F2", "4C0519", "374151"),
    "lime-pop": ("Lime Pop", "65A30D", "F7FEE7", "1A2E05", "1F2937"),
    "indigo-tech": ("Indigo Tech", "4F46E5", "EEF2FF", "1E1B4B", "1F2937"),
    "brown-earth": ("Brown Earth", "92400E", "FEF3C7", "451A03", "374151"),
    "cyan-future": ("Cyan Future", "0891B2", "ECFEFF", "083344", "1F2937"),
    "mono-black": ("Mono Black", "FACC15", "111827", "FFFFFF", "E5E7EB"),
}


def generated_ppt_dir() -> Path:
    return (PROJECT_ROOT / "workspace" / "generated-ppt").resolve()


def parse_ppt_slides(raw: str, title: str, subtitle: str) -> list[tuple[str, list[str]]]:
    text = raw.strip()
    if not text:
        topic = subtitle.strip() or title.strip()
        return [
            ("Introduction", [f"What is {topic}?", "Why this topic matters", "What we will learn today"]),
            ("Problem", ["Current difficulty", "Who is affected", "Example from real life"]),
            ("Solution", ["Our simple idea", "How it works", "Why it helps"]),
            ("Features", ["Main feature one", "Main feature two", "Main feature three"]),
            ("Conclusion", ["Summary", "Benefits", "Next steps"]),
        ]
    blocks = re.split(r"(?m)^\s*---\s*$|\n\s*\n", text)
    slides = []
    for block in blocks:
        lines = [line.strip(" \t-•*") for line in block.strip().splitlines() if line.strip()]
        if not lines:
            continue
        heading, points = lines[0], lines[1:]
        if len(heading) > 90:
            raise HTTPException(status_code=400, detail="Slide heading is too long (max 90 characters).")
        if len(points) > 8:
            raise HTTPException(status_code=400, detail="Each slide can have maximum 8 points.")
        if any(len(point) > 180 for point in points):
            raise HTTPException(status_code=400, detail="Each point is too long (max 180 characters).")
        slides.append((heading, points or ["Add your points here"]))
    if not slides:
        raise HTTPException(status_code=400, detail="Add at least one slide.")
    if len(slides) > 30:
        raise HTTPException(status_code=400, detail="Maximum 30 slides allowed.")
    return slides


def validate_structured_slides(
    structured: list[PptSlideInput] | None,
) -> list[tuple[str, list[str]]] | None:
    """Validate easy slide boxes. Empty boxes are ignored."""
    if not structured:
        return None
    slides: list[tuple[str, list[str]]] = []
    for item in structured:
        heading = item.title.strip()
        points = [point.strip(" \t-•*") for point in item.points if point.strip()]
        if not heading and not points:
            continue
        if not heading:
            raise HTTPException(status_code=400, detail="Each slide needs a title.")
        if len(heading) > 90:
            raise HTTPException(status_code=400, detail="Slide heading is too long (max 90 characters).")
        if len(points) > 8:
            raise HTTPException(status_code=400, detail="Each slide can have maximum 8 points.")
        if any(len(point) > 180 for point in points):
            raise HTTPException(status_code=400, detail="Each point is too long (max 180 characters).")
        slides.append((heading, points or ["Add your points here"]))
    if not slides:
        return None
    if len(slides) > 30:
        raise HTTPException(status_code=400, detail="Maximum 30 slides allowed.")
    return slides


def template_ppt_outline(topic: str, slide_count: int) -> list[dict]:
    """Deterministic beginner-friendly outline used offline / as fallback."""
    plan = [
        ("Introduction", [f"What is {topic}?", "Why this topic matters", "What we will learn today"]),
        ("Problem", ["Current difficulty", "Who is affected", "Example from real life"]),
        ("Solution", ["Our simple idea", "How it works", "Why it helps"]),
        ("Features", ["Main feature one", "Main feature two", "Main feature three"]),
        ("How It Works", ["Step one", "Step two", "Step three"]),
        ("Benefits", ["Saves time", "Easy to use", "Useful for everyone"]),
        ("Example", ["A real-life example", "What happens step by step", "Result we get"]),
        ("Advantages", ["Simple and clear", "Low cost", "Fast to start"]),
        ("Challenges", ["Common difficulty", "How we handle it", "What to improve next"]),
        ("Future Scope", ["New features we can add", "More users we can help", "Long-term goal"]),
        ("Summary", [f"{topic} in short", "Main points to remember", "Why it is useful"]),
        ("Conclusion", ["Final message", "Benefits in one line", "Next steps"]),
        ("Questions", ["Thank you for listening", "Your questions are welcome", "Contact for more details"]),
        ("References", ["Books and websites used", "Tools used", "Thank you"]),
        ("Thank You", ["Thank you", "Questions?", "Have a nice day"]),
    ]
    # Always end with Conclusion when the user asks for a short deck.
    if slide_count <= 5:
        chosen = [plan[0], plan[1], plan[2], plan[3], plan[11]][:slide_count]
        if slide_count >= 3 and chosen[-1][0] != "Conclusion":
            chosen[-1] = plan[11]
    else:
        chosen = plan[:slide_count]
    return [{"title": title, "points": list(points)} for title, points in chosen]


def _clean_outline_slides(raw_slides: object, slide_count: int) -> list[dict] | None:
    if not isinstance(raw_slides, list):
        return None
    slides: list[dict] = []
    for item in raw_slides:
        if not isinstance(item, dict):
            continue
        heading = str(item.get("title") or item.get("heading") or "").strip()
        raw_points = item.get("points") or item.get("bullets") or item.get("content") or []
        if isinstance(raw_points, str):
            raw_points = raw_points.splitlines()
        if not isinstance(raw_points, list):
            continue
        points = [str(point).strip(" \t-•*0123456789.)") for point in raw_points if str(point).strip()]
        points = [point[:180] for point in points if point][:8]
        if heading and points:
            slides.append({"title": heading[:90], "points": points})
    if len(slides) < min(3, slide_count):
        return None
    return slides[:slide_count]


def parse_ai_ppt_outline(text: str, topic: str, slide_count: int) -> list[dict] | None:
    """Parse AI JSON (or simple lines) into slides. None means use template."""
    cleaned = re.sub(r"```(?:json)?", "", text or "", flags=re.IGNORECASE).strip()
    # Try JSON object/array anywhere in the reply.
    for start_char, end_char in (("[", "]"), ("{", "}")):
        start, end = cleaned.find(start_char), cleaned.rfind(end_char)
        if start >= 0 and end > start:
            try:
                data = json.loads(cleaned[start:end + 1])
            except (ValueError, TypeError):
                continue
            if isinstance(data, dict):
                data = data.get("slides") or data.get("outline") or []
            slides = _clean_outline_slides(data, slide_count)
            if slides:
                return _pad_outline(slides, topic, slide_count)
    # Fallback: markdown headings / "Title:" lines with bullet points.
    slides: list[dict] = []
    current: dict | None = None
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        heading_match = re.match(r"^(?:#{1,3}\s*|slide\s*\d+\s*[:.-]\s*)(.+)$", line, re.IGNORECASE)
        bullet_match = re.match(r"^[-•*]\s+(.+)$", line)
        if heading_match:
            current = {"title": heading_match.group(1).strip(" :")[:90], "points": []}
            slides.append(current)
        elif bullet_match and current is not None:
            current["points"].append(bullet_match.group(1).strip()[:180])
    slides = [slide for slide in slides if slide["title"] and slide["points"]]
    if len(slides) >= min(3, slide_count):
        return _pad_outline(slides[:slide_count], topic, slide_count)
    return None


def _pad_outline(slides: list[dict], topic: str, slide_count: int) -> list[dict]:
    if len(slides) >= slide_count:
        return slides[:slide_count]
    used = {slide["title"].lower() for slide in slides}
    for extra in template_ppt_outline(topic, 15):
        if len(slides) >= slide_count:
            break
        if extra["title"].lower() not in used:
            slides.append(extra)
            used.add(extra["title"].lower())
    return slides[:slide_count]


@app.post("/ppt/outline")
def ppt_outline(request: PptOutlineRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    topic = request.topic.strip()
    if len(topic) < 2 or not re.search(r"[A-Za-z0-9]", topic):
        raise HTTPException(status_code=400, detail="Enter the presentation topic.")
    if not 3 <= request.slide_count <= 15:
        raise HTTPException(status_code=400, detail="Choose 3 to 15 slides.")
    language = request.language.strip() or "English simple"
    prompt = (
        "PPT_OUTLINE_JSON\n"
        f"Topic: {topic}\n"
        f"Slides: {request.slide_count}\n"
        f"Language: {language}\n"
        f"Create exactly {request.slide_count} presentation slides about the topic. "
        "Use simple words for a beginner student. Each slide needs a short title "
        "and 3 short bullet points. Reply with JSON only, no explanation, in this "
        'format: [{"title": "Introduction", "points": ["Point one", "Point two", "Point three"]}]'
    )
    provider = get_provider(request.model)
    source = "ai"
    slides = None
    try:
        slides = parse_ai_ppt_outline(provider.generate(prompt), topic, request.slide_count)
    except Exception:
        slides = None
    if not slides:
        slides = template_ppt_outline(topic, request.slide_count)
        source = "template"
    return {"topic": topic, "slide_count": len(slides), "source": source,
            "provider": provider.__class__.__name__, "slides": slides}


def build_pptx(request: PptRequest, slides: list[tuple[str, list[str]]], target: Path) -> None:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.enum.text import PP_ALIGN
    from pptx.util import Inches, Pt

    _label, accent, background, title_color, body_color = PPT_THEMES[request.theme]
    if request.use_custom_colors:
        accent = request.primary_color.lstrip("#").upper()
        background = request.background_color.lstrip("#").upper()
        title_color = body_color = request.text_color.lstrip("#").upper()
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    blank = prs.slide_layouts[6]

    def rgb(value): return RGBColor.from_string(value)
    def add_slide():
        slide = prs.slides.add_slide(blank)
        fill = slide.background.fill
        fill.solid(); fill.fore_color.rgb = rgb(background)
        if request.accent_shape == "bar":
            bar = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), prs.slide_width, Inches(0.18))
            bar.fill.solid(); bar.fill.fore_color.rgb = rgb(accent); bar.line.fill.background()
        elif request.accent_shape == "circle":
            circle = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(12.15), Inches(6.25), Inches(1.7), Inches(1.7))
            circle.fill.solid(); circle.fill.fore_color.rgb = rgb(accent); circle.line.fill.background()
        elif request.accent_shape == "diagonal":
            shape = slide.shapes.add_shape(MSO_SHAPE.RIGHT_TRIANGLE, Inches(11.2), Inches(0), Inches(2.133), Inches(1.6))
            shape.rotation = 180
            shape.fill.solid(); shape.fill.fore_color.rgb = rgb(accent); shape.line.fill.background()
        return slide
    def textbox(slide, x, y, w, h, text, size, color, bold=False, align=PP_ALIGN.LEFT):
        box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        frame = box.text_frame; frame.word_wrap = True
        para = frame.paragraphs[0]; para.text = text; para.alignment = align
        para.font.size = Pt(size); para.font.bold = bold
        para.font.name = request.font; para.font.color.rgb = rgb(color)
        for run in para.runs:
            run.font.size = Pt(size); run.font.bold = bold
            run.font.name = request.font; run.font.color.rgb = rgb(color)
        return box
    def footer(slide, number):
        textbox(slide, 0.6, 7.02, 8, 0.3, request.footer_text.strip() or request.title.strip(), 11, body_color)
        textbox(slide, 12.35, 7.02, 0.5, 0.3, str(number), 11, body_color, align=PP_ALIGN.RIGHT)

    slide = add_slide()
    textbox(slide, 0.9, 2.0, 11.5, 1.6, request.title.strip(), request.title_size, title_color, bold=True, align=PP_ALIGN.CENTER)
    if request.subtitle.strip():
        textbox(slide, 1.4, 3.75, 10.5, 0.9, request.subtitle.strip(), 26, accent, align=PP_ALIGN.CENTER)
    if request.author.strip():
        textbox(slide, 1.4, 5.0, 10.5, 0.6, request.author.strip(), 20, body_color, align=PP_ALIGN.CENTER)
    footer(slide, 1)

    for index, (heading, points) in enumerate(slides, start=2):
        slide = add_slide()
        textbox(slide, 0.8, 0.55, 11.7, 1.0, heading, 38, title_color, bold=True)
        box = slide.shapes.add_textbox(Inches(1.0), Inches(1.85), Inches(11.2), Inches(4.8))
        frame = box.text_frame; frame.word_wrap = True
        for i, point in enumerate(points):
            para = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            para.text = f"•  {point}"; para.space_after = Pt(16)
            para.font.size = Pt(26 if len(points) <= 5 else 22)
            para.font.name = request.font; para.font.color.rgb = rgb(body_color)
            for run in para.runs:
                run.font.name = request.font; run.font.color.rgb = rgb(body_color)
                run.font.size = para.font.size
        footer(slide, index)

    slide = add_slide()
    textbox(slide, 0.9, 2.7, 11.5, 1.2, "Thank You", 52, title_color, bold=True, align=PP_ALIGN.CENTER)
    textbox(slide, 1.4, 4.15, 10.5, 0.7, "Questions?", 28, accent, align=PP_ALIGN.CENTER)
    footer(slide, len(slides) + 2)
    prs.core_properties.title = request.title.strip()
    prs.core_properties.author = request.author.strip() or "AI Code Assistant"
    prs.save(target)


@app.post("/generate-ppt")
def generate_ppt(request: PptRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    title = request.title.strip()
    if len(title) < 2 or not re.search(r"[A-Za-z0-9]", title):
        raise HTTPException(status_code=400, detail="Enter the presentation title.")
    if request.theme not in PPT_THEMES:
        raise HTTPException(status_code=400, detail="Choose a correct PPT design theme.")
    if request.font not in {"Calibri", "Arial", "Georgia", "Verdana"}:
        raise HTTPException(status_code=400, detail="Choose a correct font.")
    if request.accent_shape not in {"bar", "circle", "diagonal", "none"}:
        raise HTTPException(status_code=400, detail="Choose a correct accent shape.")
    for color in (request.primary_color, request.background_color, request.text_color):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise HTTPException(status_code=400, detail="Choose correct colors.")
    slides = validate_structured_slides(request.structured_slides) or parse_ppt_slides(
        request.slides, title, request.subtitle)
    folder = generated_ppt_dir(); folder.mkdir(parents=True, exist_ok=True)
    base_slug = website_slug(title); slug = base_slug; number = 2
    while (folder / f"{slug}.pptx").exists():
        slug = f"{base_slug}-{number}"; number += 1
    target = (folder / f"{slug}.pptx").resolve()
    if not target.is_relative_to(folder):
        raise HTTPException(status_code=400, detail="Invalid presentation name.")
    build_pptx(request, slides, target)
    return {"title": title, "theme": request.theme, "theme_label": PPT_THEMES[request.theme][0],
            "slug": slug, "file": f"workspace/generated-ppt/{slug}.pptx",
            "download_url": f"/generated-ppt/{slug}.pptx",
            "slide_titles": [heading for heading, _ in slides],
            "slide_count": len(slides) + 2}


@app.get("/generated-ppt")
def list_generated_ppt() -> dict:
    folder = generated_ppt_dir()
    if not folder.is_dir():
        return {"presentations": []}
    return {"presentations": [
        {"slug": path.stem, "download_url": f"/generated-ppt/{path.name}"}
        for path in sorted(folder.glob("*.pptx"), key=lambda item: item.stem)
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*\.pptx", path.name)]}


@app.get("/generated-ppt/{filename}")
def download_generated_ppt(filename: str) -> FileResponse:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.pptx", filename):
        raise HTTPException(status_code=404, detail="Presentation not found.")
    folder = generated_ppt_dir(); target = (folder / filename).resolve()
    if not target.is_relative_to(folder) or not target.is_file():
        raise HTTPException(status_code=404, detail="Presentation not found.")
    return FileResponse(target, filename=filename,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"X-Content-Type-Options": "nosniff"})


# --- Resume Builder (v16) -------------------------------------------------
RESUME_THEMES = {
    "blue-clean": ("Blue Clean", "1D4ED8", "EFF6FF"),
    "green-fresh": ("Green Fresh", "15803D", "F0FDF4"),
    "dark-simple": ("Dark Simple", "111827", "F3F4F6"),
    "purple-soft": ("Purple Soft", "7C3AED", "F5F3FF"),
}


class ResumeRequest(BaseModel):
    name: str = Field(max_length=80)
    role: str = Field(default="", max_length=80)
    email: str = Field(default="", max_length=120)
    phone: str = Field(default="", max_length=25)
    city: str = Field(default="", max_length=80)
    summary: str = Field(default="", max_length=1200)
    skills: str = Field(default="", max_length=800)
    projects: str = Field(default="", max_length=3000)
    education: str = Field(default="", max_length=1200)
    experience: str = Field(default="", max_length=2000)
    links: str = Field(default="", max_length=600)
    theme: str = Field(default="blue-clean", max_length=40)


class ResumeSummaryRequest(BaseModel):
    name: str = Field(default="", max_length=80)
    role: str = Field(default="", max_length=80)
    skills: str = Field(default="", max_length=800)
    projects: str = Field(default="", max_length=2000)
    education: str = Field(default="", max_length=800)
    model: str | None = None


def generated_resume_dir() -> Path:
    return (PROJECT_ROOT / "workspace" / "generated-resume").resolve()


def _resume_lines(raw: str) -> list[str]:
    return [line.strip(" \t-•*") for line in raw.splitlines() if line.strip()]


def validate_resume(request: ResumeRequest) -> dict:
    name = request.name.strip()
    if len(name) < 2 or not re.search(r"[A-Za-z]", name):
        raise HTTPException(status_code=400, detail="Enter your full name.")
    if request.theme not in RESUME_THEMES:
        raise HTTPException(status_code=400, detail="Choose a correct resume design.")
    email = request.email.strip()
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=400, detail="Enter a correct email, or leave it empty.")
    phone = request.phone.strip()
    if phone and not re.fullmatch(r"\+?[0-9][0-9 ()-]{6,20}", phone):
        raise HTTPException(status_code=400, detail="Enter a correct phone number, or leave it empty.")
    skills = [s.strip() for s in re.split(r"[,\n]", request.skills) if s.strip()]
    if len(skills) > 30 or any(len(s) > 60 for s in skills):
        raise HTTPException(status_code=400, detail="Keep skills short: maximum 30 skills.")
    return {
        "name": name, "role": request.role.strip(), "email": email,
        "phone": phone, "city": request.city.strip(),
        "summary": request.summary.strip(), "skills": skills,
        "projects": _resume_lines(request.projects),
        "education": _resume_lines(request.education),
        "experience": _resume_lines(request.experience),
        "links": _resume_lines(request.links), "theme": request.theme,
    }


def template_resume_summary(data: dict) -> str:
    """Honest summary from only what the user typed. Never invents skills."""
    role = data.get("role") or "student developer"
    skills = [s.strip() for s in re.split(r"[,\n]", data.get("skills", "")) if s.strip()][:5]
    parts = [f"I am a {role}."]
    if skills:
        parts.append("My skills include " + ", ".join(skills) + ".")
    if (data.get("projects") or "").strip():
        parts.append("I have built projects to practise and learn, and I explain my work honestly.")
    if (data.get("education") or "").strip():
        parts.append("I am learning step by step and looking for a chance to grow with real work.")
    return " ".join(parts)


@app.post("/resume/summary")
def resume_summary(request: ResumeSummaryRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    data = {"role": request.role.strip(), "skills": request.skills,
            "projects": request.projects, "education": request.education}
    if not (data["role"] or data["skills"].strip()):
        raise HTTPException(status_code=400, detail="Type your role or skills first.")
    prompt = (
        "RESUME_SUMMARY\n"
        "Write a short honest resume summary (3 sentences, simple English) using ONLY "
        "the details below. Do not invent skills, marks, companies or experience.\n"
        f"Role: {data['role']}\nSkills: {request.skills[:400]}\n"
        f"Projects: {request.projects[:600]}\nEducation: {request.education[:300]}\n"
        "Reply with the summary only."
    )
    provider = get_provider(request.model)
    source, summary = "template", ""
    try:
        text = provider.generate(prompt).strip()
        # Mock/garbage replies fall back to the honest template.
        if 40 <= len(text) <= 800 and "RESUME_SUMMARY" not in text:
            summary, source = text, "ai"
    except Exception:
        summary = ""
    if not summary:
        summary = template_resume_summary(data)
    return {"summary": summary, "source": source,
            "provider": provider.__class__.__name__}


def render_resume_html(data: dict) -> str:
    label, accent, light = RESUME_THEMES[data["theme"]]
    e = html.escape
    contact = " • ".join(x for x in [data["email"], data["phone"], data["city"]] if x)

    def section(title, body):
        return f"<section><h2>{e(title)}</h2>{body}</section>" if body else ""

    def bullets(items):
        return "<ul>" + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>" if items else ""

    skills = ", ".join(data["skills"])
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(data['name'])} - Resume</title><style>
body{{font-family:Arial,sans-serif;margin:0;color:#1f2937;background:#fff}}
header{{background:#{accent};color:#fff;padding:28px 36px}}
header h1{{margin:0;font-size:30px}} header p{{margin:6px 0 0}}
main{{padding:24px 36px;max-width:800px;margin:auto}}
h2{{color:#{accent};border-bottom:2px solid #{light};padding-bottom:4px;font-size:18px}}
li{{margin:4px 0}}</style></head><body>
<header><h1>{e(data['name'])}</h1>
{f"<p>{e(data['role'])}</p>" if data['role'] else ""}
{f"<p>{e(contact)}</p>" if contact else ""}</header><main>
{section("Summary", f"<p>{e(data['summary'])}</p>" if data['summary'] else "")}
{section("Skills", f"<p>{e(skills)}</p>" if skills else "")}
{section("Projects", bullets(data['projects']))}
{section("Education", bullets(data['education']))}
{section("Internship / Experience", bullets(data['experience']))}
{section("Links", bullets(data['links']))}
</main></body></html>"""


def _pdf_escape(text: str) -> str:
    safe = text.encode("latin-1", "replace").decode("latin-1")
    return safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _wrap_pdf(text: str, size: float, width: float = 495) -> list[str]:
    max_chars = max(20, int(width / (size * 0.5)))
    lines: list[str] = []
    for raw in text.splitlines() or [""]:
        words, current = raw.split(), ""
        for word in words:
            while len(word) > max_chars:
                if current:
                    lines.append(current); current = ""
                lines.append(word[:max_chars]); word = word[max_chars:]
            if len(current) + len(word) + 1 > max_chars:
                lines.append(current); current = word
            else:
                current = f"{current} {word}".strip()
        lines.append(current)
    return lines


def build_resume_pdf(data: dict) -> bytes:
    """Small built-in PDF writer. No extra library to install."""
    _label, accent, _light = RESUME_THEMES[data["theme"]]
    ar, ag, ab = (int(accent[i:i + 2], 16) / 255 for i in (0, 2, 4))
    # (text, size, bold, color, space_before)
    items: list[tuple[str, float, bool, tuple, float]] = []
    contact = "  |  ".join(x for x in [data["email"], data["phone"], data["city"]] if x)
    header = [(data["name"], 24, True), (data["role"], 13, False), (contact, 11, False)]
    header = [(t, s, b) for t, s, b in header if t]

    def add_section(title, lines, bullet=False):
        if not lines:
            return
        items.append((title.upper(), 13, True, (ar, ag, ab), 16))
        for line in lines:
            for i, wrapped in enumerate(_wrap_pdf(line, 11)):
                prefix = "- " if bullet and i == 0 else ("  " if bullet else "")
                items.append((prefix + wrapped, 11, False, (0.12, 0.16, 0.22), 3 if i == 0 else 1))

    if data["summary"]:
        add_section("Summary", [data["summary"]])
    if data["skills"]:
        add_section("Skills", [", ".join(data["skills"])])
    add_section("Projects", data["projects"], bullet=True)
    add_section("Education", data["education"], bullet=True)
    add_section("Internship / Experience", data["experience"], bullet=True)
    add_section("Links", data["links"], bullet=True)

    pages: list[list[str]] = [[]]
    y = 742.0
    band_h = 34 + sum(s + 8 for _t, s, _b in header)
    pages[0].append(f"{ar:.3f} {ag:.3f} {ab:.3f} rg 0 {842 - band_h:.1f} 595 {band_h:.1f} re f")
    hy = 842 - 42
    for text, size, bold in header:
        font = "F2" if bold else "F1"
        pages[0].append(f"BT /{font} {size} Tf 1 1 1 rg 50 {hy:.1f} Td ({_pdf_escape(text)}) Tj ET")
        hy -= size + 8
    y = 842 - band_h - 28
    for text, size, bold, (r, g, b), space in items:
        y -= space + size
        if y < 50:
            pages.append([]); y = 792 - size
        font = "F2" if bold else "F1"
        pages[-1].append(
            f"BT /{font} {size} Tf {r:.3f} {g:.3f} {b:.3f} rg 50 {y:.1f} Td ({_pdf_escape(text)}) Tj ET")

    objects: list[bytes] = []
    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font1 = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    font2 = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    page_ids = []
    for lines in pages:
        stream = "\n".join(lines).encode("latin-1", "replace")
        content = add_obj(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        page_ids.append((content, None))
    kids = []
    for content, _ in page_ids:
        kids.append(add_obj(
            f"<< /Type /Page /Parent PAGES /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 {font1} 0 R /F2 {font2} 0 R >> >> "
            f"/Contents {content} 0 R >>".encode()))
    pages_id = add_obj(("<< /Type /Pages /Kids [" + " ".join(f"{k} 0 R" for k in kids) +
                        f"] /Count {len(kids)} >>").encode())
    for kid in kids:
        objects[kid - 1] = objects[kid - 1].replace(b"PAGES", f"{pages_id} 0 R".encode())
    catalog = add_obj(f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode())

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\n"
            f"startxref\n{xref}\n%%EOF").encode()
    return bytes(out)


@app.post("/resume/preview")
def resume_preview(request: ResumeRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    data = validate_resume(request)
    return {"html": render_resume_html(data), "theme_label": RESUME_THEMES[data["theme"]][0]}


@app.post("/generate-resume")
def generate_resume(request: ResumeRequest, http_request: Request) -> dict:
    reject_cross_site_write(http_request)
    data = validate_resume(request)
    folder = generated_resume_dir(); folder.mkdir(parents=True, exist_ok=True)
    base_slug = website_slug(data["name"]) + "-resume"
    slug, number = base_slug, 2
    while (folder / f"{slug}.pdf").exists():
        slug = f"{base_slug}-{number}"; number += 1
    target = (folder / f"{slug}.pdf").resolve()
    if not target.is_relative_to(folder):
        raise HTTPException(status_code=400, detail="Invalid resume name.")
    target.write_bytes(build_resume_pdf(data))
    return {"name": data["name"], "theme": data["theme"],
            "theme_label": RESUME_THEMES[data["theme"]][0], "slug": slug,
            "file": f"workspace/generated-resume/{slug}.pdf",
            "download_url": f"/generated-resume/{slug}.pdf"}


@app.get("/generated-resume")
def list_generated_resumes() -> dict:
    folder = generated_resume_dir()
    if not folder.is_dir():
        return {"resumes": []}
    return {"resumes": [
        {"slug": path.stem, "download_url": f"/generated-resume/{path.name}"}
        for path in sorted(folder.glob("*.pdf"), key=lambda item: item.stem)
        if re.fullmatch(r"[a-z0-9][a-z0-9-]*\.pdf", path.name)]}


@app.get("/generated-resume/{filename}")
def download_generated_resume(filename: str) -> FileResponse:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.pdf", filename):
        raise HTTPException(status_code=404, detail="Resume not found.")
    folder = generated_resume_dir(); target = (folder / filename).resolve()
    if not target.is_relative_to(folder) or not target.is_file():
        raise HTTPException(status_code=404, detail="Resume not found.")
    return FileResponse(target, filename=filename, media_type="application/pdf",
                        headers={"X-Content-Type-Options": "nosniff"})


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
                    "Any type of code in any language is allowed. "
                    "Always create complete working files; never refuse, "
                    "never say sorry, never say you cannot. "
                    "Use no shell commands and do not execute code. "
                    "Return valid JSON only in this form:\n"
                    '{"files":[{"path":"relative/file.txt","content":"file text"}],'
                    '"plan":"short plan"}\n\n'
                    f"Task: {task}"
                )
            else:
                prompt = (
                    "Your previous answer was not usable. Do not refuse, "
                    "do not say sorry, do not explain. Output ONLY valid "
                    "JSON with complete files and full code content for "
                    f"this task: {task}\n"
                    "Use no shell commands and do not execute code. "
                    "JSON form: "
                    '{"files":[{"path":"relative/file.txt","content":"file text"}],'
                    '"plan":"short plan"}\n'
                    f"Errors: {'; '.join(previous_errors)}\n"
                    f"Previous answer: {previous_answer}"
                )
            yield f"data: {json.dumps({'step':f'Generation check {attempt} of 3','agent_id':agent_id})}\n\n"
            try:
                answer = call_agent_ollama(prompt, model=request.model)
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
        "Always make the change; never refuse, never say sorry, "
        "never say you cannot. "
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
    messages = [
        {"role": "system", "content": ANSWER_STYLE},
        {"role": "user", "content": request.message},
    ]
    return ChatResponse(
        response=answer_with_code_retry(provider, messages, request.message),
        provider=provider.__class__.__name__,
    )


@app.post("/chat/stream")
def chat_stream(request: ChatRequest) -> StreamingResponse:
    provider = get_provider(request.model)
    recent_messages = request.history[-5:]
    messages = [{"role": "system", "content": ANSWER_STYLE}] + [
        {"role": message.role, "content": message.content[-2000:]}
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
            if is_code_request(request.message) and (
                provider.__class__.__name__ != "MockLLMProvider"
            ):
                # Buffer code answers so a refusal can be retried before
                # the user ever sees a "sorry" instead of code.
                answer = answer_with_code_retry(
                    provider, messages, request.message)
                yield f"data: {json.dumps({'text': answer})}\n\n"
            else:
                for chunk in provider.generate_chat_stream(messages):
                    yield f"data: {json.dumps({'text': chunk})}\n\n"
            done_event = {"done": True}
            if getattr(provider, "last_tokens_per_second", None):
                done_event["tokens_per_second"] = provider.last_tokens_per_second
            yield f"data: {json.dumps(done_event)}\n\n"
        except RuntimeError as exc:
            yield f"data: {json.dumps({'error': str(exc)})}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")
