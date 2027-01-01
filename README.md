# Workforce Intelligence AI

Upload who works where and the daily work. Ten AI agents make a forecast and the cheapest shift plan for next week. A manager approves it before anything is saved.

**App:** https://workforce-intelligence-api-lhxq.onrender.com

## How it works

1. **Sign up** with an email and password, or open the demo: the same account without a password, kept in that browser. Every account has its own empty, private company.
2. **Employees** (one time, then edited): upload the list, or type people in. Add, edit, remove and bring back single people. Past work of at least 35 days is uploaded once too.
3. **Daily** (every day): tick the attendance and type the hours of work per department. Extra tasks are typed in and updated as the work goes on. A photo, Excel or CSV file is the other option. The date and names are compared before anything is saved.
4. **Start the agents.** LangGraph runs two separate graphs:

```
planning:   monitor > skills > productivity > forecast > optimise > risk > approval   (always stops here)
execution:  execution > verification > learning                                       (only after a manager approves)
```

| File in `backend/app` | What it does |
| --- | --- |
| `db.py` | Tables. Each row belongs to one company. Nothing is seeded. |
| `auth.py` | Sign up, log in, demo account. Passwords are stored as scrypt hashes. |
| `uploads.py`, `aliases.py` | Read the files, recognise headings in English and Arabic, daily attendance. |
| `forecast.py`, `planning.py` | Forecast chosen by testing on past weeks, and shift plans by mixed-integer programming. |
| `agents.py` | The ten agents and the two LangGraph graphs. |
| `chat.py`, `llm.py` | Chatbot and the language model. An answer with a number that is not in the data is dropped. |
| `main.py`, `static/` | Web addresses and the page. |

Execution saves shifts in this app only. It does not message employees or change another system.

## Run it on your computer

```
cd backend
pip install -r requirements-dev.txt
cp .env.example .env
uvicorn app.main:app --reload
python -m pytest
```

## On Render

`render.yaml` describes the service. Type these only in Render's Environment page: `DATABASE_URL` (Supabase, Session pooler), and for the AI either `OPENAI_API_KEY`, or `LLM_PROVIDER=groq` with `LLM_API_KEY`. `NEO4J_URI` and `NEO4J_PASSWORD` are optional.

The earlier, larger version is in the branch `old-version`.
