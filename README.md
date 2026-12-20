# RONI AI Agent — LangGraph Multi-Agent App

A supervisor agent that understands Bangla and English requests and routes them to specialist sub-agents — one for web research, one for data tasks (calculation, Excel files, remembering user info) — served by FastAPI with a streaming chat UI.

## How it works

```
User (Bangla / English)
        │
  Supervisor agent (LangGraph ReAct, Groq openai/gpt-oss-120b)
        ├── research_expert → Research sub-agent → DuckDuckGo web search
        └── data_expert     → Data sub-agent     → calculator (whitelisted arithmetic)
                                                   create_excel (JSON → .xlsx in outputs/)
                                                   save/get user info (memory store)
  Conversation state: LangGraph AsyncSqliteSaver checkpointer (checkpoints.db)
  User info: LangGraph InMemoryStore (per user_id)
```

Multi-step requests chain agents: e.g. "AI চাকরির খবর খুঁজে Excel বানাও" (find AI job news and make an Excel file) → research first, then the data agent builds the spreadsheet, downloadable from the UI.

## Features

- Supervisor + sub-agents-as-tools architecture (LangGraph `create_react_agent`)
- Tools: DuckDuckGo web search (results truncated to 3000 chars), safe calculator (character whitelist, no arbitrary code), Excel generation from JSON via pandas/openpyxl with timestamped filenames, per-user info save/recall
- Persistent conversation threads per `session_id` (SQLite checkpointer), optional thread reset
- SSE streaming endpoint (`POST /chat/stream`) emitting step events (which expert/tool is running) then the final reply; the bundled Bangla chat UI (`GET /ui`) shows steps live and adds a download button when an Excel file is created
- Retry wrapper around the Groq model (tenacity, exponential backoff) for tool-call JSON errors
- Status endpoint (`GET /`) reporting model, architecture, memory backend and endpoints (never the API key itself — only whether one is loaded)

## Tech stack

| Layer | Technology |
|---|---|
| Agents | LangGraph (prebuilt ReAct), LangChain tools |
| LLM | Groq `openai/gpt-oss-120b` via `langchain-groq`, temperature 0 |
| API | FastAPI, uvicorn, SSE streaming |
| Memory | AsyncSqliteSaver checkpointer (`checkpoints.db`), InMemoryStore |
| Data | pandas, openpyxl |
| Search | DuckDuckGo (`langchain-community` DuckDuckGoSearchRun) |
| UI | Single static HTML page (`static/index.html`, Bangla) |
| Deployment | Render blueprint (`render.yaml`, free Python web service) |

Dependencies are fully pinned in `requirements.txt` (76 packages, `pip freeze` style).

## Quick start (local)

```bash
git clone https://github.com/ronimahabub2021/ai-agent-app.git
cd ai-agent-app
python -m venv venv
# Windows: venv\Scripts\activate   |   macOS/Linux: source venv/bin/activate
pip install -r requirements.txt
# create .env with your Groq key (see below), then:
uvicorn main:app --reload --port 8000
```
Open the chat UI at http://localhost:8000/ui · API docs at http://localhost:8000/docs

### Environment variables (`.env`, names only)

```env
GROQ_API_KEY=   # required — Groq API key
```

### API

| Endpoint | Purpose |
|---|---|
| `GET /` | status: model, architecture, memory, endpoint list |
| `GET /ui` | Bangla chat UI (streaming) |
| `POST /chat` | `{message, session_id, user_id, reset}` → `{reply}` |
| `POST /chat/stream` | same body → SSE step/final events |
| `GET /download/{filename}` | download a generated Excel file from `outputs/` |

Example:
```bash
curl -X POST http://localhost:8000/chat -H "Content-Type: application/json" \
  -d '{"message": "2 + 3 কত?", "session_id": "demo", "user_id": "demo_user"}'
```

## Tests

`tests.py` is a live smoke-test script (7 scenarios: calculator, web search, Excel creation, memory save/recall, multi-agent chain, error handling). With the server running locally:
```bash
python tests.py
```
Note: it calls the real Groq API and web search, so results depend on network/model availability.

## Deployment

`render.yaml` deploys a free Render Python web service: build `pip install -r requirements.txt`, start `uvicorn main:app --host 0.0.0.0 --port $PORT`, with `GROQ_API_KEY` set in the dashboard. Note: on free/ephemeral hosting, `checkpoints.db` and `outputs/` do not persist across restarts, and the in-memory user store resets — conversation memory is therefore demo-grade when deployed.

## Limitations & roadmap

- Single-file app (`main.py`, ~540 lines): clear for learning/demo, would split into modules for a larger system.
- User-info memory is in-process only (lost on restart); checkpointer is local SQLite.
- No authentication — `user_id`/`session_id` are client-supplied; do not expose publicly with real user data as-is.
- Web search quality depends on DuckDuckGo results; no source citation formatting yet.
- Roadmap: persistent store (Postgres), auth, citations in research answers, more tools (email/CRM) via n8n.

## Author

Md. Roni Mahabub — AI Engineer | AI Automation Engineer, Bangladesh
GitHub: https://github.com/ronimahabub2021 · LinkedIn: https://www.linkedin.com/in/ronimahabub · Email: ronimahabub2021@gmail.com
