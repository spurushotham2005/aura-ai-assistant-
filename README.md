# AURA AI

> *"Intelligence Beyond Imagination."*

AURA AI is a personal multi-agent AI assistant built with **React + Vite** and **Python + FastAPI**, powered by **Groq LLM APIs** (`openai/gpt-oss-120b` + `openai/gpt-oss-20b` router) and persisted locally in **SQLite**, wrapped in a visionOS-inspired **Liquid Glassmorphism** interface.

## Multi-Agent Architecture (Stage 4)

- **Backend (`backend/app/agents/`)**:
  - `orchestrator.py` (`AuraOrchestrator`): Intelligent task routing (LLM-assisted + heuristic fallback + `@mention` overrides + collaborative document handoffs) with secret-redacting structured logging (`app/core/logging_config.py`).
  - Five specialized Python agent modules inheriting `BaseAgent`:
    1. `conversational.py` — **AURA Core** (main assistant, coordinator, general reasoning)
    2. `research.py` — **Research Agent** (structured sections, technology comparisons, pros/cons without fabricated web claims)
    3. `coding.py` — **Coding Agent** (Python, JavaScript, React, HTML, CSS, SQL, debugging, step-by-step explanations)
    4. `document.py` — **Document Agent** (uploaded PDF/text summarization, extraction, and grounded Q&A)
    5. `productivity.py` — **Productivity Agent** (daily planning, task lists, schedules, and safe AST math calculations)
- **SQLite (`backend/data/aura.db`)**: Async `aiosqlite` persistence for conversations, messages, uploaded documents, productivity items, and agent run telemetry.
- **Frontend (`frontend/`)**:
  - React 19 + Vite SPA (`vite.config.js` `/api` proxy → `http://127.0.0.1:8000`)
  - Liquid Glassmorphism design system (`tokens.css`, `glass.css`, `global.css`, `components.css`)
  - Sidebar agent selector, welcome cards for all 5 agents, TopBar active/routed agent badge, streaming Markdown/code cards, Document Vault, Productivity drawer, and Settings modal (with optional Mock Preview mode).

## Security

- `GROQ_API_KEY` is loaded strictly on the backend from environment variables or `.env` via `python-dotenv` / `pydantic-settings` and never exposed to React or terminal logs (`SecretRedactingFilter`).
- `GROQ_MODEL` and `ROUTER_GROQ_MODEL` live in `backend/.env` / `.env.example`.
- `.env`, `.env.*` (except `.env.example`), `*.env.txt`, `backend/.venv/`, `backend/data/`, `*.db`, and `frontend/node_modules/` are ignored by `.gitignore`.

## Run & Test Instructions

1. **Start the FastAPI + Groq Backend**:
   ```powershell
   backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload --host 127.0.0.1 --port 8000
   ```
2. **Start the React + Vite Frontend** (separate terminal):
   ```powershell
   npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173
   ```
3. Open `http://127.0.0.1:5173/` in your browser.

### Automated Tests & Build

```powershell
# Unit & multi-agent orchestration tests (14 tests)
backend\.venv\Scripts\python.exe -m pytest -c backend\pytest.ini backend\tests -v

# Frontend production bundle
npm --prefix frontend run build
```
