<p align="center">
  <img src="assets/logo.png" width="110" alt="Netra AI logo"/>
</p>

<h1 align="center">Netra AI</h1>

<p align="center">
  <b>See beyond.</b> An agentic AI assistant that searches the web with sources,<br/>
  answers from your PDFs with page citations, and sends a team of agents to research for you.
</p>

<p align="center">
  <a href="https://netra-agent.streamlit.app"><img src="https://img.shields.io/badge/▶_Try_it_live-netra--agent.streamlit.app-2563EB?style=for-the-badge" alt="Try it live"/></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/LangGraph-multi--agent-7C3AED?style=flat-square&logo=langchain&logoColor=white"/>
  <img src="https://img.shields.io/badge/Groq-gpt--oss_20b_/_120b-F55036?style=flat-square"/>
  <img src="https://img.shields.io/badge/Streamlit-UI-FF4B4B?style=flat-square&logo=streamlit&logoColor=white"/>
  <img src="https://img.shields.io/badge/Postgres_/_SQLite-memory-336791?style=flat-square&logo=postgresql&logoColor=white"/>
  <img src="https://img.shields.io/badge/MCP-server-111111?style=flat-square"/>
  <img src="https://img.shields.io/badge/LangSmith-tracing-F5C518?style=flat-square"/>
  <a href="https://github.com/Somyabhawsar45/Agentic-Chatbot/actions/workflows/tests.yml"><img src="https://github.com/Somyabhawsar45/Agentic-Chatbot/actions/workflows/tests.yml/badge.svg"/></a>
  <img src="https://img.shields.io/badge/License-MIT-22C55E?style=flat-square"/>
</p>

<p align="center">
  <a href="#-four-modes">Modes</a> ·
  <a href="#-highlights">Highlights</a> ·
  <a href="#-architecture">Architecture</a> ·
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-quality-evals-and-tests">Evals</a> ·
  <a href="#-deploying">Deploy</a>
</p>

<p align="center">
  <img src="assets/screen-deep-research.png" width="900" alt="Deep Research: a planner hands four questions to researcher agents that work in parallel, then a writer and a critic"/>
  <br/><sub>Deep Research: four researcher agents working in parallel, live.</sub>
</p>

---

## ✨ Four modes

| | Mode | What it does |
|---|---|---|
| 💬 | **Chat** | Fast conversation that remembers you across chats. Attach an image and ask about it. |
| 🌐 | **Web Search** | A ReAct agent that searches the live web only when it needs to, and cites every source. |
| 📄 | **Ask Your Docs** | Upload a PDF and ask anything. Answers cite the **page number** and show the exact passages used. |
| 🔬 | **Deep Research** | A planner, parallel researchers, a writer and a critic produce a cited report you can download. |

<table>
  <tr>
    <td width="50%"><img src="assets/screen-home.png" alt="Netra home screen with the four modes and starter prompts"/></td>
    <td width="50%"><img src="assets/screen-web-search.png" alt="A Web Search answer with cited sources and the agent trace"/></td>
  </tr>
  <tr>
    <td align="center"><sub>Home: four modes, starter prompts, voice and image input</sub></td>
    <td align="center"><sub>Web Search: cited answer, source chips and a live agent trace</sub></td>
  </tr>
</table>

**No sign-up needed:** one click on *Try it now* starts a guest session with a free message allowance.

## 🚀 Highlights

### 🧠 Agents that remember
- **Real LangGraph memory.** Every conversation is a checkpointed `thread_id` (Postgres or SQLite). Only the new message is sent; LangGraph restores the full history, tool calls included, and trims it to fit the context window.
- **Long-term memory across chats.** The agent calls a `save_memory` tool when you share lasting facts ("my name is Somya", "I prefer short answers") and recalls them in every conversation. See or delete them in the 🧠 Memory panel.
- **Loop guard.** At most 2 tool rounds per question, then the model must answer (`tool_choice="none"`).

