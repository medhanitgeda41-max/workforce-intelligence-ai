"""The ten specialist agents. Each function is one LangGraph node.

Pattern: call audited tools -> store evidence -> draw rule-based findings from it ->
let the LLM word (or choose between) things -> return a validated report.
"""
import logging
import time
import uuid

from langgraph.errors import GraphInterrupt
from langgraph.types import interrupt

from . import db, llm, tools
from .graph_store import graph
from .schemas import AgentReport, Finding, WorkflowState

log = logging.getLogger("wfi.agents")
MAX_PLAN_ROUNDS, MAX_EXECUTIONS, MAX_APPROVALS = 4, 3, 4
AGENTS = {
    "Workforce Monitoring": "Watches rosters, workloads and overtime, and decides whether there is a problem to investigate.",
    "Skills and Capability": "Checks who has the skills the work needs, and where skills are too scarce.",
    "Productivity and Workload": "Finds out why work is piling up, without blaming individuals.",
    "Workforce Forecasting": "Calculates next week's demand and the staff each shift needs.",
    "Workforce Optimisation": "Combines the findings, names the causes and calculates three alternative plans.",
    "Risk and Compliance": "Independently checks each plan against the rules and rejects the ones that break them.",
    "Human Approval": "Prepares the decision for a manager and waits. Nothing changes without a yes.",
    "Workforce Execution": "Applies only the approved plan, once, and logs every change.",
    "Independent Verification": "Reads the roster again from the database to check the changes are really there.",
    "Learning and Feedback": "Compares the prediction with the simulated result and updates planning assumptions."}
UID = {"workload_records": "workload_records", "productivity_records": "productivity_records", "shifts": "shift", "tasks": "task", "employees": "employee", "teams": "team"}


class Refused(RuntimeError):
    pass


class Ctx:
    """What an agent may do during one step: call its tools and store evidence."""

    def __init__(self, run_id, agent, agent_run_id):
        self.run_id, self.agent, self.id, self.evidence_ids = run_id, agent, agent_run_id, []

    def tool(self, name: str, **args):
        r = tools.call(self.agent, name, args, self.run_id, self.id)
        if not r.ok:
            raise Refused(f"{name}: {r.error}")
        return r.data

    def evidence(self, data_type, table, ids, source, observation, calculation, value, entities=None, reliability="high") -> str:
        """Store one evidence record and link it to its source records in the graph."""
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise Refused("evidence without source records is not allowed")
        eid = f"EV-{uuid.uuid4().hex[:8].upper()}"
        with db.tx() as c:
            c.execute("INSERT INTO evidence_records(id,run_id,agent,data_type,source_table,source_record_ids,source_description,entities,observation,calculation,value,reliability) "
                      "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)", (eid, self.run_id, self.agent, data_type, table, db.J(ids), source, db.J(entities or {}), observation, calculation, db.J(value), reliability))
            shown = [f"{UID.get(table, table)}:{i}" for i in ids[:12]]
            known = {r["uid"] for r in db.q("SELECT uid FROM graph_nodes WHERE project_id=%s AND uid=ANY(%s)", (graph().pid, shown), c)}
            graph().write([(f"evidence:{eid}", "Evidence", {"name": eid, "observation": observation, "calculation": calculation, "reliability": reliability, "data_type": data_type, "run_id": self.run_id})]
                          + [(u, "SourceRecord", {"name": u.replace(":", " #").replace("_", " ")}) for u in shown if u not in known],
                          [(u, "RECORD_SUPPORTS_FINDING", f"evidence:{eid}") for u in shown], c)
        self.evidence_ids.append(eid)
        return eid

    def support(self, team_ids: list[int], ids: list[str]):
        """Link evidence to the risks it helps to explain."""
        graph().write([], [(f"evidence:{e}", "EVIDENCE_SUPPORTS_RISK", f"risk:{self.run_id}:{t}") for t in team_ids for e in ids])

    def report(self, findings, confidence, uncertainty, task, facts, fallback, limitations=(), data=None) -> AgentReport:
        cited = {e for f in findings for e in f.evidence_ids}
        if cited and len(db.q("SELECT id FROM evidence_records WHERE id=ANY(%s)", (list(cited),))) != len(cited):
            raise Refused("a finding cites evidence that does not exist")
        t = llm.explain(task, facts, fallback)
        return AgentReport(agent=self.agent, summary=t["text"], narrative_mode=t["mode"], narrative_note=t["note"], findings=findings, confidence=round(confidence, 2),
                           uncertainty=uncertainty, limitations=list(limitations), data=db.jsonable(data or {}))


def set_status(run_id: str, status: str, note: str | None = None):
    with db.tx() as c:
        row = c.execute("SELECT status FROM workflow_runs WHERE id=%s FOR UPDATE", (run_id,)).fetchone()
        if row["status"] != status:
            c.execute("UPDATE workflow_runs SET status=%s,updated_at=now() WHERE id=%s", (status, run_id))
            c.execute("INSERT INTO run_transitions(run_id,status,note) VALUES (%s,%s,%s)", (run_id, status, note))


