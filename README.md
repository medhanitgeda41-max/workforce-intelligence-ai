# Workforce Intelligence AI

Ten LangGraph agents find a staffing problem, work out why it happened, calculate three plans, check them, wait for a manager, apply the approved plan, verify it in the database and learn from the result.

**All data is synthetic.** Dubai Operations Group is a fictional organisation. The app is not connected to any HR, payroll, attendance or email system. It supports planning decisions; it does not make decisions about hiring, dismissal, discipline, promotion or pay, and it does not rate individuals.

## Run the demonstration

1. Open the site and choose **Enter as manager**.
2. Go to **Demonstration Centre** and choose **Create the crisis**.
3. Tick **Include a fault drill** if you want to see verification catch a lost write, then choose **Start the agents**.
4. Choose **Review the decision**. Compare the plans, open the evidence, then approve, reject or request modifications.
5. Watch the changes being applied, verified and tested in a simulated week.
6. Choose **Reset demo** to start again.


## Use your own company

Open **Upload Company Data**, choose an .xlsx file, check how its headings were recognised, and load it. The ten agents then work on that
company. Try the sample hotel, whose headings ("Staff No.", "Crew", "Shft", "رقم الموظف") are deliberately messy. Use invented or approved data only: the public demo is shared.


## Attendance photo

Open **Attendance Photo**, choose a team and date, and add a photo or press **Use a sample sheet**. The app compares the sheet's date with the
calendar, and registers new employees after you have checked the names. The demo login can use every function, including the rules.

## What is where

| Folder | Contents |
|---|---|
| `backend/app/agents.py` | The ten agents |
| `backend/app/workflow.py` | LangGraph state graph, checkpoints, pause, resume, recovery |
| `backend/app/tools.py` | Audited workforce tools and each agent's allow-list |
| `backend/app/engine/` | Metrics, forecasting, optimiser, independent validator |
| `backend/app/graph_store.py` | Evidence graph: Neo4j with a PostgreSQL outbox |
| `backend/app/llm.py` | Language model access and the number guard |
| `backend/app/seed.py`, `world.py` | Synthetic data, reset, crisis, simulated week |
| `backend/migrations/` | Database schema |
| `frontend/` | Next.js dashboard, 13 pages |
| `docs/` | Architecture, API, deployment |

## Run it locally

You need Python 3.13, Node 22 and PostgreSQL 16 or newer.

```bash
cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # set DATABASE_URL
uvicorn app.main:app --port 8000   # creates the schema and seeds the data on first start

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

- One shared demo organisation: judges who use the site at the same time see and change the same data. Only one run can be active.
- The forecast uses 84 days of history, weekday patterns and a damped trend. It does not model public holidays.
- The "result" is a simulated week with its own random demand and absences. It is not evidence of real-world savings.
- Rules such as rest time and weekly hours are demo settings, not legal advice.
- Without Neo4j or a language model key the app still runs, and says on every relevant page which fallback is active.
