<p align="center">
  <img src="assets/logo.png" width="100" alt="Netra AI logo"/>
</p>

<h1 align="center">Netra AI</h1>

<p align="center">
  <b>See beyond.</b> An agentic AI assistant that searches the web with sources,<br/>
  answers from your PDFs with page citations, and sends a team of agents to research for you.
</p>

<p align="center">
  <a href="https://netra-agent.streamlit.app"><img src="https://img.shields.io/badge/▶_Try_it_live-netra--agent.streamlit.app-2563EB?style=for-the-badge" alt="Try it live"/></a>
  <br/><sub>No sign-up needed: click <i>Try it now</i>.</sub>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/LangGraph-multi--agent-7C3AED?style=flat-square&logo=langchain&logoColor=white"/>
  <img src="https://img.shields.io/badge/Groq-gpt--oss-F55036?style=flat-square"/>
  <img src="https://img.shields.io/badge/Streamlit-UI-FF4B4B?style=flat-square&logo=streamlit&logoColor=white"/>
  <img src="https://img.shields.io/badge/Postgres-memory-336791?style=flat-square&logo=postgresql&logoColor=white"/>
  <img src="https://img.shields.io/badge/MCP-server-111111?style=flat-square"/>
  <a href="https://github.com/Somyabhawsar45/Agentic-Chatbot/actions/workflows/tests.yml"><img src="https://github.com/Somyabhawsar45/Agentic-Chatbot/actions/workflows/tests.yml/badge.svg"/></a>
  <img src="https://img.shields.io/badge/License-MIT-22C55E?style=flat-square"/>
</p>

## ✨ Four modes

| | Mode | What it does |
|---|---|---|
| 💬 | **Chat** | Fast conversation that remembers you across chats. Reads images too. |
| 🌐 | **Web Search** | An agent that searches the live web when it needs to and cites every source. |
| 📄 | **Ask Your Docs** | Ask a PDF anything. Answers cite the **page number** and show the exact passages. |
| 🔬 | **Deep Research** | A planner, parallel researchers, a writer and a critic produce a cited report. |

## 🚀 Highlights

- 🧠 **Real memory:** LangGraph checkpoints every chat in Postgres, and a `save_memory` tool remembers facts about you across chats.
- 🔬 **Multi-agent research:** parallel researcher agents (LangGraph `Send`), a writer, a critic review loop, and a human-in-the-loop checkpoint. Runs keep going in the background.
- 📄 **RAG you can check:** FAISS with local embeddings (no API), page citations and the exact source passages.
- 🎙 **Voice and images:** speak your question (Whisper) or attach a picture.
- 🔐 **Safe to put online:** accounts with Google sign-in, guest sessions, abuse limits, and automatic fallback on rate limits.
- 📏 **Measured quality:** a 31-question eval harness and 230+ offline tests run in CI on every push.
- 🔌 **Beyond the app:** an MCP server for Claude Desktop / Claude Code, a REST API, and LangSmith tracing.

## 🏗 Architecture

![Netra AI architecture](assets/architecture.png)

**Stack:** LangGraph · LangChain · Groq (`gpt-oss-20b` / `120b`) · Tavily · FAISS + FastEmbed · Postgres (Supabase) / SQLite · Streamlit · FastAPI · LangSmith · pytest + GitHub Actions

## ⚡ Quick start

```bash
git clone https://github.com/Somyabhawsar45/Agentic-Chatbot
cd Agentic-Chatbot
pip install -r requirements.txt
```

Add a `.env` file with `GROQ_API_KEY=...` and `TAVILY_API_KEY=...`, then:

```bash
streamlit run app.py
```

Run the tests (no keys needed): `pip install -r requirements-dev.txt && pytest -q`

<details>
<summary><b>Optional settings</b></summary>

