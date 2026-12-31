"""The fictional organisation and its hidden demand process (simulation only).

The agents never import this module. They only see database records. `actual_demand`
is the simulator's ground truth for the week after a plan is executed, which is why
the forecast can genuinely be wrong.
"""
from datetime import date
import zlib
import numpy as np

ORG = "Dubai Operations Group"
DEPARTMENTS = [
    (1, "CS", "Customer Service", 62000), (2, "LO", "Logistics", 56000),
    (3, "FM", "Facilities Management", 52000), (4, "AD", "Administration and Records", 46000),
    (5, "TO", "Technical Operations", 64000), (6, "FP", "Finance and Procurement", 46000)]
# id, code, name, dept, {shift: heads}, utilisation, open 7 days, roles, base rate, main skills
TEAMS = [
    (1, "CS-CC", "Contact Centre", 1, {"Morning": 6, "Afternoon": 5, "Night": 3}, .90, True, ("Contact Centre Agent", "Senior Agent"), 42, (1, 2)),
    (2, "CS-SD", "Service Desk", 1, {"Morning": 6, "Afternoon": 5}, .88, True, ("Service Desk Analyst", "Senior Analyst"), 46, (2, 4)),
    (3, "LO-DI", "Dispatch", 2, {"Morning": 5, "Afternoon": 4, "Night": 3}, .85, True, ("Dispatcher", "Shift Controller"), 44, (6, 5)),
    (4, "LO-FL", "Fleet Coordination", 2, {"Morning": 5, "Afternoon": 4}, .83, True, ("Fleet Coordinator", "Fleet Planner"), 45, (7, 5)),
    (5, "FM-MT", "Maintenance", 3, {"Morning": 6, "Afternoon": 5}, .85, True, ("Maintenance Technician", "Lead Technician"), 43, (8, 9)),
    (6, "FM-SS", "Site Services", 3, {"Morning": 6, "Afternoon": 4}, .82, True, ("Site Services Officer", "Site Supervisor"), 38, (9, 12)),
    (7, "AD-DP", "Document Processing", 4, {"Morning": 7, "Afternoon": 5}, .78, False, ("Document Officer", "Records Specialist"), 38, (10, 11)),
    (8, "AD-OS", "Office Support", 4, {"Morning": 6, "Afternoon": 4}, .76, False, ("Office Coordinator", "Senior Coordinator"), 39, (11, 12)),
    (9, "TO-FE", "Field Engineering", 5, {"Morning": 6, "Afternoon": 5}, .85, True, ("Field Engineer", "Senior Engineer"), 58, (14, 8)),
    (10, "TO-SS", "Systems Support", 5, {"Morning": 6, "Afternoon": 4}, .84, True, ("Systems Specialist", "Senior Specialist"), 57, (13, 4)),
    (11, "FP-AP", "Accounts Processing", 6, {"Morning": 9}, .84, False, ("Accounts Officer", "Senior Accountant"), 48, (15, 10)),
    (12, "FP-PR", "Procurement", 6, {"Morning": 8}, .81, False, ("Procurement Officer", "Contracts Specialist"), 52, (16, 11))]
SKILLS = [
    (1, "CUST", "Customer communication", False), (2, "CRM", "CRM platform", False),
    (3, "COMP", "Complaint resolution", True), (4, "TRIAGE", "Technical triage", True),
    (5, "ROUTE", "Route planning", False), (6, "DISP", "Dispatch control", True),
    (7, "FLEET", "Fleet coordination", False), (8, "MECH", "Mechanical maintenance", True),
    (9, "SITE", "Site inspection", False), (10, "DATA", "Data validation", False),
    (11, "DOC", "Document management", False), (12, "SCHED", "Scheduling", False),
    (13, "NET", "Network support", True), (14, "FIELD", "Field diagnostics", True),
    (15, "ACC", "Accounts processing", False), (16, "PROC", "Contract management", True)]
TEAM_REQUIREMENTS = {1: [(1, 2), (2, 2)], 2: [(2, 3)], 3: [(6, 3)], 4: [(7, 2)], 5: [(8, 3)], 6: [(9, 2)],
                     7: [(10, 2)], 8: [(11, 2)], 9: [(14, 3)], 10: [(13, 3)], 11: [(15, 3)], 12: [(16, 3)]}
PROJECTS = [(1, "PRJ-ONB", "Customer Onboarding Wave", 1), (2, "PRJ-SLA", "Service Level Recovery", 1),
            (3, "PRJ-RTE", "Route Refresh", 2), (4, "PRJ-PMT", "Preventive Maintenance", 3),
            (5, "PRJ-ARC", "Records Digitisation", 4), (6, "PRJ-NET", "Network Upgrade", 5),
            (7, "PRJ-INV", "Invoice Clean-up", 6)]
START_HOUR = {"Morning": 7, "Afternoon": 14, "Night": 22}
WEEKDAY = np.array([1.07, 1.04, 1.0, .99, .97, .95, .98])
HISTORY_DAYS, SURGE_DAYS = 84, 10
SURGE = {1: 1.42, 2: 1.26, 7: .62, 8: .68}       # crisis multipliers by team id
P = 0.8125                                        # productive share of a paid hour


def base_demand(team) -> float:
    """Average daily work, in hours, on an open day."""
    heads, util, open7 = sum(team[4].values()), team[5], team[6]
    return heads * (5 / 7 if open7 else 1) * 8 * P * util


def day_demand(team, d: date, rng, factor: float = 1.0) -> float:
    if not team[6] and d.weekday() >= 5:
        return 0.0
    w = WEEKDAY[d.weekday()] if team[6] else 1.0
    return float(max(0, base_demand(team) * w * factor * rng.normal(1, .045)))


def surge_factor(team_id: int, days_before_anchor: int, crisis: bool) -> float:
    """Ramps in over the first 4 days of the surge window, then stays at full level."""
    if not crisis or team_id not in SURGE or days_before_anchor > SURGE_DAYS:
        return 1.0
    ramp = min(1.0, (SURGE_DAYS - days_before_anchor + 1) / 4)
    return 1 + (SURGE[team_id] - 1) * ramp


def actual_demand(team, days: list[date], crisis: bool, run_id: str) -> list[float]:
    rng = np.random.default_rng(zlib.crc32(f"{run_id}:{team[0]}".encode()))
    level = rng.normal(1.0, .03)
    return [day_demand(team, d, rng, surge_factor(team[0], 0, crisis) * level) for d in days]


def continued_demand(last_week: list[float], team_id: int, run_id: str) -> list[float]:
    """For an uploaded company the simulator has no hidden process, so it continues last week's
    demand with its own random level and daily noise. The forecast never sees these figures."""
    rng = np.random.default_rng(zlib.crc32(f"{run_id}:{team_id}".encode()))
    level = rng.normal(1.0, .05)
    return [float(max(0, d * level * rng.normal(1, .06))) for d in last_week]


def actual_absences(employee_ids: list[int], run_id: str) -> list[tuple[int, int]]:
    """(employee, day index) pairs who unexpectedly miss a shift: about 1% of person-days."""
    rng = np.random.default_rng(zlib.crc32(f"{run_id}:absence".encode()))
    return [(e, d) for e in sorted(employee_ids) for d in range(7) if rng.random() < .01]