def node(agent: str, status: str | None, next_step: str):
    """Wraps a node with genuine activity logging: real inputs, outputs and durations."""
    def wrap(fn):
        def run(state: WorkflowState) -> dict:
            if status:
                set_status(state.run_id, status)
            n = db.one("SELECT count(*)+1 n FROM agent_runs WHERE run_id=%s AND agent=%s", (state.run_id, agent))["n"]
            rid = db.one("INSERT INTO agent_runs(run_id,agent,attempt,status,input) VALUES (%s,%s,%s,'running',%s) RETURNING id", (state.run_id, agent, n, db.J(_inputs(agent, state))))["id"]
            ctx, t0 = Ctx(state.run_id, agent, rid), time.perf_counter()
            try:
                out = fn(ctx, state)
            except GraphInterrupt:
                raise
            except Exception as e:
                db.q("UPDATE agent_runs SET status='failed',error=%s,finished_at=clock_timestamp(),duration_ms=%s WHERE id=%s", (f"{type(e).__name__}: {str(e)[:300]}", int((time.perf_counter() - t0) * 1000), rid))
                raise
            rep = next((v for v in out.values() if isinstance(v, AgentReport)), None)
            body = rep.model_dump() if rep else out.pop("_log", {})
            out.pop("_log", None)
            db.q("UPDATE agent_runs SET status=%s,output=%s,confidence=%s,uncertainty=%s,next_step=%s,finished_at=clock_timestamp(),duration_ms=%s WHERE id=%s",
                 (out.pop("_status", "completed"), db.J(body), rep.confidence if rep else body.get("confidence"), rep.uncertainty if rep else body.get("uncertainty"), out.pop("_next", next_step), int((time.perf_counter() - t0) * 1000), rid))
            if ctx.evidence_ids:
                out["evidence_ids"] = ctx.evidence_ids
            return out
        run.__name__ = fn.__name__
        return run
    return wrap


def _inputs(agent, s: WorkflowState) -> dict:
    """The part of the shared state this agent works from."""
    base = {"run_id": s.run_id, "target_team_ids": s.target_team_ids}
    if agent == "Workforce Optimisation":
        return base | {"plan_round": s.plan_round + 1, "rules_added_by_risk_agent": s.enforce, "manager_limits": s.limits}
    if agent == "Risk and Compliance":
        return base | {"plans": s.plan_ids}
    if agent == "Workforce Execution":
        return {"run_id": s.run_id, "decision_id": s.decision_id, "attempt": s.execution_attempt + 1}
    if agent in ("Independent Verification", "Learning and Feedback"):
        return {"run_id": s.run_id, "plan_id": s.approved_plan_id}
    return base


def are(n) -> str:
    return "is" if (n if isinstance(n, int) else len(list(n))) == 1 else "are"


def count(n: int, one: str = "person", many: str = "people") -> str:
    return f"{n} {one if n == 1 else many}"


def names(items) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else "none"


