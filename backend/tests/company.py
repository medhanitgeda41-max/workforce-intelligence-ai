"""An invented hotel, used only by the tests. The app itself never loads it."""
import math
import random
from datetime import date, timedelta

from app.uploads import book

LAST = date.today() - timedelta(days=1)
STAFF = {"Front Desk": (10, "Reception, English", "Call Center", 42, 62), "Housekeeping": (14, "Room cleaning", "", 28, 88), "Call Center": (9, "Phone support, English", "Front Desk", 36, 38), "Maintenance": (6, "Electrical, Plumbing", "", 45, 30)}
FIRST = "Aisha Omar Maria Ravi Lina Samuel Hana Yusuf Priya Daniel Noor Carlos Mei Tariq Sofia Ahmed Grace Bilal Elena Kofi Fatima Jonas Rania Victor Leila Amir Chloe Idris Nadia Peter Salma Oscar Zainab Marco Huda Felix Mona Ivan Dina".split()
LASTN = "Haddad Silva Khan Tesfaye Santos Rahman Mensah Costa Nair Petrov Chen".split()


def staff_rows():
    out, i = [], 0
    for dep, (n, skills, also, pay, _) in STAFF.items():
        for k in range(n):
            out.append([f"H{101 + i}", f"{FIRST[i]} {LASTN[i % 11]}", dep, "", "Supervisor" if k == 0 else "Agent", skills, 48 if dep == "Housekeeping" else 40, pay + (k % 3) * 2, also if k < 4 else ""])
            i += 1
    return out


def work_rows(last=LAST, days=70):
    rnd, out = random.Random(4), []
    for d in range(days):
        day = last - timedelta(days=days - 1 - d)
        for dep, (_, _, _, _, hours) in STAFF.items():
            out.append([day, dep, round(hours * (1 + .25 * math.cos((day.weekday() - 5) / 7 * 2 * math.pi)) * (1 + .001 * d) * rnd.uniform(.94, 1.06), 1)])
    return out


TASKS = [["Repair lobby lights", "Maintenance", "Electrical", 16, 4, "High"], ["Fix leaking pipes floor 3", "Maintenance", "Plumbing", 12, 0, "Urgent"], ["Deep clean ballroom", "Housekeeping", "Room cleaning", 20, 0, "Medium"]]


def company(last=LAST, days=70) -> bytes:
    return book([("Staff List", ["Emp No.", "Full Name", "Dept", "Team", "Designation", "Skills", "Hours per week", "Hourly Rate (AED)", "Cross trained"], staff_rows(), None),
                 ("Work history", ["Date", "Department", "Work hrs"], work_rows(last, days), None),
                 ("Open Tasks", ["Task", "Dept", "Required skill", "Est. hours", "Hours spent", "Priority"], TASKS, None)])


def attendance(day=LAST, skip=()) -> bytes:
    status = lambda i: "Absent" if i % 9 == 4 else "Late" if i % 11 == 3 else "Present"
    return book([("Attendance", ["Employee ID", "Name", "Department", "Date", "Status"], [[r[0], r[1], r[2], day, status(i)] for i, r in enumerate(staff_rows())], None)])
