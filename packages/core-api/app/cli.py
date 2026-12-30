"""Small terminal chat for AI Code Assistant.

Run from the project root:
    PYTHONPATH=packages/core-api LLM_PROVIDER=ollama .venv/bin/python -m app.cli
"""

from collections.abc import Callable

from app.main import ANSWER_STYLE, answer_with_code_retry, read_project_file
from app.providers import get_provider


def run_cli(
    input_fn: Callable[[str], str] = input,
    print_fn: Callable[[str], None] = print,
    provider=None,
) -> None:
    provider = provider or get_provider()
    history: list[dict[str, str]] = []
    print_fn("AI Code Assistant CLI")
    print_fn("Type /new for a new chat, /file path/to/file to ask about a file, /quit to stop.")

    while True:
        try:
            message = input_fn("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print_fn("")
            return

        if not message:
            continue
        if message in {"/quit", "/exit"}:
            return
        if message == "/new":
            history.clear()
            print_fn("New chat started.")
            continue

        user_content = message
        if message.startswith("/file "):
            parts = message.split(maxsplit=2)
            if len(parts) < 3:
                print_fn("Use: /file path/to/file your question")
                continue
            relative_path, question = parts[1], parts[2]
            try:
                code, truncated = read_project_file(relative_path)
            except (ValueError, OSError):
                print_fn("That file could not be opened. Please choose another file.")
                continue
            if truncated:
                print_fn("Only the first part of that large file was sent.")
            user_content = (
                f"Here is the file {relative_path}:\n```text\n{code}\n```\n\n"
                f"Question: {question}"
            )

        messages = (
            [{"role": "system", "content": ANSWER_STYLE}]
            + history[-5:]
            + [{"role": "user", "content": user_content}]
        )
        try:
            answer = answer_with_code_retry(provider, messages, message)
        except RuntimeError as exc:
            print_fn(str(exc))
            continue
        print_fn(f"Assistant: {answer}")
        history.append({"role": "user", "content": user_content})
        history.append({"role": "assistant", "content": answer})


if __name__ == "__main__":
    run_cli()