# ------------------------------------------------------------------ 1
@node("Workforce Monitoring", "MONITORING", "Investigate skills and workload in parallel")
def monitor(ctx: Ctx, s: WorkflowState):
    limit = db.one("SELECT value::float v FROM operating_rules WHERE key='coverage_alert_pct'")["v"]
    ctx.tool("get_workforce_overview")
    staffing = ctx.tool("get_department_staffing")
    backlog, ot = ctx.tool("get_task_backlog"), ctx.tool("calculate_overtime")
    short = [t for t in staffing if t["coverage"] < limit]
    spare = [t for t in staffing if t["utilisation"] < 75]
    if not short:
        low = min(staffing, key=lambda t: t["coverage"])
        ev = ctx.evidence("staffing_coverage", "shifts", [i for t in staffing for i in t["shift_ids"]], "Roster and staffing need for the planning week",
                          f"Lowest team coverage is {low['coverage']}% ({low['team']})", "sum of min(needed, rostered) / sum of needed, per team", {t["team"]: t["coverage"] for t in staffing})
        text = f"No action needed. The lowest team coverage next week is {low['coverage']}%, above the {limit:.0f}% alert level."
        db.q("UPDATE workflow_runs SET headline=%s WHERE id=%s", (text, s.run_id))
        rep = ctx.report([Finding(statement=text, evidence_ids=[ev])], .9, "Based on last week's demand; a sudden change would not show yet.", "Say briefly that no intervention is needed.",
                         {"lowest": low["coverage"], "team": low["team"], "alert_level": limit}, text)
        return {"issue": False, "monitoring": rep, "_next": "Stop: no problem found"}
    ids = [t["team_id"] for t in short]
    shifts = ctx.tool("get_shift_assignments", team_ids=ids)
    findings, risks, ev = [], [], {}
    for t in short:
        b, o = backlog[str(t["team_id"])], ot["teams"].get(str(t["team_id"]), {"last_week": 0, "usual_week": 0, "record_ids": []})
        sev = "critical" if t["coverage"] < 70 else "high"
        e1 = ctx.evidence("staffing_coverage", "shifts", t["shift_ids"], "Roster for the planning week against the staff each shift needs", f"{t['team']} has {t['coverage']}% of the staff it needs next week",
                          "sum of min(needed, rostered) / sum of needed over the team's shifts; need is based on last week's demand", {"coverage_pct": t["coverage"], "needed": t["needed_shifts"], "rostered": t["rostered_shifts"]}, {"team_id": t["team_id"]})
        e2 = ctx.evidence("backlog", "workload_records", b["record_ids"], "Daily workload records, last 7 days", f"{t['team']} demand rose {b['demand_change_pct']}%" + (f" and its backlog grew from {b['backlog_week_ago']} to {b['backlog_hours']} hours" if b["backlog_hours"] > b["backlog_week_ago"] else "; overtime has kept its backlog at " + f"{b['backlog_hours']} hours"),
                          "last 7 days of demand / average week before the last two; closing backlog now against 7 days earlier", {k: b[k] for k in ("demand_change_pct", "demand_last_week", "demand_usual_week", "backlog_hours", "backlog_week_ago")}, {"team_id": t["team_id"]})
        cite = [e1, e2]
        if o["record_ids"]:
            cite.append(ctx.evidence("overtime", "overtime_records", o["record_ids"], "Overtime entries, last 7 days", f"{t['team']} worked {o['last_week']} overtime hours last week; usual is {o['usual_week']}",
                                     "sum of overtime hours in 7 days, against the weekly average of days 15 to 28", {"last_week": o["last_week"], "usual_week": o["usual_week"]}, {"team_id": t["team_id"]}))
        msg = f"{t['team']} has only {t['coverage']}% of the staff it needs next week, with demand up {b['demand_change_pct']}%"
        ctx.tool("create_workforce_alert", run_id=s.run_id, team_id=t["team_id"], kind="staffing_shortage", severity=sev, message=msg, evidence_ids=cite)
        findings.append(Finding(statement=msg, evidence_ids=cite, severity=sev))
        uid = f"risk:{s.run_id}:{t['team_id']}"
        risks.append(uid)
        graph().write([(uid, "Risk", {"name": f"{t['team']} staffing shortage", "severity": sev, "run_id": s.run_id})], [(f"evidence:{e}", "EVIDENCE_SUPPORTS_RISK", uid) for e in cite])
        ev[str(t["team_id"])] = cite
    if spare:
        e = ctx.evidence("spare_capacity", "shifts", [i for t in spare for i in t["shift_ids"]], "Roster for the planning week", f"{names(t['team'] for t in spare)} {'has' if len(spare) == 1 else 'have'} spare capacity",
                         "expected demand / rostered productive hours, below 75%", {t["team"]: t["utilisation"] for t in spare}, {"team_ids": [t["team_id"] for t in spare]})
        findings.append(Finding(statement=f"{names(t['team'] for t in spare)} can lend people: expected use is {names(str(t['utilisation']) + '%' for t in spare)} of capacity", evidence_ids=[e]))
        ev["spare"] = [e]
        ctx.support(ids, [e])
    text = f"{names(t['team'] for t in short)} {are(short)} short of staff next week while {names(t['team'] for t in spare)} {'has' if len(spare) == 1 else 'have'} room to help." if spare else f"{names(t['team'] for t in short)} {are(short)} short of staff next week."
    db.q("UPDATE workflow_runs SET headline=%s WHERE id=%s", (text, s.run_id))
    rep = ctx.report(findings, .92, "Uses last week's demand; the forecast agent refines it.", "Describe the workforce situation for a manager in plain words.",
                     {"short_of_staff": [{k: t[k] for k in ("team", "coverage", "short_shifts")} for t in short], "spare_capacity": [{k: t[k] for k in ("team", "utilisation")} for t in spare], "alert_level": limit}, text,
                     data={"short": short, "spare": spare, "understaffed_shifts": [x for x in shifts if x["gap"] >= 1], "evidence": ev, "risks": risks})
    return {"issue": True, "target_team_ids": ids, "monitoring": rep}


