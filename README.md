# AI Code Assistant — v18 Any Code

This project is a small FastAPI backend with a chat web page. It has a health check, a chat endpoint, a provider that works without an API key, an Ollama provider, and a simple browser interface.

## Start

From the project folder:

```bash
cd ai-code-assistant
python3 -m venv .venv
.venv/bin/python -m pip install -r packages/core-api/requirements.txt
```

## Run the mock backend

The mock provider needs no API key and is used by default:

```bash
cd ai-code-assistant
LLM_PROVIDER=mock .venv/bin/uvicorn app.main:app --app-dir packages/core-api --reload
```

Open `http://127.0.0.1:8000/docs` for the interactive API page.

Open `http://127.0.0.1:8000/` to use the chat web page.
The page streams text from Ollama as it arrives. `/chat` remains available for
non-streaming answers.
Streaming requests send conversation messages to Ollama's `/api/chat`
endpoint with `user` and `assistant` roles.

The chat page can also list files inside this project. Choose **Ask about my code**
and select a file or choose **Auto**. Manual files are limited to 20,000
characters; a notice appears if the file is shortened. Auto uses simple
keywords to rank allowed project files, sends at most three, and keeps the
total at 20,000 characters. The chat shows which files Auto used.
Secret and environment files, Git data, Python virtual environments, pytest
caches, Python cache directories, and `.pyc`/`.pyo` generated files are never
listed or read.

Example chat request:

```bash
curl -X POST http://127.0.0.1:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message":"Write a Python function"}'
```

Example health request:

```bash
curl http://127.0.0.1:8000/health
```

## Use Ollama

Install Ollama and run:

```bash
ollama pull qwen2.5-coder:1.5b
```

Start the backend with Ollama:

```bash
cd ai-code-assistant
LLM_PROVIDER=ollama OLLAMA_MODEL=qwen2.5-coder:1.5b \
  .venv/bin/uvicorn app.main:app --app-dir packages/core-api --reload
```

## Run tests offline

```bash
cd ai-code-assistant
.venv/bin/python -m pytest -q packages/core-api/tests
```
## React page

```bash
cd packages/web
npm install
npm run dev
```

Keep the FastAPI server running on port 8000. Vite proxies API calls to it.

## Terminal version

```bash
PYTHONPATH=packages/core-api LLM_PROVIDER=ollama .venv/bin/python -m app.cli
```

## VS Code extension

Open `vscode-extension` in VS Code, press F5, then run `AI Code Assistant: Ask`.

## Docker

```bash
docker compose up --build
```

Open http://127.0.0.1:8000. Docker uses Ollama on the host computer.

## Client Website Generator (v13)

Open the **Website** tab, enter the business name, type (clinic, shop, salon,
restaurant, gym, boutique, tuition, creator or other), phone/WhatsApp number,
address, services separated by commas, and optional timings. Click
**Generate Demo**. The app creates a mobile-friendly demo page in
`workspace/generated-websites/<business-name>.html` with call and WhatsApp
buttons, services, address, Google Maps link, and a WhatsApp enquiry form.
Every demo shows: “Demo concept — not the official website.”

Check the business name, phone and address before sending a demo to a
customer. If the input details are wrong, the demo will show wrong details.
Generated demos are not committed to Git because `workspace/` is ignored.

## PPT Generator (v14, easy input v15)

Open the **PPT** tab. Easy way: type a **topic**, choose 5, 8 or 10 slides,
and click **Generate Outline with AI**. Ollama writes the slide headings and
points into simple slide boxes (title box + points box, one point per line).
Edit the boxes, use **+ Add Slide** / **Remove slide**, or click
**Fill example**. If AI is offline or replies badly, a ready template outline
is used instead, so it never gets stuck. Then enter a title, subtitle and
optional author.
Choose one of **20 design themes** from the color preview grid, or tick
**Use custom colors** and pick primary, background and text colors. You can
also choose the font (Calibri, Arial, Georgia, Verdana), title size, accent
shape (bar, circle, diagonal or none), and footer text.

The old all-in-one slides box is still available under **Advanced** (first
line is the heading, next lines are bullet points, blank line starts the next
slide), and leaving slides empty still gives a ready 5-slide outline. Click
**Generate PPT** to download a real 16:9 `.pptx` file with a title slide,
content slides and a thank-you slide. Files are saved in
`workspace/generated-ppt/` and are not committed to Git.

The page tabs are now **Chat | Agent | Edit File | Website | PPT | Resume | Tools**.

## Resume Builder (v16)

Open the **Resume** tab. Type your true details: name, role, email, phone
(optional), city, summary, skills, projects, education, internship/experience
and links. **Help me write summary** writes an honest summary from only what
you typed (Ollama if available, ready template otherwise — it never invents
skills). Choose one of 4 designs (Blue Clean, Green Fresh, Dark Simple,
Purple Soft), see the live preview, then click **Generate Resume PDF**.
The PDF is made by built-in code, so no extra library install is needed.
Files are saved in `workspace/generated-resume/` and are not committed to Git.
Interview summary, explain error, project tests, Git save, secret safety and
smart code search live inside the **Tools** tab.


## Fast Generator (v17)

Code generation is faster, with no feature removed:

- Agent mode now uses the Fast model (`qwen2.5-coder:1.5b`) by default.
  Choose **Smart** in the model dropdown only when you want the bigger
  `qwen2.5-coder:7b` model.
- Context window is sized to the prompt (2048-16384) instead of a fixed
  32768, so Ollama reserves far less memory per request.
- `keep_alive` keeps the model loaded for 30 minutes, and the server warms
  the model up in the background at startup, so answers do not wait for a
  model reload.
- Asking the same question again returns the cached answer instantly.
- Chat shows the real speed (tokens/sec) after each answer.
- Shorter system prompt and capped chat history reduce prompt processing.

Optional settings: `OLLAMA_KEEP_ALIVE` (e.g. `5m`), `OLLAMA_NUM_CTX`
(force a context size). Real speed still depends on your laptop hardware.

## Any Code (v18)

Ask for any type of code — Java, Python, JavaScript, HTML/CSS, SQL, C,
C++, and more — in Chat or Agent, for example "I want code for adding two
numbers" or "calculator code venum".

- Chat and Agent system prompts now say: always give complete runnable
  code, never refuse, never say sorry, never say "I cannot". If a detail
  is missing, the assistant makes a simple choice and still gives code.
- If the small local model still answers a code request with a refusal or
  with no code, the app automatically retries once with a stronger
  code-only prompt before showing you anything, so you see code instead
  of "sorry". The retry uses the same model, so the Fast default and all
  v17 speed features (adaptive context, keep-alive, cache, tokens/sec)
  stay as they were.
- Code answers are checked before display, so they arrive in one piece
  instead of streaming word by word. Normal questions still stream.
- All tabs are unchanged: Chat | Agent | Edit File | Website | PPT |
  Resume | Tools.
