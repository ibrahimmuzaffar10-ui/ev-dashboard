"""Emanant Visuals live dashboard server (stdlib only).

Run:  python3 server.py            -> http://localhost:8787
Data: tracker_data.json (same folder). Every change is backed up and logged.
"""
import json, os, shutil, datetime, threading, re, subprocess, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import html as _html, tempfile
import evenv
import db, docstore, evtime, mailer

HERE = os.path.dirname(os.path.abspath(__file__))
# Data lives outside the repo (EV_DATA_DIR); the repo holds code only.
DATA_DIR = os.path.expanduser(os.environ.get("EV_DATA_DIR", HERE))
DATA_PATH = os.path.join(DATA_DIR, "tracker_data.json")
TEMPLATE = os.path.join(HERE, "dashboard_template.html")
BACKUPS = os.path.join(DATA_DIR, "backups")
PAY_PATH = os.path.join(DATA_DIR, "payments.json")
PORT = int(os.environ.get("EV_PORT", "8787"))
HOST = os.environ.get("EV_HOST", "127.0.0.1")
LOCK = threading.Lock()
# Mail settings are only needed where mail is sent (the Mac). The cloud never sends mail itself.
OWN_EMAIL = os.environ.get("EV_ICLOUD_LOGIN", "") if db.CLOUD else evenv.need("EV_ICLOUD_LOGIN")
FROM_EMAIL = os.environ.get("EV_FROM_EMAIL", "") if db.CLOUD else evenv.need("EV_FROM_EMAIL")  # business address (iCloud+ custom domain); login stays the Apple ID email

def send_mail(to, subject, body, in_reply_to=None, attachments=()):
    """JSON mode: send now from Eman's iCloud. Cloud mode: queue it in the outbox, in the same
    transaction as this request's save (the Mac sender sends it). Returns the Message-ID."""
    files = mailer.read_files(attachments)
    if db.CLOUD:
        return db.outbox_enqueue(to or mailer.SELF, subject, body, in_reply_to, files)
    return mailer.send(mailer.build(to, subject, body, in_reply_to, files))

# ---------------- contracts ----------------
VENV_PY = os.path.expanduser(os.environ.get("EV_PYTHON", "~/.hermes/venvs/ev/bin/python"))
if db.CLOUD and not os.path.exists(VENV_PY):
    import sys as _sys
    VENV_PY = _sys.executable          # Vercel: the function's own Python has python-docx + reportlab
CDIR = os.path.join(HERE, "contracts")
EVDOCS = docstore.docs_root(os.path.expanduser(os.environ.get("EV_DOCS_DIR", "~/Documents/Emanant Visuals")))
# Contract wording (prices, payment details) is NOT in git: it lives in EV_CONTRACT_CONTENT_DIR.
CONTENT_DIR = os.path.expanduser(os.environ.get("EV_CONTRACT_CONTENT_DIR", ""))
SERVED_DIR = os.path.expanduser(os.environ.get("EV_SERVED_DIR", os.path.join(CDIR, "served")))

def privacy_options_html():
    opts = evenv.as_list("EV_PRIVACY_OPTIONS") or ["Standard usage"]
    return "".join(f"<option>{_html.escape(o)}</option>" for o in opts)
DRAFTS, SIGNED, QDIR = (os.path.join(EVDOCS, x) for x in ("Contract Drafts", "Signed Contracts", "Questionnaires"))
MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
def pretty(dt):
    try: y, m, dd = map(int, str(dt)[:10].split("-")); return f"{MON[m-1]} {dd}, {y}"
    except Exception: return str(dt or "")
def fmt_money(v):
    return f"${float(v):,.2f}".replace(".00", "")

def money(v):
    try: v = float(v); return f"${v:,.0f}" if v == int(v) else f"${v:,.2f}"
    except Exception: return str(v or "")
def _ord(n): return f"{n}{'th' if 11 <= n % 100 <= 13 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"
def date_span(dates):
    """'Nov 21st 2026' or 'Dec 20th - 23rd 2026' or 'Dec 31st 2026 - Jan 2nd 2027'"""
    ds = sorted(datetime.date.fromisoformat(x) for x in dates if x)
    if not ds: return ""
    a, b = ds[0], ds[-1]
    if a == b: return f"{MON[a.month-1]} {_ord(a.day)} {a.year}"
    if a.year != b.year: return f"{MON[a.month-1]} {_ord(a.day)} {a.year} - {MON[b.month-1]} {_ord(b.day)} {b.year}"
    if a.month != b.month: return f"{MON[a.month-1]} {_ord(a.day)} - {MON[b.month-1]} {_ord(b.day)} {a.year}"
    return f"{MON[a.month-1]} {_ord(a.day)} - {_ord(b.day)} {a.year}"
def doc_name(terms):
    """Ibrahim's convention: 'Emanant Visuals – <Client> – <dates>' (+ city, ST if outside Houston)."""
    f = terms["fields"]; who = (f.get("client_names") or f.get("first_names") or "Client").strip()
    span = date_span([x.get("date") for x in terms.get("days", [])])
    city = (f.get("city_state") or "").strip()
    houston = (not city) or city.lower().startswith("houston")
    name = f"Emanant Visuals – {who} – {span}" + ("" if houston else f" – {city}")
    return re.sub(r'[/\\:*?"<>|]', "-", name).strip(" –")
def render(kind, fill, out):
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = os.path.join(tempfile.gettempdir(), f".fill_{os.getpid()}_{time.time_ns()}.json")
    json.dump(fill, open(tmp, "w"))
    try:
        if kind == "contract":
            cmd = [VENV_PY, os.path.join(CDIR, "render_contract.py"), "--content", "contract_final_content", "--name", "x", "--clean", "--fill", tmp, "--out", out]
        else:
            cmd = [VENV_PY, os.path.join(CDIR, "render_questionnaire.py"), "--fill", tmp, "--out", out]
        cdir = docstore.content_dir(CONTENT_DIR)
        paths = [cdir] if cdir else []
        import sys as _sys
        if os.path.realpath(VENV_PY) == os.path.realpath(_sys.executable):
            # same Python as this server (Vercel): python-docx/reportlab sit beside the function, not in
            # site-packages, so hand the renderer this process's paths. Never for a different Python.
            paths += [p for p in _sys.path if p]
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(paths)) if paths else None
        r = subprocess.run(cmd, cwd=CDIR, capture_output=True, text=True, timeout=120, env=env)
        if r.returncode != 0: raise RuntimeError(r.stderr[-400:])
    finally:
        os.remove(tmp)
    return [out + ".pdf", out + ".docx"]
def sign_by_date(today_, event_dates):
    """7 days from today, unless the first event is sooner: then the day before the event (never before today)."""
    sb = today_ + datetime.timedelta(days=7)
    ds = sorted(datetime.date.fromisoformat(str(x)[:10]) for x in event_dates if x)
    if ds and ds[0] - datetime.timedelta(days=1) < sb:
        sb = max(today_, ds[0] - datetime.timedelta(days=1))
    return sb.isoformat()
_MONTHS_RE = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
def booking_days(lead):
    """Every event day of a booking: contract days, else the dates written in the event text, else the event date."""
    t = lead.get("contract_terms") or {}
    ds = [x.get("date") for x in t.get("days") or [] if x.get("date")]
    if not ds:
        y = int(str(lead.get("event") or evtime.today_ct().isoformat())[:4])
        ds = _dates_in(re.sub(r"\((?:was|originally)[^)]*\)", "", lead.get("event_text") or "", flags=re.I), y) + ([lead["event"]] if lead.get("event") else [])
    return sorted(set(ds))