# ------------------------------------------------------------------ 2
@node("Skills and Capability", "INVESTIGATING", "Forecast demand")
def skills(ctx: Ctx, s: WorkflowState):
    t = s.target_team_ids
    req = db.q("SELECT r.team_id,r.skill_id,r.min_level,s.name FROM team_requirements r JOIN skills s ON s.id=r.skill_id WHERE r.team_id=ANY(%s) ORDER BY 1,2", (t,))
    backlog = ctx.tool("get_task_backlog", team_ids=t)
    people, avail = ctx.tool("get_employee_skills"), ctx.tool("get_employee_availability")
    free = {e["employee_id"]: e for e in avail["employees"]}
    have: dict = {}
    for r in people:
        have.setdefault(r["employee_id"], {})[r["skill_id"]] = (r["level"], r["certified"])
    findings, cover = [], {}
    team_names = {x["team_id"]: x["team"] for x in s.monitoring.data["short"]}
    for tid in t:
        need = [r for r in req if r["team_id"] == tid]
        ok = [e for e, sk in have.items() if free[e]["team_id"] != tid and not free[e]["days_absent"] and tools.skill_match(sk, [{**r, "certification_required": False} for r in need])["qualified"]]
        cover[tid] = [free[e]["code"] for e in ok]
        if ok:
            e = ctx.evidence("skill_match", "employees", ok, "Employee skill records compared with the team's requirements", f"{len(ok)} people from other teams are qualified to cover {team_names[tid]}",
                             "skill level >= required level for every required skill, and no absence next week", {"qualified": len(ok), "requires": [f"{r['name']} level {r['min_level']}" for r in need]}, {"team_id": tid})
            ctx.support([tid], [e])
            findings.append(Finding(statement=f"{len(ok)} people outside {team_names[tid]} hold the skills to cover it", evidence_ids=[e]))
    stuck = [i for tid in t for i in backlog.get(str(tid), {}).get("task_ids", [])]
    concentration = []
    if stuck:
        holders = [r for r in people if r["skill_id"] in {q["skill_id"] for q in db.q("SELECT DISTINCT skill_id FROM task_requirements WHERE task_id=ANY(%s) AND certification_required", (stuck,))} and r["certified"]]
        away = sum(1 for h in holders if free[h["employee_id"]]["days_absent"])
        e = ctx.evidence("skill_concentration", "tasks", stuck, "Unassigned tasks that need a certification, and the people who hold it", f"{len(stuck)} specialist tasks have no owner; {count(len(holders))} hold{'s' if len(holders) == 1 else ''} the certification and {away} {are(away)} away",
                         "count of unassigned certified-only tasks; count of certified holders", {"tasks": len(stuck), "holders": len(holders), "away": away}, {"team_ids": t})
        ctx.support(t, [e])
        skill = holders[0]["skill"] if holders else "the specialist skill"
        findings.append(Finding(statement=f"{skill} depends on {count(len(holders))} for {len(stuck)} waiting tasks, and {away} {are(away)} away", evidence_ids=[e], severity="medium"))
        concentration = [{"skill": skill, "holders": len(holders), "away": away, "tasks": len(stuck)}]
    choice = llm.choose("Which extra checks would help confirm that cover is available?", {"high_load": "check whether possible helpers are already overloaded", "graph": "look up how the specialist skill is spread in the knowledge graph"},
                        {"qualified": {team_names[k]: len(v) for k, v in cover.items()}, "concentration": concentration}, ["high_load"] + (["graph"] if concentration else []))
    extra = {}
    if "high_load" in choice["chosen"]:
        o = ctx.tool("calculate_overtime")
        helpers = {c for v in cover.values() for c in v}
        extra["overloaded_helpers"] = sorted(helpers & {p["code"] for p in o["high_load_people"] if p["team_id"] not in t})
    if "graph" in choice["chosen"] and stuck:
        g = ctx.tool("query_evidence_graph", uids=[f"task:{stuck[0]}"], depth=2)
        extra["graph_links_checked"] = len(g["edges"])
    n = len({c for v in cover.values() for c in v})
    training = [f"Certify more people in {x['skill']}: only {x['holders']} hold it" for x in concentration if x["holders"] <= 5]
    text = f"{n} qualified people in other teams could help." + (f" {concentration[0]['skill']} is a bottleneck: only {count(concentration[0]['holders'])} {are(concentration[0]['holders'])} certified and {concentration[0]['away']} {are(concentration[0]['away'])} away." if concentration else "")
    rep = ctx.report(findings, .88, "Skill levels are self-contained records; recent practice is not measured.", "Explain who can help and which skill is scarce.",
                     {"qualified_helpers": n, "by_team": {team_names[k]: len(v) for k, v in cover.items()}, "scarce": concentration}, text, ["Skill records do not show how recently a skill was used"],
                     {"qualified": {str(k): v for k, v in cover.items()}, "concentration": concentration, "training": training, "follow_up": choice, "extra": extra, "evidence": findings[-1].evidence_ids if findings else []})
    return {"skills": rep}


