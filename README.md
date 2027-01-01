# Workforce Intelligence AI

Upload who works where and how much work each team had. The app forecasts next week, ten LangGraph agents find the cheapest shift plan that covers the work and follows the rules, and a manager decides.

**The app starts empty and works only on uploaded data.** It supports planning decisions. It does not decide about hiring, dismissal, discipline, promotion or pay, and it does not rate individuals.

## The six pages

| Page | What it does |
|---|---|
| Company | Says what to upload, recognises your own column names, and adds files one at a time |
| Attendance | A daily list as Excel, CSV or a photo. Compares the date with the calendar and registers new people |
| Forecast | Hours of work per team next week, and a proof against your own past weeks |
| AI agents | The ten agents at work, what each one read, and the rules they follow |
| Shift plan | The cost-optimised plan, its cost against doing nothing, the new shifts, and your decision |
| Ask | A chatbot that answers only from the loaded data |

## What to upload

| File | Must have | Helpful |
|---|---|---|
| Who works where (once) | employee ID, team | name, department, job role, hourly pay, skills, open to extra shifts |
| Shifts (weekly) | employee ID, date, shift | last four weeks |
| Daily work (weekly) | team, date, hours of work, at least 35 days | backlog, overtime, leave, open tasks |
| Attendance (daily, optional) | employee ID or name, status or time in | date, team, times |

Templates are on the Company page. If next week has no shifts yet, last week's are repeated as the starting point. New weeks are added to what is stored; a list of mostly different people starts a new company.

## The proof

1. Right after an upload the newest real week is hidden, forecast from the days before it, and compared day by day. The same test is done for simply repeating last week.
2. When a later upload contains the week that was forecast, the two are compared and the result stays on the Forecast page.

Money figures are estimates from the uploaded pay rates and the forecast. They are never shown as measured savings.

## Real company data

Set `JUDGE_ACCESS_CODE` on the backend first: without it, anyone with the link can open the site. There is one shared workspace, so it holds one company at a time. Phone numbers, emails, ID numbers and similar columns are left out, names are stored only when the uploader chooses it, and files and photos are not kept. Photos, chat questions and the matching figures go to the language model provider.

## What is where

| Folder | Contents |
|---|---|
| `backend/app/imports.py`, `aliases.py` | Reading, recognising and combining uploads |
| `backend/app/attendance.py` | Daily lists and photos |
| `backend/app/forecasts.py`, `engine/` | Forecast, proof, metrics, optimiser, independent validator |
| `backend/app/agents.py`, `workflow.py`, `tools.py` | The agents, the LangGraph workflow and the audited tools |
| `backend/app/chat.py`, `llm.py` | Chatbot, language model access and the number guard |
| `backend/app/graph_store.py` | Evidence graph: Neo4j with a PostgreSQL outbox |
| `backend/tests/synthetic.py`, `world.py` | Invented data, used by the automatic tests only |
| `frontend/` | Next.js website |
| `docs/` | Architecture, API, deployment |

## Run it locally

You need Python 3.13, Node 22 and PostgreSQL 16 or newer.

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # set DATABASE_URL
uvicorn app.main:app --port 8000   # creates the schema on first start

cd ../frontend
npm ci
cp .env.example .env.local
npm run dev                     # http://localhost:3000
```

Tests use their own database, whose name must contain `test`:

```bash
cd backend && TEST_DATABASE_URL=postgresql://wfi:wfi@localhost:5432/wfi_test python -m pytest
```

## Known limits

- One workspace and one run at a time.
- The forecast knows weekday patterns and recent levels. It does not know public holidays.
- The planner improves an existing roster. It does not build one from nothing.
- The rules are settings, not legal advice.
- Without a language model key the app still runs: agents use fixed wording, the chatbot shows the plain figures, and photos cannot be read.