def contract_label(data, ext, lead):
    """Label for an uploaded contract: the booking day(s) its text mentions, e.g. "Jan 2, 2027" (11/29: a multi-day
    booking can have one contract per event). Matched on month + day against the booking's own days, so a typo'd
    year ("2-27") still lands on the right day. "" when nothing matches (photos, or no date in the text)."""
    if ext != ".pdf": return ""
    try:
        import io, pypdf
        txt = " ".join((pg.extract_text() or "") for pg in pypdf.PdfReader(io.BytesIO(data)).pages[:6])
    except Exception:
        return ""
    days = booking_days(lead); found = []
    def money_date(m):     # a payment / issue / sign-by date on the same line, not an event day
        line = txt[txt.rfind("\n", 0, m.start()) + 1:m.start()][-50:]
        return re.search(r"(due|payment|before|signing|issued|sign-by|expires|deposit|retainer)\b", line, re.I)
    for m in re.finditer(_MONTHS_RE + r"\s+(\d{1,2})(?!\d)", txt, re.I):
        if money_date(m): continue
        mo, dd = _MONTHS[m.group(1).lower()[:3]], int(m.group(2))
        for x in days:
            if int(x[5:7]) == mo and int(x[8:10]) == dd and x not in found: found.append(x)
    for m in re.finditer(r"\b(\d{1,2})/(\d{1,2})/(\d{2,4})\b", txt):
        if money_date(m): continue
        for x in days:
            if int(x[5:7]) == int(m.group(1)) and int(x[8:10]) == int(m.group(2)) and x not in found: found.append(x)
    if not found: return ""
    found.sort()
    fmt = lambda x: f"{MON[int(x[5:7]) - 1]} {int(x[8:10])}, {x[:4]}"
    return fmt(found[0]) if len(found) == 1 else f"{fmt(found[0])} – {fmt(found[-1])}" if len(found) > 3 else " · ".join(fmt(x) for x in found)
def build_fill(terms):
    f = dict(terms["fields"]); days = terms.get("days", []); plan = terms.get("plan", [])
    f["privacy_option"] = re.sub(r"\s*\(\+?\$[^)]*\)", "", str(f.get("privacy_option") or "")).strip() or "Standard usage"   # fee only under Add-ons; no tier = standard
    if not str(f.get("rep_name") or "").strip(): f["rep_name"] = os.environ.get("EV_REP_NAME", "")   # Eman's side comes pre-signed
    f["rep_presign"] = bool(str(f.get("rep_name") or "").strip())
    f["issue_date"] = pretty(terms["issue"]); f["sign_by_date"] = pretty(terms["sign_by"])
    try: f["offer_days"] = (datetime.date.fromisoformat(terms["sign_by"]) - datetime.date.fromisoformat(terms["issue"])).days
    except Exception: pass
    f["event_dates"] = " · ".join(f"{pretty(d['date'])}" + (f" ({d['event']})" if d.get("event") else "") for d in days)
    if days:
        f.setdefault("start_time", days[0].get("start", "")); f.setdefault("end_time", days[0].get("end", ""))
        if len(days) > 1 and not f.get("start_time"): f["start_time"] = "See each day below"
    f["total"] = money(terms.get("total")); f["retainer"] = money(terms.get("retainer"))
    f["balance"] = money((terms.get("total") or 0) - (terms.get("retainer") or 0))
    for i, p in enumerate(plan[:3], 1):
        f[f"plan_{i}_label"] = p.get("label", ""); f[f"plan_{i}_amount"] = money(p.get("amount")); f[f"plan_{i}_due"] = pretty(p.get("due"))
    if days and days[0].get("date"):
        q = datetime.date.fromisoformat(days[0]["date"]) - datetime.timedelta(days=28); f["questionnaire_due"] = pretty(q.isoformat())
    f["coverage_rows"] = [[str(i), d.get("event", ""), pretty(d.get("date")), d.get("start", ""), d.get("end", ""), str(d.get("hours", ""))] for i, d in enumerate(days, 1)]
    return f
def plan_ok(plan, total, retainer):
    """Every plan line above zero and, if there is a plan, the lines add up to total - retainer (11/30: a contract went out
    with an all-zero plan for a real balance). An empty plan is allowed (older flows, paid-in-full)."""
    if any(not x.get("amount") or x["amount"] <= 0 for x in plan): return False
    return not plan or abs(sum(x["amount"] for x in plan) - ((total or 0) - (retainer or 0))) < 0.01
def plan_from_terms(t, due_retainer=None):
    """The payment plan from a contract: deposit (retainer) + the installments, all unpaid. Created when the contract
    is signed, or by zelle_import when a deposit arrives first (never at sending: unsigned is not money due)."""
    sched = [{"label": "Retainer (due at signing)", "due": due_retainer or today(), "amount": t.get("retainer"), "paid": False}] if t.get("retainer") else []
    sched += [{"label": p["label"], "due": p.get("due", ""), "amount": p.get("amount"), "paid": False} for p in t.get("plan", []) if p.get("amount")]
    return sched
def activate_signed(d, lead, pdf_bytes=None):
    """Contract signed: payment plan goes live, signed copy filed, questionnaire prepared and emailed to Eman."""
    t = lead.get("contract_terms") or {}
    lead["contract"] = "signed"
    if lead.get("status") in ("open", "unanswered", "ghosted", "lost"): lead["status"] = "booked"
    notes = []
    if t:
        lead["total"] = t.get("total")
        if not lead.get("schedule"):
            lead["schedule"] = plan_from_terms(t)
        if lead.get("retainer") not in ("paid", "partial"): lead["retainer"] = "unpaid"
        if lead.get("balance") not in ("partial", "paid_in_full"): lead["balance"] = "due"   # a deposit may already be in
        name = doc_name(t); t["signed_on"] = today()
        if pdf_bytes:
            os.makedirs(SIGNED, exist_ok=True); sp = os.path.join(SIGNED, name + ".pdf")
            open(sp, "wb").write(pdf_bytes); t["signed_file"] = docstore.register([sp], "signed")[0]; notes.append("Signed copy saved to Signed Contracts.")
        try:
            qfiles = render("questionnaire", build_fill(t), os.path.join(QDIR, name + " – Questionnaire"))
            t["questionnaire_files"] = docstore.register(qfiles, "questionnaires")
            send_mail(FROM_EMAIL, f"[Emanant HQ] Questionnaire ready to send: {name}",
                      f"{lead['client']} signed their contract. 🎉\n\nAttached is their Client To-Do Questionnaire with Section A pre-filled from the signed agreement. Review it and send it to the client whenever you're ready.\n\nReturn-by date: {build_fill(t).get('questionnaire_due','')}\n\n— Emanant HQ", attachments=qfiles)
            notes.append("Questionnaire emailed to Eman.")
        except Exception as ex:
            notes.append(f"Questionnaire not sent: {ex}")
    A = d.setdefault("alerts", []); n = max([int(a["id"][1:]) for a in A] + [0]) + 1
    A.append({"id": f"A{n:04d}", "at": evtime.now_ct().isoformat(timespec="minutes"), "type": "contract_signed", "title": f"Contract signed: {lead['client']}",
              "detail": "Payment plan is now live. " + " ".join(notes), "email_id": f"signed:{lead['id']}:{today()}", "from_email": "", "lead_id": lead["id"], "done": False, "unread": False})
    return notes

# ---------------- calendar ----------------
_MONTHS = {m.lower(): i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_TIME = re.compile(r"\b\d{1,2}(?::\d{2})?\s*(?:-|–|to)\s*\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|\b\d{1,2}(?::\d{2})?\s*(?:am|pm)\b|after (?:maghrib|isha|asr|dhuhr|zuhr)", re.I)
def _dates_in(text, year_hint):
    out = []
    for m in re.finditer(r"(20\d\d)-(\d\d)-(\d\d)", text): out.append(m.group(0))
    for m in re.finditer(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})(?!\d)(?:st|nd|rd|th)?((?:\s*(?:,|&|and)\s*\d{1,2}(?!\d)(?:st|nd|rd|th)?)*)(?:,?\s*(20\d\d))?", text, re.I):
        mo = _MONTHS[m.group(1).lower()[:3]]; y = int(m.group(4) or year_hint)
        for dd in [m.group(2)] + re.findall(r"\d{1,2}", m.group(3) or ""):
            if 1 <= int(dd) <= 31: out.append(f"{y}-{mo:02d}-{int(dd):02d}")
    return out