# ------------------------------------------------------------------ 3
@node("Productivity and Workload", "INVESTIGATING", "Forecast demand")
def productivity(ctx: Ctx, s: WorkflowState):
    t = s.target_team_ids
    prod, bal = ctx.tool("get_productivity_metrics", team_ids=t), ctx.tool("calculate_workload_balance")
    backlog, ot, av = ctx.tool("get_task_backlog", team_ids=t), ctx.tool("calculate_overtime", team_ids=t), ctx.tool("get_employee_availability", team_ids=t)
    findings, diag = [], {}
    for p in prod:
        b = backlog[str(p["team_id"])]
        e = ctx.evidence("output_per_hour", "productivity_records", p["record_ids"], "Weekly output records", f"{p['team']} finished {p['tasks_per_100h']} tasks per 100 hours; usual is {p['usual_tasks_per_100h']}",
                         "tasks finished / hours worked x 100, last week against the 8 weeks before", {k: p[k] for k in ("tasks_per_100h", "usual_tasks_per_100h", "on_time", "usual_on_time", "difficulty")}, {"team_id": p["team_id"]}, "medium")
        ctx.support([p["team_id"]], [e])
        # A performance concern would need output per hour to fall while demand and staffing stay normal.
        cause = "more work than staff" if b["demand_change_pct"] > 10 else "lower output with normal demand" if p["pace_change_pct"] < -10 else "no clear change"
        diag[p["team"]] = cause
        findings.append(Finding(statement=f"{p['team']}: {cause}. On-time work fell to {p['on_time']}% while demand rose {b['demand_change_pct']}%" if b["demand_change_pct"] > 10 else f"{p['team']}: {cause}", evidence_ids=[e], severity="high" if b["demand_change_pct"] > 10 else "low"))
    seen = {p["team_id"] for p in prod}
    short_names = {x["team_id"]: x["team"] for x in s.monitoring.data["short"]}
    for tid in (x for x in t if x not in seen):
        # An uploaded company may not record output. Say so; never guess about people.
        b, name = backlog[str(tid)], short_names[tid]
        diag[name] = "more work than staff" if b["demand_change_pct"] > 10 else "fewer staff than the work needs"
        e = ctx.evidence("demand_change", "workload_records", b["record_ids"], "Daily workload records, last 7 days", f"{name} demand changed by {b['demand_change_pct']}% against its usual week", "last 7 days of demand / average week before the last two", {k: b[k] for k in ("demand_change_pct", "demand_last_week", "demand_usual_week")}, {"team_id": tid})
        ctx.support([tid], [e])
        findings.append(Finding(statement=f"{name}: {diag[name]}. Demand changed by {b['demand_change_pct']}%", evidence_ids=[e], severity="high"))
    e = ctx.evidence("workload_balance", "workload_records", bal["record_ids"], "Workload records for all teams, last 7 days", f"Workload balance is {bal['index']} out of 100", "100 x (1 - Gini coefficient of team use of capacity)", {x["team"]: x["utilisation"] for x in bal["teams"]})
    ctx.support(t, [e])
    findings.append(Finding(statement=f"Work is unevenly spread: balance is {bal['index']} out of 100", evidence_ids=[e], severity="medium"))
    ev_abs = []
    if av["absence_record_ids"]:
        ev_abs = [ctx.evidence("absence", "absence_records", av["absence_record_ids"], "Absence records that overlap the planning week", f"{count(len(av['away']))} in the affected teams {are(len(av['away']))} away next week", "count of people with an absence in the planning week", {"people_away": len(av["away"])}, {"team_ids": t})]
        ctx.support(t, ev_abs)
        findings.append(Finding(statement=f"{count(len(av['away']))} in these teams {are(len(av['away']))} away next week", evidence_ids=ev_abs, severity="medium"))
    near = ot["high_load_people"]
    text = ("The backlog comes from more work than staff, not from people working less." if prod else "These teams have more work than staff.") + f" {count(len(near)) if near else 'Nobody'} in the affected teams already {'average' if len(near) > 1 else 'averages'} {ot['threshold']:.0f} or more hours a week."
    rep = ctx.report(findings, .85, "Output per hour is a team measure and changes with task difficulty.", "Explain why work is piling up. Do not judge individuals.",
                     {"diagnosis": diag, "balance": bal["index"], "people_near_limit": len(near), "threshold": ot["threshold"], "teams": [{k: p[k] for k in ("team", "tasks_per_100h", "usual_tasks_per_100h", "on_time", "usual_on_time")} for p in prod]}, text,
                     ["No individual is rated: one metric can never show that a person underperforms"] + (["No output records were provided, so output per hour cannot be judged"] if len(seen) < len(t) else ["On-time results are weekly and may lag"]),
                     {"diagnosis": diag, "balance": bal, "near_limit": near, "productivity": prod, "away": av["away"], "evidence": {"absence": ev_abs}})
    return {"productivity": rep}


# ------------------------------------------------------------------ 4
@node("Workforce Forecasting", "FORECASTING", "Calculate plans")
def forecasting(ctx: Ctx, s: WorkflowState):
    f = ctx.tool("forecast_staffing_demand", run_id=s.run_id)
    findings, ev = [], {}
    for t in f["teams"]:
        if t["team_id"] not in s.target_team_ids:
            continue
        e = ctx.evidence("demand_forecast", "workload_records", t["record_ids"], f"{f['history_days']} days of daily demand (last 14 listed)", f"{t['team']} is expected to need {t['total']} hours of work next week (range {t['total_low']} to {t['total_high']})",
                         f"{t['method']}; chosen because it had the lowest error in 4 backtests ({100 * t['wape']:.1f}% average error)", {k: t[k] for k in ("total", "total_low", "total_high", "wape", "method", "needed_shifts", "rostered_shifts", "coverage")}, {"team_id": t["team_id"]}, "high" if t["wape"] < .1 else "medium")
        ev[str(t["team_id"])] = e
        uid = f"forecast:{s.run_id}:{t['team_id']}"
        graph().write([(uid, "Forecast", {"name": f"{t['team']} forecast", "hours": t["total"], "wape": t["wape"], "run_id": s.run_id})],
                      [(f"evidence:{e}", "EVIDENCE_SUPPORTS_FORECAST", uid), (uid, "FORECAST_INDICATES_RISK", f"risk:{s.run_id}:{t['team_id']}")])
        findings.append(Finding(statement=f"{t['team']} needs {t['needed_shifts']} staff shifts next week and has {t['rostered_shifts']}: expected coverage {t['coverage']}%", evidence_ids=[e], severity="high"))
    tg = [t for t in f["teams"] if t["team_id"] in s.target_team_ids]
    err = sum(t["wape"] * t["total"] for t in tg) / sum(t["total"] for t in tg)
    gap = round(sum(t["gap_shifts"] for t in tg), 1)
    text = f"Next week the affected teams are short by about {gap} staff shifts. In backtests the forecast was off by {100 * err:.1f}% on average."
    rep = ctx.report(findings, max(.5, 1 - 2 * err), f"Backtest error {100 * err:.1f}%; the surge is recent, so it could fade or grow.", "Explain next week's demand and how sure we are.",
                     {"short_shifts": gap, "average_error_pct": round(100 * err, 1), "teams": [{k: t[k] for k in ("team", "total", "total_low", "total_high", "coverage")} for t in tg], "scenarios": f["scenarios"]}, text,
                     ["Demand is assumed to keep its recent level", "Public holidays are not modelled"], {"teams": f["teams"], "scenarios": f["scenarios"], "gap_shifts": gap, "evidence": ev, "error_pct": round(100 * err, 1)})
    return {"forecast": rep}


