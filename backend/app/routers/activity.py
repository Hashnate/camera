"""Manager views for office-PC activity: register PCs, list them, and read per-employee active-vs-idle time.

These are dashboard endpoints for signed-in users, so they go through the usual permission table (app.permissions):
reading activity needs reports.view; registering or removing a PC needs setup.manage. Employees (EMPLOYEE role)
can't reach these at all. Raw window content is never exposed beyond aggregate active/idle minutes.
"""

from datetime import date, datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.activity_tokens import create_device
from app.database import get_db, utcnow
from app.errors import ApiError
from app.models import ActivityDevice, ActivityWindow, Employee, RecognitionEvent
from app.office_time import OFFICE_TZ, iso, local_date, office_time_utc, office_today
from app.permissions import Perm
from app.security import AuthUser, current_user, json_body, require_perm

router = APIRouter(prefix="/api/activity", tags=["activity"])

reports = require_perm(Perm.REPORTS_VIEW)
setup = require_perm(Perm.SETUP_MANAGE)
MAX_RANGE_DAYS = 92

# Anti-evasion (spacebar wedge / mouse jiggler / auto-clicker) heuristics. These NEVER look at content; they only
# compare the shape of the activity with the camera's "was at the desk" signal and with what a human day looks like.
AUTOMATION_RUN_MIN = 120      # a continuous run of 100%-active, same-app, unlocked minutes this long looks automated
ABSENCE_MIN_ACTIVE_MIN = 60   # only consider "active but not seen" once there is at least this much active time
ABSENCE_SEEN_RATIO = 0.15     # ...and the camera saw them in fewer than this fraction of the active minutes


def _find_employee(db: Session, code: str) -> Employee:
    emp = db.scalar(select(Employee).where(func.upper(Employee.employee_code) == (code or "").strip().upper()))
    if emp is None:
        raise ApiError(404, f"No employee with code '{code}'")
    return emp


def _device_json(d: ActivityDevice) -> dict:
    return {
        "id": d.id,
        "label": d.label,
        "hostname": d.hostname,
        "employeeCode": d.employee.employee_code if d.employee else None,
        "employeeName": d.employee.full_name if d.employee else None,
        "os": d.os,
        "agentVersion": d.agent_version,
        "lastSeenAt": iso(d.last_seen_at),
        "noticeAckAt": iso(d.notice_ack_at),
        "isActive": d.revoked_at is None,
        "createdAt": iso(d.created_at),
    }


@router.get("/devices")
def list_devices(db: Session = Depends(get_db), user: AuthUser = Depends(reports)):
    rows = db.scalars(select(ActivityDevice).order_by(ActivityDevice.created_at)).all()
    return {"success": True, "data": [_device_json(d) for d in rows]}


@router.post("/devices")
def register_device(body: dict = Depends(json_body), db: Session = Depends(get_db), user: AuthUser = Depends(setup)):
    """Register one office PC. Returns the device token ONCE -- copy it into that PC's agent config."""
    emp = _find_employee(db, body["employeeCode"]) if body.get("employeeCode") else None
    device, raw = create_device(
        db,
        label=body.get("label", ""),
        employee=emp,
        hostname=body.get("hostname"),
        enrolled_by_id=user.id,
    )
    if body.get("noticeAck"):  # the employee acknowledged the monitoring policy at install time
        device.notice_ack_at = utcnow()
    db.commit()
    data = _device_json(device)
    data["token"] = raw  # shown only here, never again
    return {"success": True, "data": data}


@router.patch("/devices/{device_id}")
def update_device(device_id: str, body: dict = Depends(json_body), db: Session = Depends(get_db), user: AuthUser = Depends(setup)):
    """Re-assign the PC to a different employee, rename it, or record the monitoring-notice acknowledgement."""
    d = db.get(ActivityDevice, device_id)
    if d is None or d.revoked_at is not None:
        raise ApiError(404, "No such device")
    if "label" in body and str(body["label"]).strip():
        d.label = str(body["label"]).strip()[:80]
    if "employeeCode" in body:
        d.employee_id = _find_employee(db, body["employeeCode"]).id if body["employeeCode"] else None
    if body.get("noticeAck"):
        d.notice_ack_at = utcnow()
    db.commit()
    return {"success": True, "data": _device_json(d)}