def calendar_events(d):
    ev = []
    for l in d["leads"]:
        if not l.get("event") or l["client"].startswith("TEST"): continue
        t = l.get("contract_terms") or {}
        if t.get("days"):
            days = [(x["date"], x.get("event", ""), " – ".join(v for v in (x.get("start"), x.get("end")) if v and v != "TBD"), x.get("location") or "", x.get("map") or "") for x in t["days"]]
        else:
            y = int(l["event"][:4]); ds = sorted(set([l["event"]] + [x for x in _dates_in(re.sub(r"\((?:was|originally)[^)]*\)", "", l.get("event_text") or "", flags=re.I), y) if abs(int(x[:4]) - y) <= 1]))
            txt = " ".join(str(l.get(k) or "") for k in ("event_text", "venue", "notes", "action_note"))
            tm = [m.group(0) for m in _TIME.finditer(txt) if not re.match(r"0\d:\d\d", m.group(0))]
            days = [(x, "", tm[0] if tm and len(ds) == 1 else "", "", "") for x in ds]
        for date, label, time_, loc, map_ in days:   # 12/12: a day may have its own location (multi-venue weddings)
            ev.append({"date": date, "lead_id": l["id"], "client": l["client"], "status": l["status"], "service": (l.get("service") or "").replace("_", " "),
                       "venue": loc or l.get("venue") or "", "label": label, "time": time_, "map": map_})
    return ev

ENUMS = {
    "status": {"booked", "completed", "open", "unanswered", "ghosted", "lost"},
    "replied": {"yes", "no"},
    "contract": {"signed", "sent", "not_sent", "unknown", "n/a"},
    "retainer": {"paid", "partial", "unpaid", "unknown", "n/a"},
    "balance": {"paid_in_full", "partial", "due", "unknown", "n/a"},
    "gallery": {"yes", "no", "unknown", "n/a"},
    "review": {"received", "requested", "none"},
    "lost_reason": {"went_with_other", "price", "client_ghosted", "changed_plans", "date_conflict", "date_passed", "travel", "no_reply_us", "service_gap", "other", ""},
    "fault": {"ours", "client", "timing", "unknown"},
    # Phase 8b: Eman's quick 15-min call after a client sends their date (missing = "none")
    "call": {"none", "offered", "booked", "done", "declined"},
}
# Personal email providers: "Not a lead" blocks only that one address, never the whole domain
FREE_MAIL = {"gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "hotmail.com", "outlook.com", "live.com", "msn.com", "icloud.com",
             "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "comcast.net", "att.net", "sbcglobal.net", "verizon.net", "gmx.com"}
MAIL_RE = re.compile(r"^[^@\s<>,;\"]+@[^@\s<>,;\"]+\.[A-Za-z]{2,}$")
# Pricing pamphlets (12/6): PDFs/images kept in the files table (private, never in git), attachable to any reply
PAMPHLETS = "pamphlets/"
PAMPHLET_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}
def pamphlet_name(name):
    """A safe file name: no folders, only letters/digits/space/.-_()&, a known extension."""
    base = os.path.basename(str(name or "")).strip()
    base = re.sub(r"[^A-Za-z0-9 ._()&-]", "", base)[:120].strip()
    if not base or os.path.splitext(base)[1].lower() not in PAMPHLET_TYPES: raise ValueError("pamphlet must be a .pdf, .jpg or .png")
    return base
TEXT = {"action_note", "notes", "venue", "quote", "client", "call_time"}
DATES = {"event", "inquiry", "last_contact", "call_on"}  # leak-check: allow: the app word "inquiry" (default lead name), not client data
NUMS = {"total", "paid"}
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

def today():
    return evtime.today_ct().isoformat()

PERSON_ALERTS = ("new_inquiry", "possible_inquiry", "client_email", "unclear", "email")


def last_event_date(lead):
    """The lead's last event day (YYYY-MM-DD) from its event field and contract days, or "" if none is known."""
    ds = [str(lead.get("event") or "")[:10]] + [str(x.get("date") or "")[:10] for x in ((lead.get("contract_terms") or {}).get("days") or [])]
    ds = [x for x in ds if DATE_RE.match(x)]
    return max(ds) if ds else ""


def close_past_dates(d, on):
    """12/4: a lead whose event date has passed (never booked or signed) becomes lost ("date passed") and leaves the
    Inbox. Returns the closed lead ids."""
    closed = []
    for l in d["leads"]:
        last = last_event_date(l)
        if l.get("status") not in ("unanswered", "open") or l.get("contract") == "signed" or not last or last >= on: continue
        l["status"] = "lost"; l["lost_reason"] = "date_passed"
        l["notes"] = ((l.get("notes") or "") + f"\nClosed {on}: event date passed (automatic).").strip()[:1000]
        for a in d.get("alerts", []):
            if a.get("lead_id") == l["id"] and not a.get("done") and a.get("type") != "payment":
                a["done"] = True; a["done_at"] = on
        closed.append(l["id"])
    return closed


def log_reply(d, lead_id, at, subject, snippet, email_id, on):
    """Eman emailed this client (seen in her Sent folder): keep it on the client's timeline as an "Eman replied" entry
    (already handled, never merged into) and clear the client's open messages that came in before it, so the Inbox shows
    them only when they write back. Returns the new entry, or None if it was logged before."""
    A = d.setdefault("alerts", [])
    if any(a.get("email_id") == email_id for a in A): return None
    at = at or evtime.now_ct().isoformat(timespec="minutes")
    key = lambda x: (x or "").replace(" ", "T")[:16]
    for a in A:
        if a.get("lead_id") == lead_id and not a.get("done") and a.get("type") in PERSON_ALERTS and key(a.get("at")) <= key(at):
            a["done"] = True; a["done_at"] = on; a["unread"] = False
    n = max([int(a["id"][1:]) for a in A] + [0]) + 1
    al = {"id": f"A{n:04d}", "at": at, "type": "sent", "title": f"Eman replied: {subject}"[:200], "detail": (subject + " — " + snippet).strip(" —")[:3200],
          "email_id": email_id, "from_email": "", "lead_id": lead_id, "done": True, "done_at": on, "unread": False}
    A.append(al)
    return al


def load():
    if db.CLOUD: return db.load()
    with open(DATA_PATH) as f:
        return json.load(f)

def store(data, change):
    if db.CLOUD: return db.store(data)  # no file backups / changelog in the cloud (Phase 7 backs up)
    os.makedirs(BACKUPS, exist_ok=True)
    stamp = evtime.now_ct().strftime("%Y%m%d-%H%M%S-%f")
    shutil.copy2(DATA_PATH, os.path.join(BACKUPS, f"tracker_data.{stamp}.json"))
    olds = sorted(os.listdir(BACKUPS))
    for f in olds[:-200]:
        os.remove(os.path.join(BACKUPS, f))
    data.setdefault("changelog", []).append(dict(change, at=evtime.now_ct().isoformat(timespec="seconds"), by="dashboard"))
    tmp = DATA_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, DATA_PATH)

def src_email(v):
    """The client's address from the alert they were added from, so their next email is recognized as theirs."""
    v = str(v or "").strip().lower()[:200]
    return v if re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v) else ""

def validate(field, value):
    if field in ENUMS:
        if value not in ENUMS[field]: raise ValueError(f"bad value for {field}")
        return value
    if field in DATES:
        if value in ("", None): return ""
        if not DATE_RE.match(str(value)): raise ValueError("date must be YYYY-MM-DD")
        return value
    if field in NUMS:
        if value in ("", None): return None
        return float(value) if float(value) != int(float(value)) else int(float(value))
    if field in TEXT:
        return str(value or "")[:1000]
    raise ValueError(f"field {field} is not editable")

def _no_nul(o):
    """Drop NUL characters (they turn up in odd emails; Postgres text/jsonb refuses them, so one bad
    email would fail every retry)."""
    if isinstance(o, str): return o.replace("\x00", "")
    if isinstance(o, list): return [_no_nul(x) for x in o]
    if isinstance(o, dict): return {_no_nul(k): _no_nul(v) for k, v in o.items()}
    return o


JOB_TOKEN = os.environ.get("EV_JOB_TOKEN", "")
JOB_ROUTES = {"/api/alert-new", "/api/alert-meta", "/api/contract-signed"}   # Mac jobs only (watcher)
MAC_ONLY = JOB_ROUTES | {"/api/open-folder"}                                 # never on Vercel