# ------------------------------------------------------------------ 5
def causes(s: WorkflowState) -> list[dict]:
    """Cause tests over the other agents' evidence. Each cause keeps its citations."""
    m, k, p, f = s.monitoring.data, s.skills.data, s.productivity.data, s.forecast.data
    out = []
    for x in m["short"]:
        ev = m["evidence"][str(x["team_id"])]
        t = next(t for t in f["teams"] if t["team_id"] == x["team_id"])
        out.append({"cause": f"Demand for {x['team']} rose faster than its roster", "detail": f"{t['needed_shifts']} staff shifts needed, {t['rostered_shifts']} rostered", "evidence_ids": ev[:2] + [f["evidence"][str(x["team_id"])]]})
    if p["away"]:
        out.append({"cause": "Absences remove cover in the same week", "detail": f"{count(len(p['away']))} {are(len(p['away']))} away", "evidence_ids": p["evidence"]["absence"]})
    for x in k["concentration"]:
        out.append({"cause": f"{x['skill']} is held by too few people", "detail": f"{x['tasks']} specialist tasks wait for {x['holders']} certified people", "evidence_ids": k["evidence"]})
    if m["spare"]:
        out.append({"cause": "Spare staff sit in other teams", "detail": f"{names(x['team'] for x in m['spare'])} {'has' if len(m['spare']) == 1 else 'have'} spare capacity", "evidence_ids": m["evidence"]["spare"]})
    return out


@node("Workforce Optimisation", "OPTIMISING", "Check every plan against the rules")
def optimise(ctx: Ctx, s: WorkflowState):
    kinds = [k for k in ("minimal_change", "cost_optimised", "balanced") if not s.valid.get(k)]
    r = ctx.tool("generate_workforce_plans", run_id=s.run_id, kinds=kinds, target_team_ids=s.target_team_ids, enforce={k: v for k, v in s.enforce.items() if k in kinds}, limits=s.limits)
    why = causes(s)
    risks = [f"risk:{s.run_id}:{t}" for t in s.target_team_ids]
    graph().write([(f"plan:{p['plan_id']}", "Recommendation", {"name": f"{p['name']} v{p['version']}", "score": p["score"], "changes": p["metrics"]["changes"], "coverage": p["metrics"]["coverage_affected"], "run_id": s.run_id}) for p in r["plans"]],
                  [(f"plan:{p['plan_id']}", "RECOMMENDATION_ADDRESSES_RISK", x) for p in r["plans"] for x in risks])
    base = r["baseline"]
    findings = [Finding(statement=f"{c['cause']}: {c['detail']}", evidence_ids=c["evidence_ids"], severity="high") for c in why]
    again = f" Round {s.plan_round + 1}: recalculated with the rules the Risk agent reported." if s.enforce else ""
    text = f"Calculated {len(r['plans'])} plan(s) against a do-nothing coverage of {base['coverage_affected']}%." + again
    rep = ctx.report(findings, round(min(s.forecast.confidence, .9), 2), "Plan results depend on the forecast and on the planning assumptions.", "Explain the causes of the imbalance and what the calculated plans have in common.",
                     {"causes": [{k: c[k] for k in ("cause", "detail")} for c in why], "do_nothing": {k: base[k] for k in ("coverage_affected", "overtime_hours", "end_backlog")},
                      "plans": [{"name": p["name"], **{k: p["metrics"][k] for k in ("changes", "coverage_affected", "overtime_hours", "added_cost")}} for p in r["plans"]]}, text,
                     ["Costs depend on the pay rates in the data"], {"causes": why, "plans": r["plans"], "baseline": base})
    return {"optimisation": rep, "plan_ids": s.plan_ids | {p["kind"]: p["plan_id"] for p in r["plans"]}, "plan_round": s.plan_round + 1}


# ------------------------------------------------------------------ 6
@node("Risk and Compliance", "VALIDATING", "Ask a manager to decide")
def risk(ctx: Ctx, s: WorkflowState):
    res, enforce, valid, blocked = [], dict(s.enforce), dict(s.valid), False
    for kind, pid in s.plan_ids.items():
        if s.valid.get(kind):
            continue
        v = ctx.tool("validate_workforce_plan", plan_id=pid)
        valid[kind] = v["passed"]
        enforce[kind] = sorted(set(enforce.get(kind, [])) | set(v["enforce"]))
        res.append({k: v[k] for k in ("plan_id", "kind", "name", "version", "passed", "required_changes", "warnings")} | {"checks_run": len(v["checks"])})
    bad = [r for r in res if not r["passed"]]
    text = f"{len(res) - len(bad)} of {len(res)} plans passed." + (f" Sent back: {names(r['name'] for r in bad)}." if bad else " No demo rule is broken.")
    rep = ctx.report([], .95, "Checks cover the configured demo rules only, not labour law.", "Summarise the risk checks for a manager.", {"results": [{"plan": r["name"], "passed": r["passed"], "problems": r["required_changes"]} for r in res]}, text,
                     ["These are configurable demo rules, not legal advice"], {"results": res})
    retry = bool(bad) and s.plan_round < MAX_PLAN_ROUNDS
    return {"risk": rep, "valid": valid, "enforce": enforce, "_next": "Return failed plans to the optimiser" if retry else "Ask a manager to decide" if any(valid.values()) else "Ask a person to step in"}