@router.post("/devices/{device_id}/revoke")
def revoke_device(device_id: str, db: Session = Depends(get_db), user: AuthUser = Depends(setup)):
    d = db.get(ActivityDevice, device_id)
    if d is None:
        raise ApiError(404, "No such device")
    d.revoked_at = d.revoked_at or utcnow()
    db.commit()
    return {"success": True, "data": _device_json(d)}


def _range(frm: str | None, to: str | None) -> tuple[date, date]:
    if not frm or not to:
        raise ApiError(400, "from and to are required (YYYY-MM-DD, office dates)")
    try:
        start, end = date.fromisoformat(frm), date.fromisoformat(to)
    except ValueError:
        raise ApiError(400, "from and to must be YYYY-MM-DD")
    if end < start:
        raise ApiError(400, "to must be on or after from")
    if (end - start).days + 1 > MAX_RANGE_DAYS:
        raise ApiError(400, f"The range is limited to {MAX_RANGE_DAYS} days")
    return start, end


def _automation_run_minutes(windows: list) -> int:
    """Longest unbroken run of pegged (100%-active), unlocked, same-foreground-app minutes, in whole minutes.

    `windows` is a list of (window_start, window_seconds, active_seconds, locked, app). A stuck key or a jiggler
    produces exactly this -- a long run of maxed-out activity in one app with the screen never locked -- whereas a
    real person switches apps, pauses and locks the screen. Content is never inspected; only this coarse shape.
    """
    best = run = 0
    prev_end = None
    run_app = None
    for ws, secs, active, locked, app in windows:
        pegged = (not locked) and secs > 0 and active >= secs
        adjacent = prev_end is not None and abs((ws - prev_end).total_seconds()) <= 10
        if pegged and adjacent and app == run_app:
            run += secs
        elif pegged:
            run, run_app = secs, app
        else:
            run, run_app = 0, None
        best = max(best, run)
        prev_end = ws + timedelta(seconds=secs)
    return int(best // 60)


TOP_APPS = 12

# App -> productivity category. We only know the app NAME (never window titles/URLs, by design), so this is an
# approximation: browsers and anything unknown are "neutral" because we can't tell work from leisure inside them.
# A future Settings page can override this; for now it's a sensible default the dashboard labels as adjustable.
PRODUCTIVE_APPS = frozenset({
    "code", "antigravityide", "cursor", "pycharm", "pycharm64", "idea", "idea64", "webstorm", "clion", "rider",
    "devenv", "sublime_text", "atom", "excel", "winword", "powerpnt", "onenote", "outlook", "teams", "ms-teams",
    "slack", "notion", "obsidian", "acrobat", "acrord32", "photoshop", "illustrator", "figma", "xd", "postman",
    "insomnia", "dbeaver", "sqldeveloper", "ssms", "powershell", "pwsh", "cmd", "windowsterminal", "wt", "wsl",
    "putty", "mobaxterm", "node", "python", "docker", "zoom",
})
DISTRACTING_APPS = frozenset({
    "steam", "spotify", "discord", "vlc", "wmplayer", "netflix", "epicgameslauncher", "battle.net", "whatsapp",
    "telegram", "signal", "messenger", "minecraft", "roblox", "leagueclient", "valorant", "csgo", "gta5",
})


def _categorize(app) -> str:
    if not app:
        return "neutral"
    a = str(app).lower()
    if a in PRODUCTIVE_APPS:
        return "productive"
    if a in DISTRACTING_APPS:
        return "distracting"
    return "neutral"


def _build_insights(out: list, schedule, apps: list, productivity: dict, today_local) -> dict:
    """Plain-language verdict inputs: utilization vs schedule, punctuality, peak hour, flags, productivity."""
    today_iso = today_local.isoformat()
    active_total = sum(d["activeSeconds"] for d in out) / 60
    seen_total = sum(d["seenMinutes"] for d in out)
    past_working = [d for d in out if d["isWorkingDay"] and d["date"] < today_iso]
    expected_past = sum(d["expectedMinutes"] for d in past_working)
    active_past = sum(d["activeSeconds"] for d in past_working) / 60
    starts = []
    for d in out:
        if d["isWorkingDay"] and d["firstActiveAt"]:
            try:
                t = datetime.fromisoformat(d["firstActiveAt"])
                starts.append(t.hour * 60 + t.minute)
            except Exception:
                pass
    avg_start = None
    if starts:
        m = round(sum(starts) / len(starts))
        avg_start = f"{m // 60:02d}:{m % 60:02d}"
    hourly_total = [0.0] * 24
    for d in out:
        for h in range(24):
            hourly_total[h] += d["hourly"][h]
    peak_hour = max(range(24), key=lambda h: hourly_total[h]) if any(hourly_total) else None
    flagged_days = sum(1 for d in out if d["activeButAbsent"] or d["automationSuspected"] or d["shortDay"])
    return {
        "activeMinutesTotal": round(active_total, 1),
        "seenMinutesTotal": seen_total,
        "expectedMinutesPast": expected_past,
        "utilizationPct": round(100 * active_past / expected_past) if expected_past else None,
        "avgStart": avg_start,
        "scheduleStart": schedule["startTime"] if schedule else None,
        "peakHour": peak_hour,
        "flaggedDays": flagged_days,
        "productivePct": productivity["productivePct"],
        "distractingMinutes": productivity["distractingMinutes"],
        "topApps": [a["app"] for a in apps[:3]],
    }


def _schedule_info(emp: Employee):
    """(schedule dict or None, expected minutes/day, set of working ISO weekdays) from the employee's schedule."""
    ws = emp.work_schedule
    if ws is None:
        return None, 0, set()
    try:
        sh, sm = (int(x) for x in ws.start_time.split(":"))
        eh, em = (int(x) for x in ws.end_time.split(":"))
        expected = max(0, (eh * 60 + em) - (sh * 60 + sm))
    except Exception:
        expected = 0
    try:
        working = {int(d) for d in (ws.working_days or "").split(",") if d.strip()}
    except Exception:
        working = set()
    schedule = {
        "name": ws.name,
        "startTime": ws.start_time,
        "endTime": ws.end_time,
        "workingDays": sorted(working),
        "expectedMinutes": expected,
    }
    return schedule, expected, working


@router.get("/employees/{code}/summary")
def employee_summary(
    code: str,
    frm: str = Query(..., alias="from", description="office date YYYY-MM-DD"),
    to: str = Query(..., description="office date YYYY-MM-DD"),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(reports),
):
    """Per-day active-vs-idle minutes for one employee, from the activity agent on their PC(s).

    `activeMinutes` is time with keyboard/mouse input; `coveredMinutes` is how much of the day the agent reported
    at all (so you can tell "idle" from "PC off / agent not running"). Pair this with camera desk-presence: at the
    desk (camera) + input (agent) is the strong "actually working" signal.
    """
    emp = _find_employee(db, code)
    start, end = _range(frm, to)
    schedule, expected_min, working_days = _schedule_info(emp)
    # office-local day range -> naive-UTC bounds [lo, hi)
    lo = office_time_utc(start, "00:00")
    hi = office_time_utc(end + timedelta(days=1), "00:00")

    rows = db.execute(
        select(
            ActivityWindow.window_start,
            ActivityWindow.window_seconds,
            ActivityWindow.active_seconds,
            ActivityWindow.locked,
            ActivityWindow.foreground_app,
            ActivityWindow.mouse_events,
        ).where(
            ActivityWindow.employee_id == emp.id,
            ActivityWindow.window_start >= lo,
            ActivityWindow.window_start < hi,
        )
    ).all()

    # Camera cross-check: the office-local minutes the cameras actually saw this employee (face matches). A spacebar
    # wedge or mouse jiggler can make the PC look active but cannot put a face at the desk, so "active but not seen"
    # is the strong tell. Sightings are ~every 30 s while visible, so we count distinct minutes seen, per day.
    seen_at_rows = db.scalars(
        select(RecognitionEvent.seen_at).where(
            RecognitionEvent.employee_id == emp.id,
            RecognitionEvent.seen_at >= lo,
            RecognitionEvent.seen_at < hi,
        )
    ).all()

    # bucket by office-local date
    days: dict[str, dict] = {}
    cur = start
    while cur <= end:
        days[cur.isoformat()] = {
            "date": cur.isoformat(),
            "activeSeconds": 0,
            "coveredSeconds": 0,
            "mouseEvents": 0,
            "firstActiveAt": None,
            "lastActiveAt": None,
            "_windows": [],
            "_seen": set(),
            "_hourly": [0] * 24,
        }
        cur += timedelta(days=1)

    for seen_at in seen_at_rows:
        loc = seen_at.replace(tzinfo=timezone.utc).astimezone(OFFICE_TZ)
        d = days.get(loc.date().isoformat())
        if d is not None:
            d["_seen"].add(loc.strftime("%H:%M"))

    app_secs: dict[str, int] = {}
    for window_start, window_seconds, active_seconds, locked, app, mouse_events in rows:
        loc = window_start.replace(tzinfo=timezone.utc).astimezone(OFFICE_TZ)
        d = days.get(loc.date().isoformat())
        if d is None:
            continue
        d["coveredSeconds"] += window_seconds
        d["activeSeconds"] += active_seconds
        d["mouseEvents"] += mouse_events
        d["_hourly"][loc.hour] += active_seconds
        d["_windows"].append((window_start, window_seconds, active_seconds, locked, app))
        if active_seconds > 0:
            at = iso(window_start)
            if d["firstActiveAt"] is None or window_start < d["_first_raw"]:
                d["firstActiveAt"], d["_first_raw"] = at, window_start
            if d["lastActiveAt"] is None or window_start > d["_last_raw"]:
                d["lastActiveAt"], d["_last_raw"] = at, window_start
            if app:
                app_secs[app] = app_secs.get(app, 0) + active_seconds

    today_local = office_today()
    out = []
    for iso_date, d in days.items():
        d.pop("_first_raw", None)
        d.pop("_last_raw", None)
        windows = sorted(d.pop("_windows"), key=lambda w: w[0])
        seen_minutes = len(d.pop("_seen"))
        hourly = d.pop("_hourly")
        active_minutes = d["activeSeconds"] / 60
        covered_minutes = d["coveredSeconds"] / 60
        run_minutes = _automation_run_minutes(windows)
        day_date = date.fromisoformat(iso_date)
        is_working = day_date.isoweekday() in working_days
        d["activeMinutes"] = round(active_minutes, 1)
        d["coveredMinutes"] = round(covered_minutes, 1)
        d["idleMinutes"] = round(max(0.0, covered_minutes - active_minutes), 1)
        d["seenMinutes"] = seen_minutes
        d["hourly"] = [round(s / 60, 1) for s in hourly]  # active minutes per hour, index 0..23
        d["longestActiveRunMinutes"] = run_minutes
        d["isWorkingDay"] = is_working
        d["expectedMinutes"] = expected_min if is_working else 0
        # Soft warning: an improbably long, flat, single-app active run (stuck key / jiggler / auto-clicker).
        d["automationSuspected"] = run_minutes >= AUTOMATION_RUN_MIN
        # Strong flag: a lot of "active" time while the camera barely saw the person at all.
        d["activeButAbsent"] = (
            active_minutes >= ABSENCE_MIN_ACTIVE_MIN and seen_minutes < max(10, active_minutes * ABSENCE_SEEN_RATIO)
        )
        # Past scheduled day where the PC was on far less than the scheduled hours (covered = agent reporting).
        # Today is skipped because it is still in progress.
        d["shortDay"] = bool(
            is_working and day_date < today_local and expected_min and d["coveredSeconds"] > 0
            and covered_minutes < expected_min * 0.5
        )
        out.append(d)

    prod = {"productive": 0, "neutral": 0, "distracting": 0}
    apps = []
    for a, s in sorted(app_secs.items(), key=lambda kv: kv[1], reverse=True):
        cat = _categorize(a)
        prod[cat] += s
        if len(apps) < TOP_APPS:
            apps.append({"app": a, "minutes": round(s / 60, 1), "category": cat})
    cat_total = sum(prod.values())
    productivity = {
        "productiveMinutes": round(prod["productive"] / 60, 1),
        "neutralMinutes": round(prod["neutral"] / 60, 1),
        "distractingMinutes": round(prod["distracting"] / 60, 1),
        "productivePct": round(100 * prod["productive"] / cat_total) if cat_total else None,
    }
    insights = _build_insights(out, schedule, apps, productivity, today_local)

    return {
        "success": True,
        "data": {
            "employeeCode": emp.employee_code,
            "fullName": emp.full_name,
            "from": start.isoformat(),
            "to": end.isoformat(),
            "schedule": schedule,
            "apps": apps,
            "productivity": productivity,
            "insights": insights,
            "days": out,
        },
    }


@router.get("/live")
def live(db: Session = Depends(get_db), user: AuthUser = Depends(reports)):
    """Who is active right now, across every registered PC. Active = input within the last few minutes.

    State per PC: active (recent input), idle (reporting but no input), away (screen locked), offline (no recent
    report / PC off / agent not running). Content is never exposed -- only the activity state and foreground app.
    """
    now = utcnow()
    fresh_after = now - timedelta(minutes=10)
    # Latest window per device (PostgreSQL DISTINCT ON), newest first.
    latest = db.execute(
        select(
            ActivityWindow.device_id,
            ActivityWindow.window_start,
            ActivityWindow.window_seconds,
            ActivityWindow.active_seconds,
            ActivityWindow.foreground_app,
            ActivityWindow.locked,
        )
        .distinct(ActivityWindow.device_id)
        .order_by(ActivityWindow.device_id, ActivityWindow.window_start.desc())
    ).all()
    by_device = {r.device_id: r for r in latest}

    devices = db.scalars(
        select(ActivityDevice).where(ActivityDevice.revoked_at.is_(None)).order_by(ActivityDevice.label)
    ).all()

    out = []
    for dev in devices:
        w = by_device.get(dev.id)
        state, app, active_s, win_s = "offline", None, 0, 60
        last_at = None
        if w is not None:
            last_at = iso(w.window_start)
            win_s = w.window_seconds
            end_at = w.window_start + timedelta(seconds=w.window_seconds)
            if end_at < fresh_after:
                state = "offline"  # no recent report
            elif w.locked:
                state = "away"
            elif w.active_seconds > 0:
                state, app, active_s = "active", w.foreground_app, w.active_seconds
            else:
                state = "idle"
        out.append(
            {
                "deviceId": dev.id,
                "label": dev.label,
                "employeeCode": dev.employee.employee_code if dev.employee else None,
                "employeeName": dev.employee.full_name if dev.employee else None,
                "state": state,
                "app": app,
                "activeSeconds": active_s,
                "windowSeconds": win_s,
                "lastAt": last_at,
            }
        )
    rank = {"active": 0, "idle": 1, "away": 2, "offline": 3}
    out.sort(key=lambda r: (rank.get(r["state"], 9), r["label"]))
    return {"success": True, "data": {"at": iso(now), "devices": out}}


@router.get("/team")
def team(
    frm: str = Query(..., alias="from", description="office date YYYY-MM-DD"),
    to: str = Query(..., description="office date YYYY-MM-DD"),
    db: Session = Depends(get_db),
    user: AuthUser = Depends(reports),
):
    """Every monitored employee over a range: active/idle/seen, utilization vs schedule, productivity and flags.

    One screen to see who is working and who isn't, instead of opening each person. Monitored = has an assigned
    (non-removed) activity device, plus anyone who reported activity in the range.
    """
    start, end = _range(frm, to)
    lo = office_time_utc(start, "00:00")
    hi = office_time_utc(end + timedelta(days=1), "00:00")
    today_local = office_today()

    win = (ActivityWindow.window_start >= lo, ActivityWindow.window_start < hi)
    past_hi = min(hi, office_time_utc(today_local, "00:00"))  # exclude today (in progress) from utilization

    agg = {
        r[0]: {"active": r[1] or 0, "covered": r[2] or 0, "mouse": r[3] or 0}
        for r in db.execute(
            select(
                ActivityWindow.employee_id,
                func.sum(ActivityWindow.active_seconds),
                func.sum(ActivityWindow.window_seconds),
                func.sum(ActivityWindow.mouse_events),
            ).where(ActivityWindow.employee_id.isnot(None), *win).group_by(ActivityWindow.employee_id)
        ).all()
    }

    active_past = {
        r[0]: r[1] or 0
        for r in db.execute(
            select(ActivityWindow.employee_id, func.sum(ActivityWindow.active_seconds))
            .where(ActivityWindow.employee_id.isnot(None), ActivityWindow.window_start >= lo, ActivityWindow.window_start < past_hi)
            .group_by(ActivityWindow.employee_id)
        ).all()
    }

    prod_by_emp: dict = {}
    for emp_id, app, act in db.execute(
        select(ActivityWindow.employee_id, ActivityWindow.foreground_app, func.sum(ActivityWindow.active_seconds))
        .where(ActivityWindow.employee_id.isnot(None), *win)
        .group_by(ActivityWindow.employee_id, ActivityWindow.foreground_app)
    ).all():
        p = prod_by_emp.setdefault(emp_id, {"productive": 0, "neutral": 0, "distracting": 0})
        p[_categorize(app)] += act or 0

    seen_by_emp = {
        r[0]: r[1] or 0
        for r in db.execute(
            select(
                RecognitionEvent.employee_id,
                func.count(func.distinct(func.date_trunc("minute", RecognitionEvent.seen_at))),
            ).where(RecognitionEvent.seen_at >= lo, RecognitionEvent.seen_at < hi).group_by(RecognitionEvent.employee_id)
        ).all()
    }

    last_by_emp = {
        r[0]: r[1]
        for r in db.execute(
            select(ActivityWindow.employee_id, func.max(ActivityWindow.window_start))
            .where(ActivityWindow.employee_id.isnot(None), *win).group_by(ActivityWindow.employee_id)
        ).all()
    }

    assigned = set(
        db.scalars(
            select(ActivityDevice.employee_id).where(
                ActivityDevice.revoked_at.is_(None), ActivityDevice.employee_id.isnot(None)
            )
        ).all()
    )
    emp_ids = set(agg) | assigned
    if not emp_ids:
        return {"success": True, "data": {"from": start.isoformat(), "to": end.isoformat(), "employees": []}}

    rows = []
    for emp in db.scalars(select(Employee).where(Employee.id.in_(emp_ids))).all():
        a = agg.get(emp.id, {"active": 0, "covered": 0, "mouse": 0})
        active_min = a["active"] / 60
        covered_min = a["covered"] / 60
        seen_min = seen_by_emp.get(emp.id, 0)
        _, expected_min, working = _schedule_info(emp)
        exp_total = 0
        if expected_min and working:
            dd = start
            while dd <= end:
                if dd.isoweekday() in working and dd < today_local:
                    exp_total += expected_min
                dd += timedelta(days=1)
        p = prod_by_emp.get(emp.id, {"productive": 0, "neutral": 0, "distracting": 0})
        ptot = sum(p.values())
        rows.append({
            "employeeCode": emp.employee_code,
            "fullName": emp.full_name,
            "activeMinutes": round(active_min, 1),
            "idleMinutes": round(max(0.0, covered_min - active_min), 1),
            "seenMinutes": seen_min,
            "mouseEvents": int(a["mouse"]),
            "expectedMinutes": exp_total,
            "utilizationPct": round(100 * (active_past.get(emp.id, 0) / 60) / exp_total) if exp_total else None,
            "productivePct": round(100 * p["productive"] / ptot) if ptot else None,
            "lastActiveAt": iso(last_by_emp[emp.id]) if last_by_emp.get(emp.id) else None,
            "activeButAbsent": bool(active_min >= ABSENCE_MIN_ACTIVE_MIN and seen_min < max(10, active_min * ABSENCE_SEEN_RATIO)),
            "hasData": emp.id in agg,
        })
    rows.sort(key=lambda r: r["activeMinutes"], reverse=True)
    return {"success": True, "data": {"from": start.isoformat(), "to": end.isoformat(), "employees": rows}}
