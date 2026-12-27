# Architecture

- `packages/core-api/app/main.py`: FastAPI API, chat streaming, project-file search, safe file editing, agent workspace creation, sandboxed HTML preview, the v13 Client Website Generator, the v14 PPT Generator (python-pptx, 20 themes, custom colors/fonts/shapes), and v15 Easy PPT Input (`POST /ppt/outline` AI outline with JSON/line parsing and template fallback, structured slide boxes).
- `packages/core-api/app/providers.py`: mock and Ollama providers. No cloud API key is required.
- `packages/core-api/app/cli.py`: terminal chat with `/new`, `/file`, and `/quit`.
- `packages/core-api/static/index.html`: built-in Chat / Agent / Edit File / Website / PPT / Tools page.
- `packages/web`: React + Vite page using the same API through a local proxy.
- `vscode-extension`: VS Code Ask command using selected code and the local API.

Safety rules: agent files are written only inside a new `workspace/<id>/` folder; the agent does not run commands; `.env`, `.git`, and `.venv` are never read or listed; file edits need Approve and can be undone; generated HTML preview is sandboxed; client demo websites are written only inside `workspace/generated-websites/`, user input is HTML-escaped, phone numbers are validated, and preview routes block path traversal; presentations are written only inside `workspace/generated-ppt/`, theme/font/shape/hex colors are validated server-side, and download routes block path traversal.