### 🔬 A research team, not a single prompt
- A **planner** splits the topic into sub-questions.
- **Parallel researcher agents** (LangGraph `Send` API) search and take notes at the same time.
- A **writer** drafts a cited report and a **critic** reviews it, with one revision loop. Writer and critic use the larger `gpt-oss-120b`.
- The graph has a **human-in-the-loop checkpoint** (`interrupt`) after planning. The web app resumes it automatically so research starts at once.
- Runs continue **in the background**, so you can switch chats. Reports download as Markdown.

### 📄 RAG you can check
- FAISS with **local MiniLM embeddings** (ONNX via FastEmbed). No embedding API and no quota.
- Answers cite **page numbers**, and a "From your PDF" box shows the exact passages.
- Table-of-contents and index lines are filtered out so they can't crowd out real passages.
- Whole-document questions ("summarize it") also read the opening and closing passages. Follow-ups are rewritten into standalone queries.

### 🎨 A product, not a notebook
- A black and electric-blue design, message cards, grouped and searchable history with rename, and chat export.
- 🎙 **Voice input** transcribed with Whisper, and 🖼 **image understanding** in Chat.
- 🔗 **Share an answer** as a public read-only link (never the rest of the chat), removable any time.
- 👍 **Feedback** on any answer, attached to the exact LangSmith run.

### 🔐 Safe to put on the internet
- **Accounts:** bcrypt passwords, private per-user history, and optional **Continue with Google** (OpenID Connect).
- **Keep me signed in** for 30 days: a random token in a cookie, with only its hash stored.
- **Guest sessions** with their own allowance. Guest data is deleted after 2 days.
- **Abuse limits:** daily message caps, per-network limits on guests and sign-ups, lockout after repeated wrong passwords, and a global daily cap.
- **Rate-limit fallback:** on a rate limit the app switches to a backup key or a fallback model instead of failing.
- **Persistent cloud storage:** users, chats, agent memory and PDF indexes live in Postgres (Supabase), so nothing resets on restart.

