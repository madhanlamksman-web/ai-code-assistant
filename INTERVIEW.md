# AI Code Assistant — Interview Summary

## One-minute explanation
I built a local, free AI code assistant using FastAPI and Ollama. It runs on my laptop, so my code stays private and I do not need a paid API key. It has chat with memory, smart code search with file and line numbers, safe file editing with diff approval and undo, agent mode that creates files only inside a workspace folder, a terminal version, a VS Code extension, and a React page. I added run-tests, secret safety, Git status/save, model choice, chat history, and explain-error features, a Client Website Generator that creates mobile demo websites for clinics, shops, salons and other small businesses, and a PPT Generator with 20 design themes, custom colors and an easy AI outline (type a topic, AI fills simple slide boxes) that creates downloadable PowerPoint files. The project has automated tests and is available on GitHub.

## Technology
- Python and FastAPI for the backend API
- Ollama with Qwen2.5-Coder 1.5B for fast chat and 7B for smarter answers/agent work
- HTML, CSS, and JavaScript for the simple web page
- React and Vite for the modern web page
- Pytest for automated tests
- Git and GitHub for version control
- Docker files for container setup

## Main features
1. Streaming chat with saved history and Fast/Smart model choice
2. Ask about one file or use Auto smart code search
3. Smart search shows exact file, line range, and code snippet
4. Safe edit: AI suggests a diff; user approves, rejects, or undoes
5. Agent mode creates checked files only inside `workspace/`
6. Sandboxed preview for generated HTML pages
7. Run tests button, secret safety check, Git status/save
8. Explain error and fix in simple English
9. Terminal CLI and VS Code extension
10. Client Website Generator with call/WhatsApp buttons, services, address, timings and sandboxed preview
11. PPT Generator: 20 themes, custom colors, fonts, accent shapes, downloadable .pptx
12. Easy PPT Input: topic + AI outline into editable slide boxes, template fallback if AI fails

## Safety
- The app does not read `.env`, `.git`, or `.venv`
- Agent mode cannot write outside `workspace/` and cannot run commands
- Secret check reports only file, line, and type, never the secret value
- Git save is blocked when a secret is found
- Generated HTML preview is sandboxed

## Testing
- Automated tests cover chat, file safety, smart search, preview, CLI, model choice, run tests, secret check, Git save, and explain-error UI, and client website generation.
- Current result: 51 tests passed in v15, including website and PPT generation, AI outline structure/fallback, structured slide boxes, 20-theme validation, custom color/font generation, invalid hex rejection, HTML escaping, and path-traversal blocking.

## Future improvements
- Better semantic search with embeddings
- Multiple saved chat sessions
- More programming-language support
- User login and rate limits if hosted online