# ------------------------------------------------------------------ 7
@node("Human Approval", None, "Wait for the manager")
def request_approval(ctx: Ctx, s: WorkflowState):
    plans = [db.one("SELECT id,kind,name,version,metrics,assumptions,score::float score FROM workforce_plans WHERE id=%s", (pid,)) for k, pid in s.plan_ids.items() if s.valid.get(k)]
    best = max(plans, key=lambda p: (p["score"], p["id"]))
    base, others = s.optimisation.data["baseline"], [p for p in plans if p is not best]
    m = best["metrics"]
    reason = (f"{best['name']} has the highest score ({best['score']} out of 100). It raises coverage in the affected teams from {base['coverage_affected']}% to {m['coverage_affected']}% with {m['changes']} changes, "
              f"and expected overtime falls from {base['overtime_hours']} to {m['overtime_hours']} hours.")
    say = llm.explain("Explain to a manager why this plan is recommended and what the main trade-off against the other plans is.",
                      {"recommended": {"name": best["name"], "score": best["score"], **{k: m[k] for k in ("coverage_affected", "changes", "extra_shifts", "overtime_hours", "added_cost", "max_changes_one_person")}},
                       "others": [{"name": p["name"], "score": p["score"], **{k: p["metrics"][k] for k in ("coverage_affected", "changes", "overtime_hours", "added_cost")}} for p in others],
                       "do_nothing": {k: base[k] for k in ("coverage_affected", "overtime_hours", "added_cost", "end_backlog")}}, reason)
    conf = round(min(r.confidence for r in (s.monitoring, s.skills, s.productivity, s.forecast)), 2)
    warn = [w for r in db.q("SELECT checks FROM risk_assessments WHERE plan_id=%s", (best["id"],)) for w in r["checks"] if w["severity"] == "warning"]
    brief = {"problem": s.monitoring.summary, "findings": [f.model_dump() for r in (s.monitoring, s.skills, s.productivity, s.forecast) for f in r.findings], "causes": s.optimisation.data["causes"],
             "staffing_now": [{k: t[k] for k in ("team", "department", "needed_shifts", "rostered_shifts", "coverage")} for t in s.monitoring.data["short"]],
             "forecast": [{k: t[k] for k in ("team", "total", "total_low", "total_high", "needed_shifts", "rostered_shifts", "coverage", "expected_overtime", "method")} for t in s.forecast.data["teams"] if t["team_id"] in s.target_team_ids],
             "scenarios": s.forecast.data["scenarios"], "baseline": base, "reason": say["text"], "reason_mode": say["mode"], "reason_note": say["note"], "score_weights": tools.opt.WEIGHTS, "confidence": conf,
             "uncertainty": s.forecast.uncertainty, "assumptions": best["assumptions"], "remaining_risks": [w["detail"] for w in warn], "training": s.skills.data["training"],
             "limitations": ["All data is synthetic" if db.one("SELECT mode FROM demo_state")["mode"] == "demo" else "Uploaded data was not checked against the company's own systems", "Rules are demo settings, not legal advice", "No message is sent to anyone"], "manager_limits": s.limits}
    r = ctx.tool("create_approval_request", run_id=s.run_id, recommended_plan_id=best["id"], brief=brief)
    set_status(s.run_id, "WAITING_FOR_APPROVAL")
    return {"request_id": r["request_id"], "approval_round": s.approval_round + 1, "_status": "waiting", "_log": {"summary": say["text"], "narrative_mode": say["mode"], "narrative_note": say["note"], "recommended_plan": best["name"], "request_id": r["request_id"], "confidence": conf, "uncertainty": s.forecast.uncertainty}}


def await_approval(s: WorkflowState) -> dict:
    """Pauses the graph. On resume, the decision is read from the database, never from the resume value."""
    interrupt({"request_id": s.request_id})
    d = db.one("SELECT * FROM approval_decisions WHERE request_id=%s", (s.request_id,))
    if not d:
        raise Refused("resumed without a recorded manager decision")
    set_status(s.run_id, {"approve": "APPROVED", "reject": "REJECTED", "modify": "OPTIMISING"}[d["decision"]], f"Decided by {d['decided_role']}")
    nxt = {"approve": "Apply the approved plan", "reject": "Close without changes", "modify": "Calculate new plans within the manager's limits"}[d["decision"]]
    db.q("UPDATE agent_runs SET status='completed',finished_at=clock_timestamp(),next_step=%s,output=output||%s WHERE run_id=%s AND agent='Human Approval' AND status='waiting'", (nxt, db.J({"decision": d["decision"], "decided_role": d["decided_role"]}), s.run_id))
    out = {"decision_id": d["id"], "decision": d["decision"], "approved_plan_id": d["plan_id"]}
    if d["decision"] == "modify":
        out |= {"limits": d["constraints"], "valid": {}, "plan_ids": {}, "plan_round": 0}
    return out