### 🛠 Built like production software
- 📏 An **evaluation harness** of 31 golden questions that fails CI if answer quality drops ([details](#-quality-evals-and-tests)).
- 🧪 **230+ offline tests** (fake LLM, temporary database) on every push.
- 📈 **LangSmith tracing** of every graph run, labelled by feature, user and conversation.
- 🔌 An **MCP server** that exposes PDF search, web search and memory to Claude Desktop, Claude Code or any MCP client.
- 🌐 A **REST API** (FastAPI) that powers course Q&A in Scholr, an e-learning app.

## 🏗 Architecture

![Netra AI architecture](assets/architecture.png)

<details>
<summary><b>The four LangGraph graphs</b></summary>

```
Chat:           START → agent ⇄ tools (save_memory) → END                     [checkpointer = memory]
Web Search:     START → agent ⇄ tools (tavily_search, save_memory) → END      [checkpointer = memory]
Ask Your Docs:  START → pdf_rag (retrieve + whole-document passages → answer with page citations) → END
Deep Research:  START → planner → human_review (interrupt) ─Send×N→ researcher (parallel) → writer ⇄ critic → finalize → END
```
</details>

| Layer | Tech |
|-------|------|
| Agents | LangGraph, LangChain |
| LLM | Groq: `gpt-oss-20b` ("Fast") and `gpt-oss-120b` ("Smart"), each the other's fallback |
| Web search | Tavily |
| Embeddings | all-MiniLM-L6-v2 run locally with ONNX via FastEmbed (~0.3 GB peak) |
| Vector store | FAISS, serialized into the database per conversation |
| Memory | LangGraph checkpointer (PostgresSaver / SqliteSaver) |
| Database | Postgres (Supabase) or SQLite |
| Voice | Whisper (`whisper-large-v3-turbo`) on Groq |
| Observability | LangSmith |
| Frontend | Streamlit |
| Tests / CI | pytest, GitHub Actions |

## ⚡ Quick start

```bash
git clone https://github.com/Somyabhawsar45/Agentic-Chatbot
cd Agentic-Chatbot
pip install -r requirements.txt
```

Create a `.env` file with your two keys:

```env
GROQ_API_KEY=your_key
TAVILY_API_KEY=your_key
```

```bash
streamlit run app.py
```

<details>
<summary><b>All optional settings</b></summary>

```env
EMBEDDINGS_PROVIDER=fastembed                # fastembed (local, default) | huggingface (hosted API, needs credits)
HUGGINGFACEHUB_API_TOKEN=your_token          # only if EMBEDDINGS_PROVIDER=huggingface
MAX_PDF_CHUNKS=500                           # refuse PDFs larger than this many passages (protects the RAM)
DATABASE_URL=postgresql://...                # empty = local SQLite file
DAILY_MESSAGE_LIMIT=30                       # per user/day on the built-in key
GUEST_MESSAGE_LIMIT=10                       # messages per guest ("Try it now, no sign-up")
GLOBAL_DAILY_LIMIT=600                       # messages/day for everyone together on the built-in key (0 = no cap)
MAX_BACKGROUND_RUNS=3                        # Deep Research runs at once; the rest wait in line
RESEARCH_DAILY_LIMIT=3                       # Deep Research runs/day per account (guests: GUEST_RESEARCH_LIMIT=1)
GUESTS_PER_IP_PER_DAY=10                     # new guest sessions per network per day (GUESTS_PER_DAY=300 in total)
SIGNUPS_PER_IP_PER_HOUR=10                   # new accounts per network per hour (SIGNUPS_PER_DAY=150 in total)
LOGIN_ATTEMPTS=5                             # wrong passwords before a username is locked for 15 minutes
DB_POOL_SIZE=10                              # Postgres connections (stay under your pooler's limit)
NETRA_API_KEY=...                            # REST API only: required X-API-Key header
GROQ_API_KEYS=key2,key3                      # extra keys, tried if one is rate-limited or rejected
TAVILY_API_KEYS=tvly-2,tvly-3                # extra search keys, tried when one runs out of credits
GROQ_FALLBACK_MODELS=openai/gpt-oss-120b     # models to fall back to on rate limits
RESEARCH_WRITER_MODEL=openai/gpt-oss-120b    # model for the Deep Research writer and critic
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=your_langsmith_key
LANGSMITH_PROJECT=netra-ai
```
</details>

## 📏 Quality: evals and tests

### Evaluation harness
31 golden questions (26 answerable, 5 deliberately *not* in the document) run through the app's real PDF-RAG pipeline on a small fictional annual report. Scoring is deterministic (temperature 0), so results are reproducible. The **RAG evaluation** workflow runs it on GitHub and fails the build if a metric drops below `evals/thresholds.json`.

**Baseline** (`gpt-oss-20b`, local MiniLM embeddings, top-4 retrieval):

| Retrieval hit | Top-1 | MRR | Answer accuracy | Citation | Abstention | Faithfulness | Avg latency | Avg tokens |
|---|---|---|---|---|---|---|---|---|
| 100% | 92% | 0.96 | 100% | 100% | 100% | 100% | 3.7 s | ~735 |

The sample report is small (7 pages) and each question has one clear answer, so these scores sit near the ceiling. The set is a regression guard; harder documents are the next step.

<details>
<summary><b>Run it, and what each metric means</b></summary>

```bash
python -m evals.run                   # full run (needs GROQ_API_KEY)
python -m evals.run --judge           # also score faithfulness with an LLM judge
python -m evals.run --retrieval-only  # retrieval only, no LLM calls
python -m evals.run --model openai/gpt-oss-120b --limit 10
```

The report is written to `evals/results/latest.md` (and `latest.json`). The run exits with code 1 if a metric falls below its threshold.

| Metric | What it measures |
|---|---|
| Retrieval hit rate / top-1 / MRR | whether the right page is retrieved, first, and how high it ranks |
| Answer accuracy | the answer contains every expected fact (numbers matched whole, currency and commas ignored) |
| Citation rate | the answer cites the right page, e.g. `(p. 4)` |
| Abstention rate | on questions the document can't answer, the model says so instead of inventing a number |
| Faithfulness | (with `--judge`) every claim is supported by the retrieved text |

`tests/test_evals.py` checks the scoring logic and that every golden fact really is on its page.
</details>

### Tests
```bash
pip install -r requirements-dev.txt
pytest -q
```
No API keys needed: the tests use a fake LLM and a temporary database. They cover memory, tool routing, the loop guard, the multi-agent graph, storage, auth and abuse limits.

## 🔌 MCP server and REST API

<details>
<summary><b>MCP server: Netra's tools for Claude Desktop, Claude Code or any MCP client</b></summary>

```bash
pip install -r requirements-mcp.txt
python -m mcp_server.make_sample      # demo PDF -> ~/netra-docs
python -m mcp_server                  # stdio: for Claude Desktop / Claude Code
```
Tools: `list_documents`, `search_document`, `read_page`, `index_document`, `web_search`, `save_memory`, `recall_memories`, `forget_memory`.
It is input-validated (no file access outside one documents folder), local-first, and tested through a real MCP client.
Client setup and security notes: [`mcp_server/README.md`](mcp_server/README.md).
</details>

<details>
<summary><b>REST API: course Q&A for Scholr</b></summary>

```bash
uvicorn src.langgraphagenticai.api.main:app --reload
```
`POST /api/v1/index-course` (replace a course's index) and `POST /api/v1/course-doubt` (answer only from that course), plus a public `/health`. Interactive docs at `http://localhost:8000/docs`.

**Security**
- **API key:** every `/api/v1` call needs `X-API-Key`, compared in constant time. With no key configured the API refuses everything (fails closed).
- **No IDOR:** course ids must be 24-hex MongoDB ObjectIds and retrieval reads only the course index table, so a guessable conversation number can never reach a user's private PDF chat. An earlier version allowed this; tests cover it now.
- **Small surface:** unused endpoints were removed, and there is no CORS middleware since only Scholr's server calls the API.
- **Rate limits:** per caller per minute (`NETRA_API_DOUBTS_PER_MIN`, default 60; `NETRA_API_INDEX_PER_MIN`, default 20). Over the limit is a 429.
- **Prompt injection:** course text is fenced as data and the model is told to ignore instructions inside it.
- **Failures:** if the model provider is down the API returns a clean 503, never a stack trace.
</details>

## 📁 Project structure

<details>
<summary><b>Show the tree</b></summary>

```
app.py                          # Streamlit entry point + login / sign-up
src/langgraphagenticai/
├── main.py                     # picks the mode, builds and caches the graph, daily limit
├── settings.py                 # .env / Streamlit secrets → environment
├── graph/graph_builder.py      # one LangGraph per mode
├── nodes/                      # Chat / Web Search agent, Deep Research team, PDF RAG, loop guard
├── tools/                      # tavily_search, search_pdf, save_memory
├── memory/checkpointer.py      # PostgresSaver / SqliteSaver
├── rag/pdf_rag_utils.py        # PDF → page-aware chunks → FAISS (stored in the DB)
├── database/db_utils.py        # users, conversations, messages, memories, feedback
├── api/                        # FastAPI service
└── ui/streamlitui/             # sidebar, chat rendering, theme
evals/                          # evaluation harness: golden questions, scoring, runner, report
mcp_server/                     # MCP server: PDF search, web search, memory as tools
tests/                          # offline pytest suite
```
</details>

## ☁ Deploying

### Streamlit Community Cloud (free, runs the live demo)
1. Deploy the repo from [share.streamlit.io](https://share.streamlit.io) with `app.py` as the entry point.
2. Put your keys in **App settings → Secrets** (TOML, e.g. `GROQ_API_KEY = "..."`).
3. **Persistent database (free, Supabase):** create a project at supabase.com → **Connect** → copy the **Session pooler** connection string → set it as `DATABASE_URL` (replace `[YOUR-PASSWORD]`). Tables are created on first start.

<details>
<summary><b>Continue with Google (optional)</b></summary>

1. In [Google Cloud Console](https://console.cloud.google.com) create a project → **APIs & Services → OAuth consent screen** (External, add your email as a test user).
2. **Credentials → Create credentials → OAuth client ID** → *Web application*. Add the redirect URI `https://<your-app>.streamlit.app/oauth2callback` (and `http://localhost:8501/oauth2callback` for local runs).
3. Add to the app's secrets (locally: `.streamlit/secrets.toml`, which is git-ignored):
```toml
[auth]
redirect_uri = "https://<your-app>.streamlit.app/oauth2callback"
cookie_secret = "a long random string"
client_id = "....apps.googleusercontent.com"
client_secret = "..."
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
```
A Google account signs into the Netra account with the same email, or a new account is created for it.
</details>

<details>
<summary><b>Keep the app awake (Streamlit sleeps apps after 12 h without visitors)</b></summary>

The **Keep the app awake** workflow opens the app in a real browser, clicks "Yes, get this app back up!" if it was asleep, and fails (GitHub emails you) if Netra doesn't load. Set the repo variable `APP_URL` to your app's address.

GitHub runs scheduled jobs late when it is busy, so for a reliable timer also trigger it from **cron-job.org** (free):
1. GitHub → Settings → Developer settings → **Fine-grained tokens** → new token, only this repository, permission **Actions: Read and write**.
2. cron-job.org → **Create cronjob**: URL `https://api.github.com/repos/<user>/<repo>/actions/workflows/keep-alive.yml/dispatches`, schedule **every 2 hours**, **Advanced** → method **POST**, headers `Authorization: Bearer <token>` and `Accept: application/vnd.github+json`, body `{"ref":"main"}`.
3. Run it once: a new "Keep the app awake" run should appear in the Actions tab.
</details>

**LangSmith:** create an API key at smith.langchain.com and set `LANGSMITH_TRACING = "true"`, `LANGSMITH_API_KEY` and `LANGSMITH_PROJECT`.

### Docker (any host)
The repo ships a `Dockerfile` (Python 3.12, port 7860, PDF model baked into the image):
```bash
docker build -t netra . && docker run -p 7860:7860 --env-file .env netra
```

<details>
<summary><b>Hugging Face Spaces (needs a paid Hugging Face plan)</b></summary>

Hugging Face now requires a paid plan (PRO for personal accounts) to create Docker Spaces. If you have one, the **Deploy to Hugging Face Space** workflow copies every push to your Space:
1. On huggingface.co: **New Space** → SDK **Docker** → blank template.
2. In the Space: **Settings → Variables and secrets** → add your keys as **secrets** (`GROQ_API_KEY`, `TAVILY_API_KEY`, `DATABASE_URL`, ...).
3. Create a Hugging Face access token with **write** permission.
4. In this GitHub repo: **Settings → Secrets and variables → Actions** → secret `HF_TOKEN` (the token), variables `HF_SPACE` (e.g. `yourname/netra-ai`) and `APP_URL` (e.g. `https://yourname-netra-ai.hf.space`).
5. Push to `main`. The Space builds in a few minutes.

Share the direct `https://<user>-<space>.hf.space` address: inside the huggingface.co page the app runs in a frame, where browsers block the "Keep me signed in" cookie.
</details>

## 📄 License
MIT: free to use, modify and distribute.

<p align="center"><sub>Built by <a href="https://github.com/Somyabhawsar45">Somya</a> with LangGraph · If Netra helped you, a ⭐ means a lot.</sub></p>
