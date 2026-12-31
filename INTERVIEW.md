# AI Code Assistant (Java) — Interview Explanation

## One-minute explanation (simple English)

"My project is an AI Code Assistant. It is built with Java, Spring Boot,
and Ollama. Ollama runs an AI model called qwen2.5-coder on my own laptop,
so it is free and works without internet.

The user asks for code in simple English, and the assistant gives complete
runnable Java code by default — only Java, unless the user names another
language. It never refuses. If the small model says sorry or answers in
Python, my program retries once automatically.

It has seven tabs: Chat, Agent, Edit File, Website, PPT, Resume, and Tools.
Agent mode creates files, but only inside a safe workspace folder, so it
cannot touch other files. Edit File shows a diff, and the user must approve
before saving. Website tab creates demo websites for local businesses.
PPT tab creates real PowerPoint files, and Resume tab creates PDF resumes.
Tools tab can run tests, save to Git after a secret check, and explain errors.

I built this project to learn Java, Spring Boot REST APIs, and how to connect
an AI model safely in a real application."

## Technology

- Java 21, Spring Boot (REST API + static page), Maven
- Ollama local HTTP API, qwen2.5-coder 1.5b / 7b
- HTML, CSS, JavaScript frontend (no build step)
- Apache POI for PPTX, OpenPDF for resume PDF, JUnit for tests

## Safety points to say

- Agent writes only inside `workspace/`; `../` and absolute paths are blocked.
- Secret files like `.env` are blocked; secret scan reports file and line
  only, never the value.
- Tools run fixed commands only, no user-typed shell commands.
- Git save is blocked if a likely secret is found.

## Honest limits

- Runs locally only, because the model is on my laptop.
- Small model can make mistakes, so we always test the generated code.
