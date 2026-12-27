# Architecture

- `packages/core-api/app/main.py`: FastAPI API, chat streaming, project-file search, safe file editing, agent workspace creation, and sandboxed HTML preview.
- `packages/core-api/app/providers.py`: mock and Ollama providers. No cloud API key is required.
- `packages/core-api/app/cli.py`: terminal chat with `/new`, `/file`, and `/quit`.
- `packages/core-api/static/index.html`: built-in Chat / Agent / Edit file page.
- `packages/web`: React + Vite page using the same API through a local proxy.
- `vscode-extension`: VS Code Ask command using selected code and the local API.

Safety rules: agent files are written only inside a new `workspace/<id>/` folder; the agent does not run commands; `.env`, `.git`, and `.venv` are never read or listed; file edits need Approve and can be undone; generated HTML preview is sandboxed.