class H(BaseHTTPRequestHandler):
    LOCAL = True        # the Mac's own server; the Vercel handler (api/index.py) sets False and has its own login

    def _local_guard(self, post):
        """Stop other websites from using the Mac server through the browser (CSRF, DNS rebinding):
        the Host must be this server, a cross-site Origin is refused, and saves must be JSON
        (a cross-site JSON POST needs a CORS preflight, which this server never grants)."""
        if not self.LOCAL:
            return True
        ok_hosts = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        origin = (self.headers.get("Origin") or "").lower()
        bad = ((self.headers.get("Host") or "").lower() not in ok_hosts
               or (origin and origin not in {"http://" + h for h in ok_hosts})
               or (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site")
        if bad:
            self._send(403, "forbidden", "text/plain"); return False
        if post and not (self.headers.get("Content-Type") or "").lower().startswith("application/json"):
            self._send(415, "JSON only", "text/plain"); return False
        return True

    def _job_ok(self):
        """Watcher-only routes: the Mac server, called from this Mac, with the per-install secret."""
        import hmac
        return (self.LOCAL and self.client_address[0] == "127.0.0.1" and bool(JOB_TOKEN)
                and hmac.compare_digest(self.headers.get("X-EV-Job", ""), JOB_TOKEN))

    def _send(self, code, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code); self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.send_header("Cache-Control", "no-store"); self.end_headers(); self.wfile.write(b)

    def do_GET(self):
        if not self._local_guard(post=False): return
        self.path = self.path.split("?")[0]
        if self.path in ("/", "/index.html"):
            html = open(TEMPLATE).read().replace("__BOOT__", "null").replace("__PRIVACY_OPTIONS__", privacy_options_html())
            return self._send(200, html, "text/html")
        if self.path == "/api/data":
            d = load()
            pays = db.payments() if db.CLOUD else (json.load(open(PAY_PATH)) if os.path.exists(PAY_PATH) else [])
            return self._send(200, json.dumps({"today": today(), "leads": d["leads"], "vendors": d["vendors"], "payments": pays, "finance": d.get("finance", {}), "alerts": d.get("alerts", []), "ignore_senders": d.get("ignore_senders", []), "watch_senders": d.get("watch_senders", [])}, ensure_ascii=False))
        if self.path == "/api/brief":
            bp, ap = os.path.join(DATA_DIR, "brief_latest.json"), os.path.join(DATA_DIR, "brief_ack.json")
            if db.CLOUD:
                b = db.read_doc("brief_latest"); ack = (db.read_doc("brief_ack") or {}).get("id")
            else:
                b = json.load(open(bp)) if os.path.exists(bp) else None
                ack = json.load(open(ap)).get("id") if os.path.exists(ap) else None
            return self._send(200, json.dumps({"brief": b, "acked": bool(b) and ack == b.get("id")}, ensure_ascii=False))
        if self.path == "/api/contract-options":          # for the phone app's contract form (same choices as the dashboard)
            return self._send(200, json.dumps({"privacy": evenv.as_list("EV_PRIVACY_OPTIONS") or ["Standard usage"]}, ensure_ascii=False))
        if self.path == "/api/outbox":
            return self._send(200, json.dumps(db.outbox_list(), ensure_ascii=False))
        if self.path == "/calendar":
            return self._send(200, open(os.path.join(HERE, "calendar.html")).read(), "text/html")
        if self.path == "/api/calendar":
            return self._send(200, json.dumps(calendar_events(load()), ensure_ascii=False))
        if self.path.startswith("/docs/"):
            import urllib.parse
            name = os.path.basename(urllib.parse.unquote(self.path[6:]))
            M = {"EMANANT VISUALS - CONTRACT - VFinal": "contract", "EMANANT VISUALS - Client To-Do Questionnaire - VFinal": "questionnaire"}
            stem, ext = os.path.splitext(name)
            if db.CLOUD:
                got = docstore.template(M.get(stem, "-"), ext) if name and stem in M else None
                if not got: return self._send(404, "not found", "text/plain")
                b = got[1]
            else:
                fp = os.path.join(SERVED_DIR, M.get(stem, "-") + ext)
                if not name or not os.path.isfile(fp): return self._send(404, "not found", "text/plain")
                b = open(fp, "rb").read()
            ctype = "application/pdf" if name.endswith(".pdf") else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            self.send_response(200); self.send_header("Content-Type", ctype); self.send_header("Content-Length", str(len(b)))
            self.send_header("Content-Disposition", ("inline" if name.endswith(".pdf") else "attachment") + "; filename*=UTF-8''" + urllib.parse.quote(name))
            self.send_header("Cache-Control", "no-store"); self.end_headers(); return self.wfile.write(b)
        self._send(404, '{"error":"not found"}')

    def do_POST(self):
        if not self._local_guard(post=True): return
        try:
            body = _no_nul(json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}"))
            if self.path == "/api/push-test":                  # phone app "Send a test notification": the Mac sends it
                if db.CLOUD: db.doc_write("push_test_request", {"at": evtime.now_ct().isoformat(timespec="seconds")})
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/payment-personal":         # Ibrahim 11/18: a Zelle that isn't photography income
                try:
                    db.payment_personal(str(body.get("email_id") or ""), bool(body.get("personal")))
                except ValueError as ex:
                    return self._send(409 if "matched" in str(ex) else 404, str(ex), "text/plain")
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/payment-category":         # personal / business-no-booking / back to "to match"
                try:
                    db.payment_category(str(body.get("email_id") or ""), body.get("category") or None, str(body.get("note") or ""))
                except ValueError as ex:
                    return self._send(409 if "matched" in str(ex) else 400 if "unknown" in str(ex) else 404, str(ex), "text/plain")
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/payment-apply":            # Ibrahim 11/17: credit a Zelle (any sender) to a booking's payments
                return self._payment_apply(body)
            if self.path == "/api/payment-match":            # match an unmatched payment to a lead (or undo); own lock, one row
                lid = body.get("lead_id") or None
                lead = next((l for l in load()["leads"] if l.get("id") == lid), None) if lid else None
                if lid and not lead: return self._send(404, "lead not found", "text/plain")
                try:
                    db.payment_link(str(body.get("email_id") or ""), lid, lead["client"] if lead else None)
                except ValueError as ex:
                    return self._send(404, str(ex), "text/plain")
                return self._send(200, json.dumps({"ok": True}))
            if self.path == "/api/check-now":              # "Check email now" button (Ibrahim 11/17)
                at = evtime.now_ct().isoformat(timespec="seconds")
                if db.CLOUD:
                    db.doc_write("check_request", {"at": at})   # the Mac's 1-min sender job starts the watcher
                started = False
                if self.LOCAL:                                   # on the Mac itself: start it right now
                    r = subprocess.run(["launchctl", "kickstart", f"gui/{os.getuid()}/com.emanantvisuals.watch"], capture_output=True)
                    started = r.returncode == 0
                return self._send(200, json.dumps({"requested": at, "started_now": started}))
            if self.path == "/api/pamphlet":               # add or replace a pricing pamphlet (12/6); its own row, no dataset save
                if not db.CLOUD: return self._send(501, "pamphlets need the cloud database", "text/plain")
                import base64
                name = pamphlet_name(body.get("name"))
                try: data = base64.b64decode(str(body.get("b64") or ""), validate=True)
                except Exception: return self._send(400, "file didn't arrive in one piece", "text/plain")
                if not data or len(data) > 3_200_000: return self._send(413, "file must be under 3 MB (compress it first)", "text/plain")
                ext = os.path.splitext(name)[1].lower()
                if not data.startswith({".pdf": b"%PDF", ".png": b"\x89PNG"}.get(ext, b"\xff\xd8")):
                    return self._send(400, "that file isn't really a " + ext, "text/plain")
                db.file_put(PAMPHLETS + name, PAMPHLET_TYPES[ext], data)
                return self._send(200, json.dumps({"ok": True, "name": name}))
            if self.path == "/api/outbox-action":          # the outbox has its own rows; no dataset save
                try:
                    st = db.outbox_action(body.get("id"), body.get("action"))
                except ValueError as ex:
                    return self._send(409, str(ex), "text/plain")
                return self._send(200, json.dumps({"status": st}))
            with db.locked(LOCK):
                d = load()
                if self.path == "/api/update":
                    lead = next((l for l in d["leads"] if l.get("id") == body.get("id")), None)
                    if not lead: return self._send(404, "lead not found", "text/plain")
                    field = body.get("field"); value = validate(field, body.get("value"))
                    old = lead.get(field); lead[field] = value
                    if field == "contract" and value == "signed" and old != "signed" and lead.get("contract_terms"): activate_signed(d, lead)
                    if field == "event": lead["event_text"] = value
                    store(d, {"id": lead["id"], "client": lead["client"], "field": field, "old": old, "new": value})
                    return self._send(200, json.dumps({"lead": lead}, ensure_ascii=False))
                if self.path == "/api/alert":
                    al = next((a for a in d.get("alerts", []) if a["id"] == body.get("id")), None)
                    if not al: return self._send(404, "alert not found", "text/plain")
                    act = body.get("action")
                    al["done"] = act != "undo"; al["done_at"] = today() if al["done"] else ""
                    ig = d.setdefault("ignore_senders", [])
                    fe = (al.get("from_email") or "").lower()
                    dom = ".".join(fe.split("@")[-1].split(".")[-2:]) if "@" in fe else ""
                    if dom in FREE_MAIL: dom = ""     # never block a whole free-mail domain (11/17: a free-mail domain had been blocked for 4 weeks)
                    if act == "ignore":
                        al["ignored"] = True
                        for x in (fe, "@" + dom if dom else ""):
                            if x and x not in ig: ig.append(x)
                    elif act == "undo" and al.get("ignored"):
                        al["ignored"] = False
                        for x in (fe, "@" + dom):
                            if x in ig: ig.remove(x)
                    if body.get("lead_id"): al["lead_id"] = body["lead_id"]
                    store(d, {"id": al["id"], "client": al.get("title", ""), "field": "alert", "old": None, "new": "done" if al["done"] else "reopened"})
                    return self._send(200, json.dumps({"alert": al}, ensure_ascii=False))
                if self.path == "/api/brief-ack":
                    ack = {"id": body.get("id"), "at": evtime.now_ct().isoformat(timespec="minutes")}
                    if db.CLOUD: db.write_doc("brief_ack", ack)
                    else: json.dump(ack, open(os.path.join(DATA_DIR, "brief_ack.json"), "w"))
                    return self._send(200, "{}")
                if self.path == "/api/open-folder":
                    if not (self.LOCAL and self.client_address[0] == "127.0.0.1"): return self._send(403, "local only", "text/plain")
                    sub = {"contracts": "Contracts", "drafts": "Contract Drafts", "signed": "Signed Contracts", "questionnaires": "Questionnaires"}.get(body.get("folder"))
                    if not sub: return self._send(400, "bad folder", "text/plain")
                    # the real Documents folder (in cloud mode EVDOCS is the renderer's temp folder; docs_sync copies here)
                    fp = os.path.join(os.path.expanduser(os.environ.get("EV_DOCS_DIR", "~/Documents/Emanant Visuals")), sub)
                    os.makedirs(fp, exist_ok=True); subprocess.run(["open", fp])
                    return self._send(200, "{}")
                if self.path == "/api/contract/upload-signed":   # Ibrahim 11/29: contracts signed outside DocuSeal (iMessage, paper)
                    lead = next((l for l in d["leads"] if l.get("id") == body.get("id")), None)
                    if not lead: return self._send(404, "lead not found", "text/plain")
                    ext = os.path.splitext(str(body.get("filename") or ""))[1].lower()
                    if ext not in (".pdf", ".jpg", ".jpeg", ".png"): return self._send(400, "PDF, JPG or PNG only", "text/plain")
                    import base64, binascii
                    try: data = base64.b64decode(str(body.get("data") or ""), validate=True)
                    except (binascii.Error, ValueError): return self._send(400, "file could not be read", "text/plain")
                    if not 100 <= len(data) <= 3_300_000: return self._send(400, "file is empty or too big (max about 3 MB): email it instead", "text/plain")
                    magic = {".pdf": (b"%PDF",), ".png": (b"\x89PNG",), ".jpg": (b"\xff\xd8",), ".jpeg": (b"\xff\xd8",)}[ext]
                    if not data.startswith(magic): return self._send(400, "that file isn't really a " + ext[1:].upper(), "text/plain")
                    t = lead.get("contract_terms") if isinstance(lead.get("contract_terms"), dict) else None
                    mode = body.get("mode") or ("replace" if body.get("replace") else "")
                    if t and t.get("signed_file") and mode not in ("add", "replace"):
                        return self._send(409, "this client already has a signed contract: add this one as another contract (another event/day) or replace the current one", "text/plain")
                    label = re.sub(r"[/\\:*?\"<>|–]", "-", str(body.get("label") or "")).strip()[:60] or contract_label(data, ext, lead)
                    who = re.sub(r'[/\\:*?"<>|]', "-", lead["client"]).strip()
                    stamp = evtime.now_ct().strftime("%Y-%m-%d %H%M")
                    os.makedirs(SIGNED, exist_ok=True)
                    fp = os.path.join(SIGNED, f"Emanant Visuals – {who} – {label or 'signed contract'} – Contract (signed, uploaded {stamp}){ext}")
                    with open(fp, "wb") as fh: fh.write(data)
                    rec = docstore.register([fp], "signed")[0]
                    if not t:
                        t = lead["contract_terms"] = {"fields": {"client_names": lead["client"]}, "name": f"Emanant Visuals – {who}", "total": lead.get("total"), "source": "uploaded"}
                    if mode == "add":                           # another event of the same booking: all stay current
                        t.setdefault("signed_more", []).append(rec)
                    else:
                        if mode == "replace" and t.get("signed_file"):
                            old = t["signed_file"]; got = docstore.read_record(old)
                            if got:                             # keep the old copy, renamed so it shows as an older copy
                                op = os.path.join(SIGNED, os.path.splitext(os.path.basename(old))[0] + f" (older copy, replaced {stamp})" + os.path.splitext(old)[1])
                                with open(op, "wb") as fh: fh.write(got)
                                t.setdefault("signed_more", []).append(docstore.register([op], "signed")[0])
                        t["signed_file"] = rec
                    t.setdefault("signed_on", today()); t["signed_uploaded"] = today()
                    old_c = lead.get("contract"); lead["contract"] = "signed"
                    store(d, {"id": lead["id"], "client": lead["client"], "field": "contract", "old": old_c, "new": f"signed (uploaded: {label or '-'})"})
                    return self._send(200, json.dumps({"ok": True, "file": os.path.basename(fp), "label": label}, ensure_ascii=False))
                if self.path == "/api/contract/create":
                    lead = next((l for l in d["leads"] if l.get("id") == body.get("id")), None)
                    if not lead: return self._send(404, "lead not found", "text/plain")
                    issue = today()
                    days = [x for x in body.get("days", []) if x.get("date")]
                    sign_by = sign_by_date(evtime.today_ct(), [x["date"] for x in days])
                    plan = [x for x in body.get("plan", []) if x.get("amount") not in (None, "")]
                    for x in plan: x["amount"] = validate("total", x["amount"])
                    if not plan_ok(plan, validate("total", body.get("total")), validate("total", body.get("retainer"))):
                        return self._send(400, "payment plan must be amounts above zero that add up to the balance (total minus retainer)", "text/plain")
                    terms = {"fields": body.get("fields", {}), "days": days, "plan": plan, "issue": issue, "sign_by": sign_by,
                             "total": validate("total", body.get("total")), "retainer": validate("total", body.get("retainer"))}
                    terms["fields"].setdefault("rep_name", "")
                    name = doc_name(terms); terms["name"] = name
                    files = render("contract", build_fill(terms), os.path.join(DRAFTS, name + " – Contract"))
                    terms["draft_files"] = docstore.register(files, "drafts")
                    # a re-issued contract replaces the plan: keep paid lines, drop unpaid ones nothing was credited to
                    if lead.get("schedule"):
                        lead["schedule"] = [x for x in lead["schedule"] if x.get("paid") or x.get("payment_id")]
                    lead["contract_terms"] = terms; lead["total"] = terms["total"]; lead["contract"] = "not_sent"
                    if days: lead["event"] = days[0]["date"]
                    store(d, {"id": lead["id"], "client": lead["client"], "field": "contract_terms", "old": None, "new": name})
                    if body.get("quiet"):              # a correction re-made by Claude/Ibrahim: no second review email to Eman
                        return self._send(200, json.dumps({"lead": lead, "files": files, "mailed": "skipped (quiet)"}, ensure_ascii=False))
                    try:
                        send_mail(FROM_EMAIL, f"[Emanant HQ] Contract draft to review: {name}",
                                  f"Contract draft for {lead['client']} is attached (PDF to review, Word to edit).\n\nSign-by date: {pretty(sign_by)} (7 days, or the day before the event if that is sooner). Create the contract on the day you send it, so the 7 days count from sending.\n\nNext:\n1. Check it. If anything needs changing, tell Ibrahim (he re-creates it in the app).\n2. Ibrahim/Claude make the DocuSeal signing link and put the client email (with the link) in your Mail Drafts.\n3. Open Drafts, check it, tap Send.\nWhen DocuSeal emails you the signed copy, the dashboard marks it Signed and starts the payment plan automatically.\n\n— Emanant HQ", attachments=files)
                        mailed = True
                    except Exception as ex:
                        mailed = str(ex)
                    return self._send(200, json.dumps({"lead": lead, "files": files, "mailed": mailed}, ensure_ascii=False))
                if self.path == "/api/contract-signed":
                    if not self._job_ok(): return self._send(403, "local only", "text/plain")
                    lead = next((l for l in d["leads"] if l.get("id") == body.get("lead_id")), None)
                    if not lead: return self._send(404, "lead not found", "text/plain")
                    import base64
                    pdf = base64.b64decode(body["pdf_b64"]) if body.get("pdf_b64") else None
                    notes = activate_signed(d, lead, pdf)
                    store(d, {"id": lead["id"], "client": lead["client"], "field": "contract", "old": "sent", "new": "signed (DocuSeal)"})
                    return self._send(200, json.dumps({"lead": lead, "notes": notes}, ensure_ascii=False))
                if self.path == "/api/send-reply":
                    al = next((a for a in d.get("alerts", []) if a["id"] == body.get("id")), None)
                    if not al or not al.get("from_email"): return self._send(404, "alert/sender not found", "text/plain")
                    text = str(body.get("body", "")).strip()
                    if len(text) < 20: return self._send(400, "message too short", "text/plain")
                    if "[Pick one" in text: return self._send(400, "fill in the [Pick one …] part first", "text/plain")
                    subj = str(body.get("subject") or ("Re: " + (al.get("detail") or "Your message")))[:200]
                    mid = send_mail(al["from_email"], subj, text, al.get("email_id"))
                    al["clarify_sent"] = today(); al["awaiting_reply"] = True; al["done"] = True; al["done_at"] = today()
                    if body.get("call_offer"):           # Phase 8b: the reply offered Eman's quick call
                        al["call_offered"] = today()
                        lead = next((l for l in d["leads"] if l.get("id") == al.get("lead_id")), None)
                        if lead and (lead.get("call") or "none") == "none": lead["call"] = "offered"
                    w = d.setdefault("watch_senders", [])
                    if al["from_email"].lower() not in w: w.append(al["from_email"].lower())
                    store(d, {"id": al["id"], "client": al.get("title", ""), "field": "email_sent", "old": None, "new": subj})
                    return self._send(200, json.dumps({"alert": al}, ensure_ascii=False))
                if self.path == "/api/mail":     # 12/6 mail-style Inbox: reply or write from the app; send now, or into Eman's Drafts
                    return self._mail(d, body)
                if self.path == "/api/draft-to-eman":     # 11/18: the app emails the draft to the reviewer (EV_DRAFT_TO on the Mac), who sends it
                    al = next((a for a in d.get("alerts", []) if a["id"] == body.get("id")), None)
                    if not al: return self._send(404, "alert not found", "text/plain")
                    text = str(body.get("body", "")).strip()
                    if len(text) < 20: return self._send(400, "draft too short", "text/plain")
                    if "[Pick one" in text: return self._send(400, "fill in the [Pick one …] part first", "text/plain")
                    who = re.sub(r"^(New website inquiry|Email from|Possible inquiry from|Repeat inquiry from):?\s*", "", al.get("title") or "", flags=re.I).strip() or "a client"  # leak-check: allow: the app's alert titles, not client data
                    subj = str(body.get("subject") or "Your message")[:150]
                    note = ("Draft from Emanant HQ. NOTHING has been sent to the client.\n"
                            f"To send it: reply to {who}'s email (or write to the address below), paste the text between the lines, check it, and send.\n\n"
                            "-------- copy from here --------\n\n" + text + "\n\n-------- to here --------\n\n"
                            f"Client: {who}" + (f" <{al['from_email']}>" if al.get("from_email") else "") + f"\nTheir subject: {subj}\n")
                    send_mail(mailer.REVIEWER, f"Draft reply for {who}: {subj}"[:200], note)
                    al["draft_to_eman"] = today()
                    store(d, {"id": al["id"], "client": al.get("title", ""), "field": "draft_to_eman", "old": None, "new": subj})
                    return self._send(200, json.dumps({"alert": al}, ensure_ascii=False))
                if self.path == "/api/replied":            # watcher: Eman's Sent folder (12/4 Inbox = one card per client)
                    if not self._job_ok(): return self._send(403, "local only", "text/plain")
                    if not any(l.get("id") == body.get("lead_id") for l in d["leads"]): return self._send(404, "lead not found", "text/plain")
                    al = log_reply(d, body["lead_id"], body.get("at"), str(body.get("subject") or ""), str(body.get("snippet") or ""), str(body.get("email_id") or ""), today())
                    if al: store(d, {"id": al["id"], "client": al["title"], "field": "alert", "old": None, "new": "sent"})
                    return self._send(200, json.dumps({"alert": al}, ensure_ascii=False))
                if self.path == "/api/close-past":          # watcher, once a day
                    if not self._job_ok(): return self._send(403, "local only", "text/plain")
                    closed = close_past_dates(d, today())
                    if closed: store(d, {"id": ",".join(closed), "client": "", "field": "status", "old": None, "new": "lost (date passed)"})
                    return self._send(200, json.dumps({"closed": closed}))
                if self.path == "/api/alert-meta":
                    if not self._job_ok(): return self._send(403, "local only", "text/plain")
                    changed = False
                    for a in d.get("alerts", []):
                        if a.get("email_id") in body:
                            u = bool(body[a["email_id"]])
                            if a.get("unread") != u: a["unread"] = u; changed = True
                    if changed: store(d, {"id": "alerts", "client": "", "field": "unread", "old": None, "new": "sync"})
                    return self._send(200, '{"ok":true}')
                if self.path == "/api/alert-new":
                    if not self._job_ok(): return self._send(403, "local only", "text/plain")
                    A = d.setdefault("alerts", [])
                    eid = body.get("email_id")
                    if eid and any(a.get("email_id") == eid or eid in (a.get("email_ids") or []) for a in A):
                        return self._send(200, json.dumps({"dup": True}))
                    fe = (body.get("from_email") or "").lower()
                    def lead_by_email(addr):
                        if not addr: return []
                        return [l for l in d["leads"] if addr in ((l.get("src_email") or "").lower(), (l.get("alt_email") or "").lower())]
                    # one lead per person per occasion: a repeat form/email from an ACTIVE lead attaches to it instead of creating a new lead
                    if body.get("create_lead"):
                        act = [l for l in lead_by_email(fe) if l.get("status") in ("unanswered", "open", "booked")]
                        if act:
                            body["lead_id"] = act[0]["id"]; body.pop("create_lead")
                            body["type"] = "client_email"; body["title"] = f"Repeat inquiry from {act[0]['client']}"  # leak-check: allow: the app word "inquiry" (default lead name), not client data
                    if not body.get("lead_id") and fe:
                        ls = lead_by_email(fe)
                        if len(ls) == 1: body["lead_id"] = ls[0]["id"]
                    # merge into an open alert for the same lead (or same sender) instead of stacking alerts
                    tgt = None
                    if body.get("type") not in ("reminder", "contract_signed", "zelle", "payment", "sent"):
                        for a in reversed(A):
                            if a.get("done") or a.get("type") in ("reminder", "contract_signed", "zelle", "payment"): continue
                            if (body.get("lead_id") and a.get("lead_id") == body.get("lead_id")) or (fe and (a.get("from_email") or "").lower() == fe):
                                tgt = a; break
                    if tgt and not body.get("create_lead"):
                        tgt.setdefault("email_ids", []).append(eid)
                        tgt["count"] = tgt.get("count", 1) + 1
                        tgt["detail"] = (f"[{(body.get('at') or '')[:16]}] " + str(body.get("detail", ""))[:3200] + "\n\n" + tgt.get("detail", ""))[:6400]
                        tgt["at"] = max(tgt.get("at") or "", body.get("at") or evtime.now_ct().isoformat(timespec="minutes"),
                                        key=lambda x: x.replace(" ", "T"))          # "YYYY-MM-DD HH:MM" vs "...THH:MM": compare as times
                        tgt["unread"] = True
                        if body.get("lead_id"): tgt["lead_id"] = body["lead_id"]
                        store(d, {"id": tgt["id"], "client": tgt["title"], "field": "alert", "old": None, "new": "merged"})
                        return self._send(200, json.dumps({"alert": tgt, "merged": True}, ensure_ascii=False))
                    n = max([int(a["id"][1:]) for a in A] + [0]) + 1
                    al = {"id": f"A{n:04d}", "at": body.get("at") or evtime.now_ct().isoformat(timespec="minutes"), "type": body.get("type", "email"),
                          "title": str(body.get("title", ""))[:200], "detail": str(body.get("detail", ""))[:3200], "email_id": body.get("email_id"),
                          "from_email": body.get("from_email", ""), "lead_id": body.get("lead_id"), "done": bool(body.get("done")), "unread": bool(body.get("unread", True))}
                    lead = None
                    if body.get("create_lead"):
                        L = body["create_lead"]
                        m = max([int(l["id"][1:]) for l in d["leads"] if str(l.get("id", "")).startswith("L")] + [0]) + 1
                        lead = dict(id=f"L{m:03d}", client=str(L.get("client") or "New inquiry")[:120], channel=L.get("channel", "Website form"), service=L.get("service", "unknown"),  # leak-check: allow: the app word "inquiry" (default lead name), not client data
                                    inquiry=today(), event=L.get("event") if DATE_RE.match(str(L.get("event") or "")) else "", event_text=str(L.get("event_text", ""))[:120],  # leak-check: allow: the app word "inquiry" (default lead name), not client data
                                    venue="", replied="no", status="unanswered", quote="", total=None, paid=None, contract="n/a", retainer="n/a", balance="n/a",
                                    gallery="n/a", review="none", lost_reason="", fault="unknown", price_obj=False, source=L.get("source", ""),
                                    notes=str(L.get("notes", ""))[:1000], src_email=L.get("src_email", ""), ig_ref="", action_note="")
                        d["leads"].append(lead); al["lead_id"] = lead["id"]
                        # fold any earlier open alerts from this sender into the new lead's alert
                        for o in [x for x in A if not x.get("done") and fe and (x.get("from_email") or "").lower() == fe]:
                            al.setdefault("email_ids", []).extend([o.get("email_id")] + (o.get("email_ids") or []))
                            al["detail"] = (al["detail"] + f"\n[earlier {o.get('at','')[:16]}] " + (o.get("detail") or ""))[:1500]
                            al["count"] = al.get("count", 1) + o.get("count", 1); A.remove(o)
                    A.append(al)
                    store(d, {"id": al["id"], "client": al["title"], "field": "alert", "old": None, "new": al["type"]})
                    return self._send(200, json.dumps({"alert": al, "lead": lead}, ensure_ascii=False))
                if self.path == "/api/finance":
                    if body.get("field") != "collected_2026_manual": return self._send(400, "not editable", "text/plain")
                    fin = d.setdefault("finance", {}); old = fin.get("collected_2026_manual")
                    fin["collected_2026_manual"] = validate("total", body.get("value")); fin["as_of"] = today(); fin["source"] = "edited in dashboard"
                    store(d, {"id": "finance", "client": "", "field": "collected_2026_manual", "old": old, "new": fin["collected_2026_manual"]})
                    return self._send(200, json.dumps({"finance": fin}))
                if self.path == "/api/schedule":
                    lead = next((l for l in d["leads"] if l.get("id") == body.get("id")), None)
                    if not lead: return self._send(404, "lead not found", "text/plain")
                    if body.get("action") == "add":
                        amt = validate("total", body.get("amount"))
                        if amt is None: return self._send(400, "amount required", "text/plain")
                        inst = {"label": str(body.get("label") or "Payment")[:120], "due": validate("event", body.get("due")), "amount": amt, "paid": bool(body.get("paid"))}
                        if inst["paid"]:
                            inst["paid_on"] = today(); lead["paid"] = (lead.get("paid") or 0) + amt
                        lead.setdefault("schedule", []).append(inst)
                        lead["schedule"].sort(key=lambda x: x.get("due") or "")
                        if lead.get("balance") in (None, "n/a", "unknown"): lead["balance"] = "due"
                        store(d, {"id": lead["id"], "client": lead["client"], "field": "schedule", "old": None, "new": inst})
                        return self._send(200, json.dumps({"lead": lead}, ensure_ascii=False))
                    S = lead.get("schedule") or []
                    i = int(body.get("index", -1))
                    if not 0 <= i < len(S): return self._send(400, "bad installment", "text/plain")
                    inst = S[i]; old = dict(inst)
                    if body.get("action") == "delete":
                        if inst.get("paid"): lead["paid"] = max(0, (lead.get("paid") or 0) - (inst.get("amount") or 0))
                        S.pop(i)
                    elif body.get("action") == "update":
                        amt = validate("total", body.get("amount", inst.get("amount")))
                        was_paid, now_paid = bool(inst.get("paid")), bool(body.get("paid", inst.get("paid")))
                        delta = (amt or 0) * now_paid - (inst.get("amount") or 0) * was_paid
                        inst.update(label=str(body.get("label", inst.get("label")) or "Payment")[:120], due=validate("event", body.get("due", inst.get("due"))), amount=amt, paid=now_paid)
                        inst["paid_on"] = (inst.get("paid_on") or today()) if now_paid else ""
                        lead["paid"] = max(0, (lead.get("paid") or 0) + delta)
                        S.sort(key=lambda x: x.get("due") or "")
                    else:
                        return self._send(400, "unknown action", "text/plain")
                    if S and all(x.get("paid") for x in S): lead["balance"] = "paid_in_full"
                    elif S and any(x.get("paid") for x in S): lead["balance"] = "partial"
                    elif S: lead["balance"] = "due"
                    store(d, {"id": lead["id"], "client": lead["client"], "field": f"schedule[{i}]", "old": old, "new": body.get("action")})
                    return self._send(200, json.dumps({"lead": lead}, ensure_ascii=False))
                if self.path == "/api/pay":
                    lead = next((l for l in d["leads"] if l.get("id") == body.get("id")), None)
                    if not lead or not lead.get("schedule"): return self._send(404, "no schedule", "text/plain")
                    i = int(body.get("index", -1))
                    if not 0 <= i < len(lead["schedule"]): return self._send(400, "bad installment", "text/plain")
                    inst = lead["schedule"][i]
                    if not inst.get("paid"):
                        inst["paid"] = True; inst["paid_on"] = today()
                        lead["paid"] = (lead.get("paid") or 0) + (inst.get("amount") or 0)
                        if all(x.get("paid") for x in lead["schedule"]): lead["balance"] = "paid_in_full"
                    store(d, {"id": lead["id"], "client": lead["client"], "field": f"schedule[{i}].paid", "old": False, "new": True})
                    return self._send(200, json.dumps({"lead": lead}, ensure_ascii=False))
                if self.path == "/api/add":
                    client = str(body.get("client", "")).strip()
                    if not client: return self._send(400, "client name required", "text/plain")
                    n = max([int(l["id"][1:]) for l in d["leads"] if str(l.get("id", "")).startswith("L")] + [0]) + 1
                    lead = dict(id=f"L{n:03d}", client=client, channel=body.get("channel", ""), service=body.get("service", "unknown"),
                                inquiry=validate("inquiry", body.get("inquiry") or today()), event=validate("event", body.get("event")),  # leak-check: allow: the app word "inquiry" (default lead name), not client data
                                event_text=body.get("event") or "", venue="", replied=validate("replied", body.get("replied", "no")),
                                status=validate("status", body.get("status", "unanswered")), quote="", total=None, paid=None,
                                contract="n/a", retainer="n/a", balance="n/a", gallery="n/a", review="none", lost_reason="", price_obj=False,
                                source="", notes=str(body.get("notes", ""))[:1000], src_email=src_email(body.get("src_email")), ig_ref="", action_note="")
                    d["leads"].append(lead)
                    store(d, {"id": lead["id"], "client": client, "field": "*", "old": None, "new": "added"})
                    return self._send(200, json.dumps({"lead": lead}, ensure_ascii=False))
            self._send(404, "not found", "text/plain")
        except ValueError as e:
            self._send(400, str(e), "text/plain")
        except Exception as e:
            self._send(500, f"error: {e}", "text/plain")

    def _mail(self, d, body):
        """12/6 mail-style Inbox. mode 'send' = goes to the client now from Eman's address (outbox; copy in her Sent);
        mode 'draft' = lands in Eman's Mail Drafts (she checks it and taps Send). Pamphlets (pricing guides kept in the
        files table under pamphlets/) are attached by name. Replies thread on the client's newest real email (never on
        a website-form notice: the client never saw that one)."""
        mode = body.get("mode")
        if mode not in ("send", "draft"): return self._send(400, "mode must be send or draft", "text/plain")
        to = str(body.get("to") or "").strip()
        if not MAIL_RE.match(to): return self._send(400, "check the To address", "text/plain")
        subj = re.sub(r"[\r\n]+", " ", str(body.get("subject") or "")).strip()[:200]
        if not subj: return self._send(400, "add a subject", "text/plain")
        text = str(body.get("body") or "").strip()
        if len(text) < 20: return self._send(400, "message too short", "text/plain")
        if "[Pick one" in text: return self._send(400, "fill in the [Pick one …] part first", "text/plain")
        ids = {x for x in (body.get("ids") or []) if isinstance(x, str)}
        lead = next((l for l in d["leads"] if l.get("id") == body.get("lead_id")), None) if body.get("lead_id") else None
        if body.get("lead_id") and not lead: return self._send(404, "lead not found", "text/plain")
        mine = [a for a in d.get("alerts", []) if a["id"] in ids or (lead and a.get("lead_id") == lead["id"])]
        refs = sorted([a for a in mine if a.get("email_id") and (a.get("type") == "client_email" or a.get("type") == "sent")],
                      key=lambda a: a.get("at") or "", reverse=True)
        reply_to = refs[0]["email_id"].removeprefix("sent:") if refs else None
        files = []
        for name in [str(x) for x in (body.get("pamphlets") or [])][:4]:
            got = db.file_get(PAMPHLETS + pamphlet_name(name)) if db.CLOUD else None
            if not got: return self._send(404, f"pamphlet not found: {name}", "text/plain")
            files.append((pamphlet_name(name), got[0], got[1]))
        if db.CLOUD:
            db.outbox_enqueue(("draft:" if mode == "draft" else "") + to, subj, text, reply_to, files)
        else:
            msg = mailer.build(to, subj, text, reply_to, files)
            mailer.save_draft(msg) if mode == "draft" else mailer.send(msg)
        on = today()
        for a in mine:
            if a["id"] not in ids: continue
            if mode == "send":
                a["clarify_sent"] = on; a["awaiting_reply"] = True; a["done"] = True; a["done_at"] = on
            else:
                a["draft_saved"] = on
        if mode == "send":
            w = d.setdefault("watch_senders", [])
            if to.lower() not in w: w.append(to.lower())
            if lead: lead["replied"] = "yes"; lead["last_contact"] = on
        store(d, {"id": lead["id"] if lead else (sorted(ids)[0] if ids else "-"), "client": lead["client"] if lead else to,
                  "field": "email_sent" if mode == "send" else "email_draft", "old": None, "new": subj})
        return self._send(200, json.dumps({"ok": True, "mode": mode, "threaded": bool(reply_to), "files": [f[0] for f in files]}))

    def _payment_apply(self, body):
        """Credit one unmatched payment to a lead: oldest unpaid installments first (fully paid -> marked paid; a smaller
        amount splits the installment into 'received' + the rest still due; anything beyond the plan becomes a
        'Payment received' line), lead.paid / balance / retainer updated, then the payment is linked to the lead.
        Idempotent: every line it touches carries payment_id, so the same payment can never be applied twice."""
        eid = str(body.get("email_id") or "")
        pay = next((x for x in db.payments_all() if str(x.get("email_id")) == eid), None)
        if not pay: return self._send(404, "payment not found", "text/plain")
        if pay.get("lead_id"): return self._send(409, "this payment is already matched", "text/plain")
        if pay.get("personal") or pay.get("other_income"): return self._send(409, "this payment is already sorted (personal / no booking): undo that first", "text/plain")
        amt = float(pay.get("amount") or 0)
        if amt <= 0: return self._send(400, "payment has no amount", "text/plain")
        on = str(pay.get("date") or today())[:10]
        due_key = lambda x: x.get("due") or "9999"
        with db.locked(LOCK):
            d = load()
            lead = next((l for l in d["leads"] if l.get("id") == body.get("lead_id")), None)
            if not lead: return self._send(404, "lead not found", "text/plain")
            S = lead.setdefault("schedule", [])
            if any(x.get("payment_id") == eid for x in S): return self._send(409, "this payment was already applied", "text/plain")
            left, done = round(amt, 2), []
            for inst in sorted([x for x in S if not x.get("paid")], key=due_key):
                a = float(inst.get("amount") or 0)
                if left <= 0.005 or a <= 0: continue
                if left >= a - 0.005:
                    inst.update(paid=True, paid_on=on, payment_id=eid); left = round(left - a, 2); done.append(f"{inst.get('label') or 'Payment'} paid")
                    if "retainer" in str(inst.get("label", "")).lower(): lead["retainer"] = "paid"
                else:
                    inst["amount"] = round(a - left, 2)
                    S.append({"label": f"{inst.get('label') or 'Payment'} (part)", "due": inst.get("due") or on, "amount": left, "paid": True, "paid_on": on, "payment_id": eid})
                    done.append(f"{fmt_money(left)} toward {inst.get('label') or 'the next payment'}"); left = 0
                    if "retainer" in str(inst.get("label", "")).lower() and lead.get("retainer") != "paid": lead["retainer"] = "partial"
            if left > 0.005:
                S.append({"label": "Payment received", "due": on, "amount": left, "paid": True, "paid_on": on, "payment_id": eid}); done.append(f"{fmt_money(left)} recorded as a payment")
            S.sort(key=due_key)
            lead["paid"] = round((lead.get("paid") or 0) + amt, 2)
            total = lead.get("total") or 0
            if total and lead["paid"] >= total - 0.005: lead["balance"] = "paid_in_full"
            elif lead.get("balance") in (None, "n/a", "unknown", "due"): lead["balance"] = "partial" if lead["paid"] else lead.get("balance")
            store(d, {"id": lead["id"], "client": lead["client"], "field": "payment_applied", "old": None, "new": eid})
            name, paid_now = lead["client"], lead["paid"]
        db.payment_link(eid, lead["id"], name)
        left_total = max(0, round(total - paid_now, 2)) if total else None
        return self._send(200, json.dumps({"applied": done, "left": left_total, "client": name}, ensure_ascii=False))

    def log_message(self, *a):
        pass

if __name__ == "__main__":
    print(f"Emanant dashboard on http://{HOST}:{PORT}", flush=True)
    ThreadingHTTPServer((HOST, PORT), H).serve_forever()
