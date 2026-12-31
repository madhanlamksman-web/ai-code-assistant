# AI Code Assistant — Java Version (v2)

A local, free AI coding assistant built with **Java 21 + Spring Boot + Ollama**.
It runs on your own laptop. No API key, no cloud cost. The AI model is
`qwen2.5-coder` running inside Ollama on your machine.

This is the Java version of Madhan's AI Code Assistant, made for learning
Java and for interviews. Same idea as the earlier Python version, written
fresh in Java.

## Tools used

- **Java 21** — main language
- **Spring Boot** — web server and REST API
- **Maven** — build tool (`pom.xml`)
- **Ollama** — runs the AI model locally (`qwen2.5-coder:1.5b` fast,
  `qwen2.5-coder:7b` smart)
- **HTML / CSS / JavaScript** — the page you see (no build step)
- **Apache POI** — creates real `.pptx` files
- **OpenPDF** — creates resume PDF files
- **JUnit** — tests

## Before you run: install Ollama and the model

1. Install Ollama from https://ollama.com
2. Download the fast model:

```bash
ollama pull qwen2.5-coder:1.5b
```

3. Optional smart model (bigger, slower):

```bash
ollama pull qwen2.5-coder:7b
```

Website, PPT template, Resume PDF and Tools work even if Ollama is off.
Chat, Agent, Edit File and Explain Error need Ollama running. If Ollama is
off, the app shows a clear message; it does not crash.

## Run on Windows / WSL Ubuntu

Open the project folder in VS Code. In the **Ubuntu (WSL) terminal**:

```bash
cd ai-code-assistant-java
./mvnw spring-boot:run
```

First run downloads libraries from Maven Central, so it needs internet once.
After that it works offline (except Ollama is local anyway).

Then open in Chrome:

```
http://127.0.0.1:8080/
```

Stop the server with `Ctrl+C` in the terminal.

Alternative: build a jar and run it:

```bash
./mvnw clean package
java -jar target/ai-code-assistant-java-1.0.0.jar
```

On Windows PowerShell use `.\mvnw.cmd spring-boot:run` instead of `./mvnw`.

## Tabs

- **Chat** — Gives **Java code by default, only Java**. If you do not name
  a language, you always get complete runnable Java code (public class +
  main method), never Python. Another language is given only if you ask
  for it by name, for example "Python code". The assistant never refuses.
  If the small model still answers "sorry", gives no code, or answers in
  Python/another language, the app retries once automatically with a
  stronger Java-only prompt. Choose Fast (1.5b) or Smart (7b) model.
  Agent and Edit File follow the same Java-by-default rule; the Website
  tab still makes HTML demo pages, as before.
- **Agent** — Give a task, AI creates files. Files are written only inside
  the safe `workspace/agent-...` folder. Path tricks (`../`), absolute
  paths and secret files (`.env`, keys) are blocked and reported as skipped.
  HTML files get a sandboxed preview.
- **Edit File** — Pick a workspace file, give an instruction, see a line
  diff (`+` new, `-` removed), then Approve, Reject, or Undo after saving.
- **Website** — Fill business name, type, phone, address, services and
  timings. It generates a mobile demo page in `workspace/generated-websites/`
  with a "Demo concept — not the official website" banner, Call and WhatsApp
  buttons. User input is escaped; phone must be a correct 10-digit number.
- **PPT** — Type a topic, generate an outline with AI (ready template if AI
  is offline, clearly marked), choose a theme, download a real 16:9 `.pptx`.
- **Resume** — Type your true details, get an honest summary help (it never
  invents skills), choose 1 of 4 designs, download a PDF.
- **Tools** — Run Tests (fixed `mvn test` only), Git Status, Git Save
  (secret check before commit; blocked if likely secrets are found),
  Explain Error, and Secret Safety Check (reports file/line/type only,
  never secret values).

## Safety rules

- Agent and Edit write **only** inside `workspace/`.
- No arbitrary shell commands: Tools buttons run fixed commands only.
- No secrets in code. `.env` and `workspace/` are git-ignored.
- Input size limits on every form.

## Settings (optional environment variables)

See `.env.example`. Defaults: Ollama at `http://localhost:11434`,
fast model `qwen2.5-coder:1.5b`, smart model `qwen2.5-coder:7b`,
port `8080`, workspace folder `workspace`.

## Run tests

```bash
./mvnw test
```

## Honest limits

- Local only: it runs on your laptop, not as a public website, because
  Ollama and the model live on your machine.
- Model quality: the 1.5b model is small and fast but makes mistakes.
  Always run and check AI code. The 7b model is smarter but slower.
- First Maven run needs internet to download Spring Boot, POI and OpenPDF.
- Simplified vs the Python version: no streaming word-by-word answers,
  no chat history saving, no VS Code extension, no smart code search,
  4 PPT themes instead of 20, resume designs change accent colour only.
