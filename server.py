"""GreenDesk v5.0 Final — Enterprise Crowd, Ticketing & Gate Operations Suite.
Zero external dependencies (Python 3 standard library only).
Run: python server.py
"""
import csv
import io
import json
import os
import re
import secrets
import socket
import sqlite3
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(ROOT, "static")
DB_PATH = os.path.join(ROOT, "greendesk.db")

VALID_STATUSES = ("registered", "present", "exited", "absent", "flagged")
VALID_TIERS = ("General", "VIP", "Volunteer", "Speaker")
VALID_EVENT_STATUSES = ("live", "upcoming", "closed")

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/register": ("register.html", "text/html; charset=utf-8"),
    "/register.html": ("register.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def generate_pass_code(conn: sqlite3.Connection) -> str:
    for _ in range(30):
        code = f"GD-{secrets.randbelow(900000) + 100000}"
        if not conn.execute("SELECT 1 FROM participants WHERE pass_code = ?", (code,)).fetchone():
            return code
    return f"GD-{secrets.token_hex(4).upper()}"


def ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
    if col not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


def init_db() -> None:
    with db() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                date TEXT NOT NULL,
                venue TEXT DEFAULT 'Main Convention Grounds',
                capacity INTEGER NOT NULL DEFAULT 10000,
                zones TEXT DEFAULT 'Main Arena,VIP Lounge,Backstage',
                gates TEXT DEFAULT 'Gate 1 - North,Gate 2 - Main,Gate 3 - VIP,Help Desk',
                ticket_price INTEGER NOT NULL DEFAULT 0,
                description TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'live'
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS participants (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pass_code TEXT UNIQUE,
                name TEXT NOT NULL,
                contact TEXT DEFAULT '',
                department TEXT DEFAULT '',
                year TEXT DEFAULT '',
                tier TEXT NOT NULL DEFAULT 'General',
                zone TEXT NOT NULL DEFAULT 'Main Arena',
                event_id INTEGER,
                status TEXT NOT NULL DEFAULT 'registered',
                payment_status TEXT NOT NULL DEFAULT 'PAID',
                amount_paid INTEGER NOT NULL DEFAULT 0,
                gate TEXT DEFAULT '',
                checked_in_at TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created TEXT DEFAULT CURRENT_TIMESTAMP
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS scan_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                participant_id INTEGER,
                pass_code TEXT NOT NULL,
                event_id INTEGER,
                gate TEXT NOT NULL,
                action TEXT NOT NULL,
                operator TEXT DEFAULT 'Gate Operator',
                detail TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )"""
        )

        # Safe auto-migrations for any previous database version
        ensure_column(conn, "events", "venue", "TEXT DEFAULT 'Main Convention Grounds'")
        ensure_column(conn, "events", "capacity", "INTEGER NOT NULL DEFAULT 10000")
        ensure_column(conn, "events", "zones", "TEXT DEFAULT 'Main Arena,VIP Lounge,Backstage'")
        ensure_column(conn, "events", "gates", "TEXT DEFAULT 'Gate 1 - North,Gate 2 - Main,Gate 3 - VIP,Help Desk'")
        ensure_column(conn, "events", "ticket_price", "INTEGER NOT NULL DEFAULT 0")
        ensure_column(conn, "events", "status", "TEXT NOT NULL DEFAULT 'live'")

        ensure_column(conn, "participants", "pass_code", "TEXT")
        ensure_column(conn, "participants", "tier", "TEXT NOT NULL DEFAULT 'General'")
        ensure_column(conn, "participants", "zone", "TEXT NOT NULL DEFAULT 'Main Arena'")
        ensure_column(conn, "participants", "event_id", "INTEGER")
        ensure_column(conn, "participants", "payment_status", "TEXT NOT NULL DEFAULT 'PAID'")
        ensure_column(conn, "participants", "amount_paid", "INTEGER NOT NULL DEFAULT 0")
        ensure_column(conn, "participants", "gate", "TEXT DEFAULT ''")
        ensure_column(conn, "participants", "checked_in_at", "TEXT DEFAULT ''")
        ensure_column(conn, "participants", "notes", "TEXT DEFAULT ''")

        missing = conn.execute(
            "SELECT id FROM participants WHERE pass_code IS NULL OR pass_code = ''"
        ).fetchall()
        for r in missing:
            conn.execute(
                "UPDATE participants SET pass_code = ? WHERE id = ?",
                (generate_pass_code(conn), r["id"]),
            )

        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_p_pass ON participants(pass_code)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_p_ev_status ON participants(event_id, status)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_p_gate ON participants(gate)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_p_checkin ON participants(checked_in_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_logs_ev_time ON scan_logs(event_id, created_at DESC)")

        if conn.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"] == 0:
            today = datetime.now().strftime("%Y-%m-%d")
            conn.execute(
                """INSERT INTO events (name, date, venue, capacity, zones, gates, ticket_price, description, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    "Zephyr Annual Tech & Cultural Summit",
                    today,
                    "Central Convention Grounds",
                    10000,
                    "Main Arena,VIP Lounge,Innovation Expo,Backstage",
                    "Gate 1 - North,Gate 2 - Main,Gate 3 - VIP,Gate 4 - East,Help Desk",
                    299,
                    "Flagship 10,000-capacity campus festival with multi-gate QR entry.",
                    "live",
                ),
            )


class CommandHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def send_bytes(self, code: int, data: bytes, ctype: str, extra_headers=None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, code: int, payload) -> None:
        self.send_bytes(
            code,
            json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        try:
            obj = json.loads(self.rfile.read(n).decode("utf-8"))
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}

    def log_scan(self, conn, pid, code, eid, gate, action, operator, detail="") -> None:
        conn.execute(
            """INSERT INTO scan_logs (participant_id, pass_code, event_id, gate, action, operator, detail, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (pid, code, eid, gate, action, operator or "Gate Operator", detail, now_str()),
        )

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)

        if path in STATIC_FILES:
            fname, ctype = STATIC_FILES[path]
            fpath = os.path.join(STATIC_DIR, fname)
            if not os.path.isfile(fpath):
                return self.send_json(404, {"error": f"Missing {fname} inside static/"})
            with open(fpath, "rb") as f:
                return self.send_bytes(200, f.read(), ctype)

        if path == "/api/events":
            with db() as conn:
                rows = conn.execute(
                    """SELECT e.*,
                              COUNT(p.id) AS registered,
                              COALESCE(SUM(CASE WHEN p.status='present' THEN 1 ELSE 0 END), 0) AS present,
                              COALESCE(SUM(CASE WHEN p.status='exited' THEN 1 ELSE 0 END), 0) AS exited,
                              COALESCE(SUM(CASE WHEN p.status='flagged' THEN 1 ELSE 0 END), 0) AS flagged,
                              COALESCE(SUM(p.amount_paid), 0) AS revenue
                       FROM events e
                       LEFT JOIN participants p ON p.event_id = e.id
                       GROUP BY e.id
                       ORDER BY CASE e.status WHEN 'live' THEN 0 WHEN 'upcoming' THEN 1 ELSE 2 END, e.date ASC, e.id DESC"""
                ).fetchall()
            return self.send_json(200, [dict(r) for r in rows])

        if path == "/api/overview":
            event_id = qs.get("event_id", [""])[0].strip()
            with db() as conn:
                ev = None
                if event_id.isdigit():
                    ev = conn.execute("SELECT * FROM events WHERE id = ?", (int(event_id),)).fetchone()
                if not ev:
                    ev = conn.execute(
                        "SELECT * FROM events ORDER BY CASE status WHEN 'live' THEN 0 ELSE 1 END, id ASC LIMIT 1"
                    ).fetchone()

                eid = ev["id"] if ev else None
                capacity = int(ev["capacity"]) if ev else 10000
                where = "WHERE event_id = ?" if eid else ""
                params = (eid,) if eid else ()

                c = conn.execute(
                    f"""SELECT COUNT(*) AS total,
                               COALESCE(SUM(CASE WHEN status='present' THEN 1 ELSE 0 END), 0) AS present,
                               COALESCE(SUM(CASE WHEN status='exited' THEN 1 ELSE 0 END), 0) AS exited,
                               COALESCE(SUM(CASE WHEN status='registered' THEN 1 ELSE 0 END), 0) AS pending,
                               COALESCE(SUM(CASE WHEN status='flagged' THEN 1 ELSE 0 END), 0) AS flagged,
                               COALESCE(SUM(amount_paid), 0) AS revenue
                        FROM participants {where}""",
                    params,
                ).fetchone()

                t15 = (datetime.now() - timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S")
                if eid:
                    r15 = conn.execute(
                        "SELECT COUNT(*) AS n FROM participants WHERE event_id = ? AND status IN ('present','exited') AND checked_in_at >= ?",
                        (eid, t15),
                    ).fetchone()["n"]
                else:
                    r15 = conn.execute(
                        "SELECT COUNT(*) AS n FROM participants WHERE status IN ('present','exited') AND checked_in_at >= ?",
                        (t15,),
                    ).fetchone()["n"]

                gates = conn.execute(
                    f"""SELECT COALESCE(NULLIF(gate, ''), 'Unassigned') AS gate, COUNT(*) AS count
                        FROM participants
                        {where + ' AND' if where else 'WHERE'} status IN ('present','exited')
                        GROUP BY COALESCE(NULLIF(gate, ''), 'Unassigned')
                        ORDER BY count DESC""",
                    params,
                ).fetchall()

                tiers = conn.execute(
                    f"""SELECT tier,
                               COUNT(*) AS total,
                               COALESCE(SUM(CASE WHEN status='present' THEN 1 ELSE 0 END), 0) AS present
                        FROM participants {where}
                        GROUP BY tier ORDER BY total DESC""",
                    params,
                ).fetchall()

                hourly = conn.execute(
                    f"""SELECT substr(checked_in_at, 12, 2) AS hour, COUNT(*) AS count
                        FROM participants
                        {where + ' AND' if where else 'WHERE'} status IN ('present','exited') AND length(checked_in_at) >= 13
                        GROUP BY substr(checked_in_at, 12, 2)
                        ORDER BY hour ASC""",
                    params,
                ).fetchall()

                present = c["present"]
                occ = round((present / capacity) * 100, 1) if capacity > 0 else 0.0
                return self.send_json(
                    200,
                    {
                        "event": dict(ev) if ev else None,
                        "capacity": capacity,
                        "total_registered": c["total"],
                        "present": present,
                        "exited": c["exited"],
                        "pending": c["pending"],
                        "flagged": c["flagged"],
                        "revenue": c["revenue"],
                        "remaining_capacity": max(0, capacity - present),
                        "occupancy_pct": occ,
                        "velocity_15m": r15,
                        "velocity_per_min": round(r15 / 15.0, 1),
                        "gates": [dict(r) for r in gates],
                        "tiers": [dict(r) for r in tiers],
                        "hourly": [dict(r) for r in hourly],
                    },
                )

        if path == "/api/participants":
            q = qs.get("q", [""])[0].strip()
            status = qs.get("status", ["all"])[0].strip()
            tier = qs.get("tier", ["all"])[0].strip()
            event_id = qs.get("event_id", [""])[0].strip()
            page = max(1, int(qs.get("page", ["1"])[0])) if qs.get("page", ["1"])[0].isdigit() else 1
            limit = min(200, max(10, int(qs.get("limit", ["50"])[0]))) if qs.get("limit", ["50"])[0].isdigit() else 50
            offset = (page - 1) * limit

            clauses, params = [], []
            if event_id.isdigit():
                clauses.append("p.event_id = ?")
                params.append(int(event_id))
            if status in VALID_STATUSES:
                clauses.append("p.status = ?")
                params.append(status)
            if tier in VALID_TIERS:
                clauses.append("p.tier = ?")
                params.append(tier)
            if q:
                like = f"%{q}%"
                clauses.append("(p.pass_code LIKE ? OR p.name LIKE ? OR p.contact LIKE ? OR p.department LIKE ?)")
                params.extend([like, like, like, like])

            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            with db() as conn:
                total_rows = conn.execute(f"SELECT COUNT(*) AS n FROM participants p {where_sql}", params).fetchone()["n"]
                rows = conn.execute(
                    f"""SELECT p.*, e.name AS event_name
                        FROM participants p LEFT JOIN events e ON e.id = p.event_id
                        {where_sql} ORDER BY p.id DESC LIMIT ? OFFSET ?""",
                    [*params, limit, offset],
                ).fetchall()

            return self.send_json(
                200,
                {
                    "items": [dict(r) for r in rows],
                    "total": total_rows,
                    "page": page,
                    "limit": limit,
                    "total_pages": max(1, (total_rows + limit - 1) // limit),
                },
            )

        if path == "/api/logs":
            event_id = qs.get("event_id", [""])[0].strip()
            q = qs.get("q", [""])[0].strip()
            limit = min(200, max(10, int(qs.get("limit", ["60"])[0]))) if qs.get("limit", ["60"])[0].isdigit() else 60
            clauses, params = [], []
            if event_id.isdigit():
                clauses.append("l.event_id = ?")
                params.append(int(event_id))
            if q:
                like = f"%{q}%"
                clauses.append("(l.pass_code LIKE ? OR l.gate LIKE ? OR l.action LIKE ? OR l.detail LIKE ? OR p.name LIKE ?)")
                params.extend([like, like, like, like, like])
            where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
            with db() as conn:
                rows = conn.execute(
                    f"""SELECT l.*, p.name AS participant_name, p.tier AS participant_tier
                        FROM scan_logs l LEFT JOIN participants p ON p.id = l.participant_id
                        {where_sql} ORDER BY l.id DESC LIMIT ?""",
                    [*params, limit],
                ).fetchall()
            return self.send_json(200, [dict(r) for r in rows])

        if path == "/api/participants/template.csv":
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow(["name", "contact", "department", "year", "tier", "zone", "notes"])
            w.writerow(["Aarav Sharma", "aarav.sharma@college.edu", "AIML", "1st", "General", "Main Arena", ""])
            w.writerow(["Ananya Iyer", "9876543210", "Computer Science", "2nd", "VIP", "VIP Lounge", "Keynote Guest"])
            return self.send_bytes(
                200,
                buf.getvalue().encode("utf-8"),
                "text/csv; charset=utf-8",
                {"Content-Disposition": 'attachment; filename="greendesk_template.csv"'},
            )

        if path == "/api/export.csv":
            event_id = qs.get("event_id", [""])[0].strip()
            where_sql = "WHERE p.event_id = ?" if event_id.isdigit() else ""
            params = (int(event_id),) if event_id.isdigit() else ()
            with db() as conn:
                rows = conn.execute(
                    f"""SELECT p.pass_code, p.name, p.contact, p.department, p.year, p.tier, p.zone,
                               e.name AS event_name, p.status, p.payment_status, p.amount_paid,
                               p.gate, p.checked_in_at, p.notes, p.created
                        FROM participants p LEFT JOIN events e ON e.id = p.event_id
                        {where_sql} ORDER BY p.id ASC""",
                    params,
                ).fetchall()
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow([
                "Pass Code", "Name", "Contact", "Department", "Year", "Tier", "Zone",
                "Event", "Status", "Payment", "Amount Paid", "Gate", "Checked In At", "Notes", "Registered At"
            ])
            for r in rows:
                w.writerow([
                    r["pass_code"], r["name"], r["contact"], r["department"], r["year"],
                    r["tier"], r["zone"], r["event_name"] or "", r["status"],
                    r["payment_status"], r["amount_paid"], r["gate"] or "",
                    r["checked_in_at"] or "", r["notes"] or "", r["created"] or ""
                ])
            return self.send_bytes(
                200,
                buf.getvalue().encode("utf-8"),
                "text/csv; charset=utf-8",
                {"Content-Disposition": 'attachment; filename="greendesk_full_report.csv"'},
            )

        self.send_json(404, {"error": "Endpoint not found"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        data = self.read_json()

        if path == "/api/scan":
            raw_code = (data.get("pass_code") or "").strip().upper()
            gate = (data.get("gate") or "Gate 1 - Main").strip()
            operator = (data.get("operator") or "Gate Operator").strip()
            mode = (data.get("mode") or "ENTRY").strip().upper()
            req_ev = data.get("event_id")
            req_ev = int(req_ev) if str(req_ev or "").isdigit() else None

            if not raw_code:
                return self.send_json(400, {"outcome": "INVALID", "message": "Empty credential code"})

            with db() as conn:
                conn.execute("BEGIN IMMEDIATE")
                p = conn.execute(
                    """SELECT p.*, e.name AS event_name
                       FROM participants p LEFT JOIN events e ON e.id = p.event_id
                       WHERE UPPER(p.pass_code) = ? OR UPPER(p.contact) = ?""",
                    (raw_code, raw_code),
                ).fetchone()

                if not p:
                    self.log_scan(conn, None, raw_code, req_ev, gate, "INVALID_PASS", operator, "Unrecognized code")
                    return self.send_json(404, {"outcome": "INVALID", "message": f"Credential '{raw_code}' not found."})

                pd = dict(p)
                if req_ev and pd["event_id"] and int(pd["event_id"]) != req_ev:
                    self.log_scan(conn, pd["id"], pd["pass_code"], req_ev, gate, "WRONG_EVENT", operator, f"Belongs to {pd.get('event_name')}")
                    return self.send_json(
                        409,
                        {"outcome": "WRONG_EVENT", "participant": pd, "message": f"Pass is for '{pd.get('event_name')}'."},
                    )

                if pd["status"] == "flagged":
                    self.log_scan(conn, pd["id"], pd["pass_code"], pd["event_id"], gate, "FLAGGED", operator, pd.get("notes") or "Security Hold")
                    return self.send_json(
                        403,
                        {"outcome": "FLAGGED", "participant": pd, "message": f"SECURITY HOLD: {pd.get('notes') or 'Refer to Help Desk.'}"},
                    )

                # EXIT MODE (Live Venue Headcount Management)
                if mode == "EXIT":
                    if pd["status"] != "present":
                        return self.send_json(
                            409,
                            {"outcome": "DUPLICATE", "participant": pd, "message": "Attendee is not currently marked inside venue."},
                        )
                    ts = now_str()
                    conn.execute("UPDATE participants SET status = 'exited', gate = ? WHERE id = ?", (gate, pd["id"]))
                    pd["status"] = "exited"
                    self.log_scan(conn, pd["id"], pd["pass_code"], pd["event_id"], gate, "CHECK_OUT_OK", operator, f"Exited via {gate}")
                    return self.send_json(200, {"outcome": "EXITED", "participant": pd, "message": f"EXIT LOGGED · {pd['name']} left via {gate}"})

                # ENTRY MODE
                if pd["status"] == "present":
                    fg = pd.get("gate") or "Unknown Gate"
                    ft = pd.get("checked_in_at") or "earlier"
                    self.log_scan(conn, pd["id"], pd["pass_code"], pd["event_id"], gate, "DUPLICATE_BLOCKED", operator, f"First entered at {fg} ({ft})")
                    return self.send_json(
                        409,
                        {"outcome": "DUPLICATE", "participant": pd, "message": f"ALREADY INSIDE · First scanned at {fg} ({ft})"},
                    )

                ts = now_str()
                conn.execute(
                    "UPDATE participants SET status = 'present', gate = ?, checked_in_at = ? WHERE id = ?",
                    (gate, ts, pd["id"]),
                )
                pd["status"] = "present"
                pd["gate"] = gate
                pd["checked_in_at"] = ts
                self.log_scan(conn, pd["id"], pd["pass_code"], pd["event_id"], gate, "CHECK_IN_OK", operator, f"{pd['tier']} · {pd['zone']}")
                return self.send_json(
                    200,
                    {"outcome": "APPROVED", "participant": pd, "message": f"ACCESS GRANTED · {pd['tier']} ({pd['zone']})"},
                )

        if path == "/api/events":
            name = (data.get("name") or "").strip()
            date = (data.get("date") or "").strip()
            venue = (data.get("venue") or "Main Convention Grounds").strip()
            zones = (data.get("zones") or "Main Arena,VIP Lounge,Backstage").strip()
            gates = (data.get("gates") or "Gate 1 - North,Gate 2 - Main,Gate 3 - VIP,Help Desk").strip()
            description = (data.get("description") or "").strip()
            status = data.get("status") if data.get("status") in VALID_EVENT_STATUSES else "live"
            capacity = max(10, int(data.get("capacity") or 10000)) if str(data.get("capacity") or "10000").isdigit() else 10000
            ticket_price = max(0, int(data.get("ticket_price") or 0)) if str(data.get("ticket_price") or "0").isdigit() else 0

            if not name or not date:
                return self.send_json(400, {"error": "Event title and date are required"})

            with db() as conn:
                cur = conn.execute(
                    """INSERT INTO events (name, date, venue, capacity, zones, gates, ticket_price, description, status)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (name, date, venue, capacity, zones, gates, ticket_price, description, status),
                )
                row = conn.execute("SELECT * FROM events WHERE id = ?", (cur.lastrowid,)).fetchone()
            return self.send_json(201, dict(row))

        if path == "/api/participants":
            name = (data.get("name") or "").strip()
            if not name:
                return self.send_json(400, {"error": "Full name is required"})
            contact = (data.get("contact") or "").strip()
            department = (data.get("department") or "").strip()
            year = (data.get("year") or "").strip()
            tier = data.get("tier") if data.get("tier") in VALID_TIERS else "General"
            zone = (data.get("zone") or ("VIP Lounge" if tier in ("VIP", "Speaker") else "Main Arena")).strip()
            notes = (data.get("notes") or "").strip()
            payment_status = (data.get("payment_status") or "PAID").strip().upper()
            try:
                amount_paid = max(0, int(data.get("amount_paid") or 0))
            except ValueError:
                amount_paid = 0

            event_id = int(data["event_id"]) if str(data.get("event_id") or "").isdigit() else None
            auto_checkin = bool(data.get("auto_checkin"))
            gate = (data.get("gate") or "Walk-In Desk").strip()

            with db() as conn:
                if not event_id:
                    ev = conn.execute("SELECT id FROM events ORDER BY id ASC LIMIT 1").fetchone()
                    event_id = ev["id"] if ev else None
                pass_code = generate_pass_code(conn)
                status = "present" if auto_checkin else "registered"
                ts = now_str() if auto_checkin else ""
                egate = gate if auto_checkin else ""

                cur = conn.execute(
                    """INSERT INTO participants
                       (pass_code, name, contact, department, year, tier, zone, event_id, status, payment_status, amount_paid, gate, checked_in_at, notes)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (pass_code, name, contact, department, year, tier, zone, event_id, status, payment_status, amount_paid, egate, ts, notes),
                )
                pid = cur.lastrowid
                if auto_checkin:
                    self.log_scan(conn, pid, pass_code, event_id, egate, "CHECK_IN_OK", "Desk Operator", "Walk-in instant entry")
                row = conn.execute(
                    "SELECT p.*, e.name AS event_name FROM participants p LEFT JOIN events e ON e.id = p.event_id WHERE p.id = ?",
                    (pid,),
                ).fetchone()
            return self.send_json(201, dict(row))

        if path == "/api/participants/bulk":
            csv_text = data.get("csv_text") or ""
            event_id = int(data["event_id"]) if str(data.get("event_id") or "").isdigit() else None
            if not csv_text.strip():
                return self.send_json(400, {"error": "CSV data is empty"})

            reader = csv.DictReader(io.StringIO(csv_text.strip()))
            inserted, skipped = 0, 0
            with db() as conn:
                if not event_id:
                    ev = conn.execute("SELECT id FROM events ORDER BY id ASC LIMIT 1").fetchone()
                    event_id = ev["id"] if ev else None
                conn.execute("BEGIN IMMEDIATE")
                for raw in reader:
                    r = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
                    name = r.get("name") or r.get("full name") or ""
                    if not name:
                        skipped += 1
                        continue
                    tier = r.get("tier") if r.get("tier") in VALID_TIERS else "General"
                    pcode = r.get("pass_code") or generate_pass_code(conn)
                    try:
                        conn.execute(
                            """INSERT INTO participants
                               (pass_code, name, contact, department, year, tier, zone, event_id, status, payment_status, notes)
                               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'registered', 'PAID', ?)""",
                            (
                                pcode,
                                name,
                                r.get("contact") or r.get("email") or r.get("phone") or "",
                                r.get("department") or r.get("dept") or "",
                                r.get("year") or "",
                                tier,
                                r.get("zone") or "Main Arena",
                                event_id,
                                r.get("notes") or "",
                            ),
                        )
                        inserted += 1
                    except sqlite3.IntegrityError:
                        skipped += 1
            return self.send_json(201, {"inserted": inserted, "skipped": skipped})

        if path == "/api/demo-seed":
            event_id = int(data["event_id"]) if str(data.get("event_id") or "").isdigit() else None
            count = min(2500, max(50, int(data.get("count") or 500))) if str(data.get("count") or "500").isdigit() else 500
            fnames = ["Aarav", "Vivaan", "Aditya", "Arjun", "Reyansh", "Ananya", "Diya", "Saanvi", "Kiara", "Riya", "Rohan", "Siddharth", "Pranav", "Shruti", "Sneha", "Nikhil", "Karan", "Meera"]
            lnames = ["Sharma", "Verma", "Patel", "Kulkarni", "Joshi", "Deshmukh", "Nair", "Iyer", "Reddy", "Gupta", "Singh", "Chavan", "Shinde", "Mehta", "Sawant", "Jadhav", "Pawar", "Rao"]
            depts = ["AIML", "Computer Science", "IT", "Electronics", "Mechanical", "Civil", "Data Science"]
            years = ["1st", "2nd", "3rd", "4th"]

            with db() as conn:
                ev = conn.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone() if event_id else conn.execute("SELECT * FROM events ORDER BY id ASC LIMIT 1").fetchone()
                eid = ev["id"] if ev else None
                ev_gates = [g.strip() for g in (ev["gates"] if ev and ev["gates"] else "Gate 1 - North,Gate 2 - Main,Gate 3 - VIP").split(",") if g.strip()]
                base_price = int(ev["ticket_price"] or 0) if ev else 0

                conn.execute("BEGIN IMMEDIATE")
                now_dt = datetime.now()
                for i in range(count):
                    fn, ln = fnames[secrets.randbelow(len(fnames))], lnames[secrets.randbelow(len(lnames))]
                    roll = secrets.randbelow(100)
                    tier, zone, mult = ("General", "Main Arena", 1) if roll < 76 else (("VIP", "VIP Lounge", 2) if roll < 90 else (("Volunteer", "Backstage", 0) if roll < 97 else ("Speaker", "VIP Lounge", 0)))
                    sr = secrets.randbelow(100)
                    if sr < 60:
                        status = "present"
                        gate = ev_gates[secrets.randbelow(len(ev_gates))]
                        ts = (now_dt - timedelta(minutes=secrets.randbelow(240))).strftime("%Y-%m-%d %H:%M:%S")
                    elif sr < 95:
                        status, gate, ts = "registered", "", ""
                    elif sr < 98:
                        status, gate, ts = "exited", ev_gates[0], (now_dt - timedelta(minutes=20)).strftime("%Y-%m-%d %H:%M:%S")
                    else:
                        status, gate, ts = "flagged", "", ""

                    pcode = generate_pass_code(conn)
                    cur = conn.execute(
                        """INSERT INTO participants
                           (pass_code, name, contact, department, year, tier, zone, event_id, status, payment_status, amount_paid, gate, checked_in_at, notes)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'PAID', ?, ?, ?, ?)""",
                        (
                            pcode,
                            f"{fn} {ln}",
                            f"{fn.lower()}.{ln.lower()}{secrets.randbelow(99)}@campus.edu",
                            depts[secrets.randbelow(len(depts))],
                            years[secrets.randbelow(len(years))],
                            tier,
                            zone,
                            eid,
                            status,
                            base_price * mult,
                            gate,
                            ts,
                            "Flagged at gate" if status == "flagged" else "",
                        ),
                    )
                    if status == "present" and i % 10 == 0:
                        conn.execute(
                            """INSERT INTO scan_logs (participant_id, pass_code, event_id, gate, action, operator, detail, created_at)
                               VALUES (?, ?, ?, ?, 'CHECK_IN_OK', 'Gate Scanner', ?, ?)""",
                            (cur.lastrowid, pcode, eid, gate, f"{tier} · {zone}", ts),
                        )
            return self.send_json(201, {"seeded": count})

        self.send_json(404, {"error": "Endpoint not found"})

    def do_PATCH(self) -> None:
        path = urlparse(self.path).path
        data = self.read_json()

        m = re.fullmatch(r"/api/participants/(\d+)", path)
        if m:
            pid = int(m.group(1))
            status = (data.get("status") or "").strip()
            gate = (data.get("gate") or "Control Desk").strip()
            if status not in VALID_STATUSES:
                return self.send_json(400, {"error": "Invalid status"})
            with db() as conn:
                row = conn.execute("SELECT * FROM participants WHERE id = ?", (pid,)).fetchone()
                if not row:
                    return self.send_json(404, {"error": "Participant not found"})
                ts = now_str() if status == "present" else (row["checked_in_at"] if status != "registered" else "")
                ng = gate if status == "present" else (row["gate"] if status != "registered" else "")
                conn.execute("UPDATE participants SET status = ?, gate = ?, checked_in_at = ? WHERE id = ?", (status, ng, ts, pid))
                self.log_scan(conn, pid, row["pass_code"], row["event_id"], gate, "MANUAL_OVERRIDE", "Command Desk", f"Set to {status.upper()}")
                updated = conn.execute("SELECT * FROM participants WHERE id = ?", (pid,)).fetchone()
            return self.send_json(200, dict(updated))

        ev_m = re.fullmatch(r"/api/events/(\d+)", path)
        if ev_m:
            eid = int(ev_m.group(1))
            with db() as conn:
                ev = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
                if not ev:
                    return self.send_json(404, {"error": "Event not found"})
                gates = (data.get("gates") if data.get("gates") is not None else ev["gates"]).strip()
                zones = (data.get("zones") if data.get("zones") is not None else ev["zones"]).strip()
                status = data.get("status") if data.get("status") in VALID_EVENT_STATUSES else ev["status"]
                capacity = max(10, int(data["capacity"])) if str(data.get("capacity") or "").isdigit() else ev["capacity"]
                conn.execute(
                    "UPDATE events SET gates = ?, zones = ?, status = ?, capacity = ? WHERE id = ?",
                    (gates, zones, status, capacity, eid),
                )
                updated = conn.execute("SELECT * FROM events WHERE id = ?", (eid,)).fetchone()
            return self.send_json(200, dict(updated))

        self.send_json(404, {"error": "Endpoint not found"})

    def do_DELETE(self) -> None:
        path = urlparse(self.path).path
        m = re.fullmatch(r"/api/participants/(\d+)", path)
        if m:
            with db() as conn:
                conn.execute("DELETE FROM participants WHERE id = ?", (int(m.group(1)),))
            return self.send_json(200, {"deleted": int(m.group(1))})

        ev_m = re.fullmatch(r"/api/events/(\d+)", path)
        if ev_m:
            eid = int(ev_m.group(1))
            with db() as conn:
                conn.execute("DELETE FROM participants WHERE event_id = ?", (eid,))
                conn.execute("DELETE FROM scan_logs WHERE event_id = ?", (eid,))
                conn.execute("DELETE FROM events WHERE id = ?", (eid,))
            return self.send_json(200, {"deleted": eid})

        self.send_json(404, {"error": "Endpoint not found"})

    def log_message(self, format: str, *args) -> None:
        pass


if __name__ == "__main__":
    init_db()
    lan_ip = get_lan_ip()
    print("=" * 68)
    print("  GREENDESK v5.0 FINAL — CROWD, TICKETING & GATE COMMAND SUITE")
    print("=" * 68)
    print("  Control Desk URL        : http://localhost:8000")
    print(f"  Gate Scanner LAN URL    : http://{lan_ip}:8000")
    print(f"  Public Registration URL : http://{lan_ip}:8000/register")
    print("  Press Ctrl+C to stop server.")
    print("=" * 68)
    ThreadingHTTPServer(("0.0.0.0", 8000), CommandHandler).serve_forever()