```env
DATABASE_URL=postgresql://...                # empty = local SQLite file
DAILY_MESSAGE_LIMIT=30                       # per user/day on the built-in key
GUEST_MESSAGE_LIMIT=10                       # messages per guest
GLOBAL_DAILY_LIMIT=600                       # messages/day for everyone together (0 = no cap)
RESEARCH_DAILY_LIMIT=3                       # Deep Research runs/day per account (guests: GUEST_RESEARCH_LIMIT=1)
MAX_BACKGROUND_RUNS=3                        # Deep Research runs at once; the rest wait in line
GUESTS_PER_IP_PER_DAY=10                     # new guest sessions per network per day
SIGNUPS_PER_IP_PER_HOUR=10                   # new accounts per network per hour
LOGIN_ATTEMPTS=5                             # wrong passwords before a 15-minute lock
MAX_PDF_CHUNKS=500                           # refuse PDFs larger than this many passages
GROQ_API_KEYS=key2,key3                      # extra keys, tried on rate limits
TAVILY_API_KEYS=tvly-2,tvly-3                # extra search keys
GROQ_FALLBACK_MODELS=openai/gpt-oss-120b     # models to fall back to on rate limits
RESEARCH_WRITER_MODEL=openai/gpt-oss-120b    # Deep Research writer and critic
NETRA_API_KEY=...                            # REST API: required X-API-Key header
LANGSMITH_TRACING=true
LANGSMITH_API_KEY=...
LANGSMITH_PROJECT=netra-ai
```
</details>

<details>
<summary><b>Evaluation harness</b></summary>

31 golden questions (26 answerable, 5 deliberately not in the document) run through the real PDF-RAG pipeline. Scoring is deterministic and the CI build fails if a metric drops below `evals/thresholds.json`.

| Retrieval hit | Top-1 | MRR | Accuracy | Citation | Abstention | Faithfulness | Latency |
|---|---|---|---|---|---|---|---|
| 100% | 92% | 0.96 | 100% | 100% | 100% | 100% | 3.7 s |

```bash
python -m evals.run            # full run (needs GROQ_API_KEY); add --judge for LLM-judged faithfulness
```
The sample report is small, so scores sit near the ceiling; the set is a regression guard.
</details>

<details>
<summary><b>MCP server and REST API</b></summary>

**MCP server:** PDF search, web search and memory as tools for any MCP client.
```bash
pip install -r requirements-mcp.txt
python -m mcp_server
```
Setup and security notes: [`mcp_server/README.md`](mcp_server/README.md).

**REST API** (course Q&A for Scholr): `uvicorn src.langgraphagenticai.api.main:app`. API-key protected (fails closed), per-caller rate limits, IDOR-safe course ids, prompt-injection fencing, and clean 503s instead of stack traces. Docs at `/docs`.
</details>

<details>
<summary><b>Deploying</b></summary>

**Streamlit Community Cloud (free, runs the live demo):** deploy `app.py` from [share.streamlit.io](https://share.streamlit.io) and put your keys in **App settings → Secrets**. For a free persistent database, set `DATABASE_URL` to a Supabase **Session pooler** connection string; tables are created on first start.

**Continue with Google (optional):** create an OAuth client ID (*Web application*) in Google Cloud Console with redirect URI `https://<your-app>.streamlit.app/oauth2callback`, then add to the secrets:
```toml
[auth]
redirect_uri = "https://<your-app>.streamlit.app/oauth2callback"
cookie_secret = "a long random string"
client_id = "....apps.googleusercontent.com"
client_secret = "..."
server_metadata_url = "https://accounts.google.com/.well-known/openid-configuration"
```

**Keep it awake:** the **Keep the app awake** workflow wakes the app if Streamlit put it to sleep. Set the repo variable `APP_URL`, and for a reliable timer trigger the workflow every 2 hours from cron-job.org.

**Docker:** `docker build -t netra . && docker run -p 7860:7860 --env-file .env netra`. The **Deploy to Hugging Face Space** workflow can push it to a Docker Space, which needs a paid Hugging Face plan.
</details>

## 📄 License
MIT

<p align="center"><sub>If Netra helped you, a ⭐ means a lot.</sub></p>
