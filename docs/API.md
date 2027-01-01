# API

Interactive documentation is at `/docs` on the backend. Send `Authorization: Bearer <token>` on everything except health and sign-in.

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/health` | none | The process is up |
| GET | `/health/ready` | none | PostgreSQL, evidence graph and language model status |
| GET | `/auth/options` | none | Which sign-in options are on |
| POST | `/auth/sign-in` | none | `{"role": "manager", "code": ""}` returns a token valid for 8 hours |
| GET | `/state` | viewer | What is loaded and which step is next |
| GET | `/forecast` | viewer | Forecast and proof for every team |
| GET | `/roster?plan_id=` | viewer | Next week per person, with a plan's changes |
| POST | `/chat` | manager | `{"question": "...", "earlier": []}` |
| GET | `/runs`, `/runs/{id}` | viewer | Runs with transitions, agents, tool calls, plans, verification, learning |
| POST | `/runs` | manager | `{"fault_drill": false}` starts the agents; 409 if a run is active |
| POST | `/runs/{id}/resume` | manager | Continue a stopped run from its checkpoint |
| GET | `/plans/{id}` | viewer | A plan with every change |
| GET | `/approvals` | viewer | Approval requests and decisions |
| POST | `/approvals/{id}/decision` | manager | `approve` (with `plan_id`), `reject`, or `modify` (with `limits`) |
| GET | `/evidence`, `/evidence/{id}` | viewer | Evidence and the records behind it |
| GET | `/graph?run_id=` or `?uid=` | viewer | Reasoning chain, or one node's neighbours |
| GET | `/executions` | viewer | Applied changes |
| GET | `/audit` | manager | Last 100 audit entries |
| GET | `/settings` | viewer | Rules, assumptions, agents and connections |
| PUT | `/settings/rules/{key}` | manager | `{"value": 48}` within the allowed range |

`limits` accepts `max_changes`, `max_extra_cost`, `allow_extra_shifts` and `exclude_employees`.

Errors are `{"detail": "..."}`: 401 not signed in, 403 role too low, 409 conflicts with the current state, 422 invalid input, 429 too many requests.

## Company files

| Method and path | Role | Purpose |
|---|---|---|
| `GET /company/template-people.xlsx`, `template-week.xlsx` | any | Empty templates |
| `GET /company/example-people.xlsx`, `example-week.xlsx` | any | An invented hotel as an example |
| `POST /company/preview` | manager | Recognise sheets, columns and names. Stores nothing |
| `POST /company/load` | manager | Combine the files with what is stored and save |
| `POST /company/clear` | manager | Delete all data |

Uploads accept one file (`file`) or up to ten Excel and CSV files (`files: [{name, file}]`), each base64.

## Attendance

| Method and path | Role | Purpose |
|---|---|---|
| `GET /attendance` | any | Teams and saved sheets. Viewers never see names |
| `GET /attendance/sheet.xlsx?day=` | manager | A list with everybody on it, ready to fill in |
| `POST /attendance/file`, `/attendance/rows` | manager | Read an Excel or CSV list; save the checked rows |
| `POST /attendance/read`, `/attendance/save` | manager | Read a photo; save the checked sheet |
