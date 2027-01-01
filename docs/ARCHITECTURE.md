# Architecture

```mermaid
flowchart LR
  UI[Next.js on Vercel] -->|HTTPS, signed token| API[FastAPI on Render]
  API --> LG[LangGraph workflow]
  LG --> T[Audited tools]
  T --> PG[(Supabase PostgreSQL)]
  LG -->|checkpoints| PG
  PG -->|outbox| N[(Neo4j Aura)]
  LG -->|wording and choice of extra checks| LLM[Language model]
```

## Workflow

```mermaid
flowchart TD
  M[1 Monitoring] -->|no problem| E((End))
  M --> S[2 Skills] & P[3 Productivity]
  S & P --> F[4 Forecasting] --> O[5 Optimisation] --> R[6 Risk]
  R -->|rule broken, up to 4 rounds| O
  R --> A[7 Approval] --> W{Manager}
  W -->|modify| O
  W -->|reject| E
  W -->|approve| X[8 Execution] --> V[9 Verification]
  V -->|mismatch, up to 3 attempts| X
  V -->|still wrong| H[Needs a person]
  V --> L[10 Learning] --> E
```

Skills and Productivity run in parallel. State is a Pydantic model (`schemas.py`), stored in PostgreSQL after every step. After a restart the server continues unfinished runs from the last checkpoint, including a run whose decision was saved just before the server stopped.

## Decisions worth knowing

**Figures never come from the language model.** Metrics, forecasts, plans and costs are Python. The model writes explanations and may choose extra checks from a fixed list. If its text contains a number that is not in the supplied facts, the text is dropped and rule-based wording is used. The Agent Activity page shows which was used.

**The optimiser and the validator are separate.** The optimiser is a mixed-integer programme (HiGHS). Its first solve uses the core rules. The Risk agent checks the result with its own code and returns the rule families that were broken, such as rest time; the next solve includes them. So the rejected first versions are real, not staged.

**Approval is enforced in the database.** An approval stores a fingerprint of the exact plan. Execution reads the approval again, recalculates the fingerprint and refuses if anything differs. One decision per request and one execution record per change are unique constraints. A change is applied only if the roster is still in the state the manager saw.

**Verification does not trust execution.** It reads the roster in a new read-only transaction and never looks at the execution log. The fault drill proves it: one write is dropped but logged as done.

**The outcome can disagree with the forecast.** `world.py` holds the hidden demand process for the simulated week. Agents cannot import it as a tool; only the learning tool runs it. Three cases use the same work-queue calculation: predicted, simulated result, and no change.

**Learning is limited and visible.** It can only move a department's forecast correction, by half of the measured error, between 0.8 and 1.25. Each change has a version and an audit entry.

**The graph cannot lose data.** Writes go to an outbox in PostgreSQL first, then to Neo4j with `MERGE`. Every query is limited to one `project_id`. Employee nodes hold codes only: no names, no pay.

## Formulas

| Figure | Calculation |
|---|---|
| Staff needed on a shift | shift share × (forecast demand + backlog ÷ 10) ÷ (8 × 0.8125) |
| Coverage | sum of min(needed, rostered) ÷ sum of needed, per shift |
| Overtime | work left after rostered hours, limited to 2 h per person per day and 48 h per week |
| Workload balance | 100 × (1 − Gini coefficient of team capacity use) |
| Forecast | best of three methods by average error over four backtests; range from past errors |
| Plan score | coverage 40, overtime 20, cost 20, wellbeing 20, each against doing nothing |

## Data model

27 domain tables plus alerts, transitions, tool calls, rules, assumptions and the graph outbox, in a private `wfi` schema that Supabase does not expose through its public API. See `backend/migrations/001_init.sql`.

## Roles

| | Look | Run agents, approve, reset | Change rules |
|---|---|---|---|
| Viewer (codes only, no names) | yes | no | no |
| Manager | yes | yes | no |
| Administrator (access code) | yes | yes | yes |

## What the language model may write

Each agent hands the model finished sentences, never loose figures. A reply is thrown away, and the rule-based wording used, if it holds a
number that is not in the facts, or if one of its sentences mixes numbers, teams or plans from different facts. This stops invented figures
and false comparisons between real ones. It cannot catch every badly worded sentence, so all decisions use the calculated values, not the text.

## Recognising a company's own words

`aliases.py` maps any heading to a field in this order, and the interface shows which step was used:

1. **Known name**: a list of English and Arabic names, after expanding abbreviations ("Emp #" is "employee number").
2. **Remembered**: a heading that someone corrected in an earlier upload (`import_aliases`).
3. **Similar name**: spelling distance, for typing errors.
4. **AI suggestion**: only when an LLM key is set. Only the heading text is sent, and the answer must be an unused field whose contents fit.
5. **The person's choice** always wins.

A match also needs contents of the right type, so a "Date" column full of team names is refused. Team, department and skill
spellings are joined ("front-desk", "Frnt Desk"), but numbered or lettered names ("Team 1", "Team 2") stay apart.

Personal columns (names, phone, passport and similar) are never stored and company staff numbers become new codes. The demo is one shared
workspace, so it is not suitable for confidential data: a production version needs separate tenants and company sign-in.
For an uploaded company the "what happened" week continues last week's demand with random noise. It is labelled as simulated.

## Attendance photos

`attendance.py` sends the photo to a vision model (Groq `qwen/qwen3.8-27b`, or `LLM_VISION_MODEL`), which only copies what is written.
Code then compares the sheet's date with the calendar date, warns when 01/04 can be read two ways or the weekday does not fit, compares the
department, and matches names to employees. A person checks the list and must accept any difference before saving. The photo is not stored.
New people get no skills, so the planner cannot move them. The Monitoring agent reads counts from saved sheets through `get_attendance`
and stores them as evidence; it never names or rates anyone. The model's reading can be wrong, which is why saving needs a person.

## Start-up time

The site answers first; LangGraph, SciPy and the Neo4j sync load in a background thread. Writes to Neo4j also run in the background, so
no request waits for it. On a free Render plan the server still sleeps when unused, and waking it takes the longest.