# ------------------------------------------------------------------ 8
@node("Workforce Execution", "EXECUTING", "Verify against the database")
def execute(ctx: Ctx, s: WorkflowState):
    r = ctx.tool("execute_approved_plan", run_id=s.run_id, decision_id=s.decision_id)
    uid = f"execution:{r['plan_id']}"
    graph().write([(uid, "Execution", {"name": "Execution", "applied": r["applied"], "failed": r["failed"], "attempt": r["attempt"], "run_id": s.run_id})], [(f"approval:{s.request_id}", "APPROVAL_AUTHORISES_EXECUTION", uid)])
    text = f"{r['applied']} change(s) reported as applied, {r['failed']} failed, {r['already_done']} were already in place."
    return {"execution": r, "execution_attempt": r["attempt"], "_log": {**r, "summary": text, "uncertainty": "Reported by the writer; not yet verified.", "confidence": None}}


# ------------------------------------------------------------------ 9
@node("Independent Verification", "VERIFYING", "Record the outcome")
def verify(ctx: Ctx, s: WorkflowState):
    v = ctx.tool("verify_workforce_changes", plan_id=s.approved_plan_id)
    e = ctx.evidence("roster_verification", "plan_assignments", v["record_ids"], "Roster and task records read again after execution", f"{v['checked'] - len(v['mismatches'])} of {v['checked']} approved changes are in the database",
                     "each approved change compared with the current shift or task record; coverage recalculated from the current roster", {"checked": v["checked"], "mismatches": len(v["mismatches"]), "recalculated": v["recalculated"]})
    uid = f"verification:{v['plan_id']}:{v['attempt']}"
    graph().write([(uid, "Verification", {"name": f"Verification {v['attempt']}", "passed": v["passed"], "run_id": s.run_id})], [(f"execution:{v['plan_id']}", "EXECUTION_PRODUCES_VERIFICATION", uid), (f"evidence:{e}", "RECORD_SUPPORTS_FINDING", uid)])
    text = f"All {v['checked']} changes were found in the database." if v["passed"] else f"{len(v['mismatches'])} change(s) reported as applied are missing from the database."
    retry = not v["passed"] and s.execution_attempt < MAX_EXECUTIONS
    return {"verified": v["passed"], "_next": "Record the outcome" if v["passed"] else "Repair the missing changes" if retry else "Ask a person to step in",
            "_log": {**{k: v[k] for k in v if k != "record_ids"}, "summary": text, "confidence": 1.0 if v["passed"] else .99, "uncertainty": "None for record checks; coverage still depends on the forecast.", "evidence_ids": [e]}}


# ------------------------------------------------------------------ 10
@node("Learning and Feedback", None, "Finished")
def learn(ctx: Ctx, s: WorkflowState):
    o = ctx.tool("record_learning_outcome", plan_id=s.approved_plan_id)
    e = ctx.evidence("simulated_outcome", "workload_records", o["record_ids"], "Workload records written by the simulated week", f"Coverage {o['measured']['coverage_affected']}% measured, {o['predicted']['coverage_affected']}% predicted, {o['no_change']['coverage_affected']}% without the plan",
                     "same work-queue calculation for all three, using simulated actual demand and absences", {k: o[k] for k in ("predicted", "measured", "no_change", "errors")}, {"team_ids": o["target_team_ids"]}, "medium")
    uid, n = f"outcome:{s.run_id}", db.one("SELECT max(attempt) n FROM verification_records WHERE plan_id=%s", (s.approved_plan_id,))["n"]
    graph().write([(uid, "LearningOutcome", {"name": "Measured outcome", "success": o["success"], "run_id": s.run_id}), (f"lesson:{s.run_id}", "LearningOutcome", {"name": "Lessons and updated assumptions", "text": " ".join(o["lessons"]), "changes": len(o["assumption_changes"]), "run_id": s.run_id})],
                  [(f"verification:{s.approved_plan_id}:{n}", "VERIFICATION_CONFIRMS_OUTCOME", uid), (f"evidence:{e}", "RECORD_SUPPORTS_FINDING", uid), (uid, "OUTCOME_INFORMS_LEARNING", f"lesson:{s.run_id}")])
    if o["material_difference"]:
        ctx.tool("create_workforce_alert", run_id=s.run_id, team_id=o["target_team_ids"][0], kind="prediction_missed", severity="medium", message="The result differs materially from the prediction. Start a new investigation.", evidence_ids=[e])
    db.q("UPDATE workforce_alerts SET status='resolved' WHERE run_id=%s AND kind='staffing_shortage'", (s.run_id,))
    rep = ctx.report([Finding(statement=x, evidence_ids=[e]) for x in o["lessons"]], .8 if not o["material_difference"] else .5, "One simulated week is a single sample.", "Summarise what was learned, comparing prediction, result and doing nothing.",
                     {"predicted": o["predicted"], "measured": o["measured"], "no_change": o["no_change"], "errors": o["errors"]}, " ".join(o["lessons"]), ["The outcome is simulated, not observed in a real workplace"], o)
    set_status(s.run_id, "COMPLETED")
    return {"learning": rep}


def intervene(s: WorkflowState) -> dict:
    why = "No plan passed the risk checks within the allowed rounds." if not any(s.valid.values()) else "The changes could not be verified after several attempts." if s.verified is False else "Too many rounds of requested changes."
    set_status(s.run_id, "REQUIRES_INTERVENTION", why)
    db.q("UPDATE workflow_runs SET error=%s WHERE id=%s", (why, s.run_id))
    return {}


def close(s: WorkflowState) -> dict:
    if s.issue is False:
        set_status(s.run_id, "COMPLETED", "No problem found")
    return {}
