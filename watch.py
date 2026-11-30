"""Inbox watcher: turns new emails in Eman's iCloud into dashboard alerts.

Runs every 5 minutes (launchd com.emanantvisuals.watch). Read-only on the mailbox. In prod most runs are a
quick check (iCloud envelope lists vs a local cache, no Supabase); see quick_check().
- Website form (Formspree)  -> new lead (Unanswered) + alert
- Chase Zelle "You received money" -> payment import + alert
- Email from a known client      -> alert ("client replied")
- Email that looks like an inquiry from someone new -> alert ("possible inquiry")  # leak-check: allow: the app word "inquiry" (default lead name), not client data
Alerts stay on the dashboard until someone marks them handled.
"""
import json, os, re, subprocess, sys, email, html, datetime, fcntl, urllib.request
from email import policy
from email.utils import getaddresses, parsedate_to_datetime
import evenv
import evtime
import db

HERE = os.path.dirname(os.path.abspath(__file__))
API = os.environ.get("EV_API", "http://127.0.0.1:8787")         # the dashboard server on this Mac
FULL = 3000        # characters of an email kept on its alert, so the whole message can be read in the app (Ibrahim 11/24)
SHADOW = os.environ.get("EV_SHADOW") == "1"                     # test run: no pop-ups, no Zelle import
MAX_TRIES = 3                                                   # then a person is asked to look
LOCK_PATH = os.path.expanduser(os.environ.get("EV_WATCH_LOCK", "~/Library/Caches/emanant-hq/watch.lock"))
INQ = re.compile(r"\b(wedding|nikkah|nikah|walima|valima|mehndi|mehendi|shaadi|baraat|engagement|photograph\w*|photo ?shoot|session|quote|pricing|price|package|availab\w*|book(ing)?|inquir\w*|event|reception|graduation|maternity)\b", re.I)
NOISE = re.compile(r"(no-?reply|noreply|newsletter|notification|mailer|marketing|news@|info@.*(shop|store)|tiktok|instagram|facebook|apple\.com|amazon|uber|doordash|linkedin|google\.com|pic-time\.com|godaddy\.com)", re.I)
OWN = evenv.need("EV_ICLOUD_LOGIN")
OWN_ADDRESSES = {OWN, *evenv.as_list("EV_BUSINESS_ADDRESSES")}  # mail from these is ours, never a lead
STRICT = re.compile(r"\b(wedding|nikkah|nikah|walima|valima|mehndi|mehendi|shaadi|baraat|photographer|photography|photo ?shoot|engagement (shoot|session|photos)|your (rates|pricing|packages)|quote)\b", re.I)

# Phase 8b: a client message that names a date -> the alert suggests Eman's quick call (second line, so the brief's
# one-line summary stays the same)
DATE_HINT = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.? \d{1,2}(st|nd|rd|th)?\b|\b\d{1,2}(st|nd|rd|th)? (of )?(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\b|\b\d{1,2}/\d{1,2}(/\d{2,4})?\b|\b20\d\d-\d{2}-\d{2}\b", re.I)
CALL_TIP = "\n📞 They mention a date: offer a quick 15-min call with Eman (ask what day/time works for them)."
def call_tip(*texts):
    return CALL_TIP if any(DATE_HINT.search(x or "") for x in texts) else ""

def hj(*args):
    r = subprocess.run(["himalaya", "--json", *args], capture_output=True, text=True, timeout=240)
    if r.returncode != 0: raise RuntimeError(r.stderr[-300:])
    return json.loads(r.stdout)

def raw(mid, mb="Inbox"):
    return subprocess.run(["himalaya", "message", "read", "--raw", "-m", mb, mid], capture_output=True, timeout=120).stdout

def text_of(m):
    try:
        part = m.get_body(preferencelist=("plain", "html")); t = part.get_content() if part else ""
        if part and part.get_content_type() == "text/html":
            t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", t, flags=re.S | re.I)))
    except Exception:
        t = ""
    return re.sub(r"\s+", " ", t)

def history(addr):
    """How many emails this address has exchanged with Eman (inbox + sent). >1 = a known contact, not a stranger."""
    n = 0
    for mb, q in (("Inbox", f"from {addr}"), ("Sent Messages", f"to {addr}")):
        try: n += len(hj("envelope", "search", "-m", mb, "-s", "5", q)["envelopes"])
        except Exception: pass
    return n

def post(path, body):
    if os.environ.get("EV_TEST_FAIL_POSTS") == "1":             # scripts/test_step2.py: simulate the server being down
        raise RuntimeError("test: server unavailable")
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json", "X-EV-Job": os.environ.get("EV_JOB_TOKEN", "")})
    return json.load(urllib.request.urlopen(req, timeout=20))

def notify(title, msg):
    if SHADOW: return
    t = title.replace('"', "'")[:80]; m = msg.replace('"', "'")[:180]
    subprocess.run(["osascript", "-e", f'display notification "{m}" with title "Emanant HQ" subtitle "{t}" sound name "Glass"'], capture_output=True)
    try:                                   # Phase 16: the same alert as a push to the phone app (never fails the run)
        import push
        push.send(title, msg, "/inbox")
    except Exception as ex:
        print("push skipped:", ex)

def ct_time(d):
    """An email's date (UTC 'YYYY-MM-DDTHH:MM:SSZ' or with an offset) -> Houston time 'YYYY-MM-DD HH:MM'."""
    try:
        t = datetime.datetime.fromisoformat((d or "").replace("Z", "+00:00"))
        if t.tzinfo is None:
            return (d or "")[:16].replace("T", " ")
        return evtime.now_ct(t.astimezone(datetime.timezone.utc)).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return (d or "")[:16].replace("T", " ")


FORM_KEYS = ("name", "email", "phone", "service", "date", "event date", "venue", "location", "guests", "budget", "message")

INTAKE_QUESTIONS = ("Multi-day: one line per day", "Start – end time", "Day-of contact (name + phone)", "If privacy: charged or complimentary?",
                    "Already paid anything? (amount + date)", "Travel fee (outside Greater Houston only)", "Venue / entry fees (if any)")

def intake_answers(m):
    """The intake form email's answers as {question: answer}, in order (multi-line answers are indented 4 spaces)."""
    t = ""
    for p in m.walk():
        if p.get_content_type() == "text/plain": t += p.get_content()
    out, cur = {}, None
    for line in t.splitlines():
        if line.startswith("    ") and cur: out[cur] += "\n" + line.strip(); continue
        k = next((q for q in INTAKE_QUESTIONS if line.startswith(q + ": ")), None)   # titles may contain ":" themselves
        if k: cur = k; out[k] = line[len(k) + 2:].strip(); continue
        mm = re.match(r"^([^:]{2,80}):\s(.*)$", line)
        if mm and not line.startswith(("Contract intake", "Submitted", "— EV-INTAKE")):
            cur = mm.group(1).strip(); out[cur] = mm.group(2).strip()
    return out

def signed_pdf_parts(m):
    """PDF attachments of an email, INCLUDING inline ones (11/29: two signed contracts were inline parts that an
    attachment-only reader skipped)."""
    out = []
    for p in m.walk():
        fn = p.get_filename() or ""
        if p.get_content_type() == "application/pdf" or fn.lower().endswith(".pdf"):
            data = p.get_payload(decode=True)
            if data and data.startswith(b"%PDF"): out.append((fn or "contract.pdf", data))
    return out

def file_signed_contracts(m, lead):
    """A client emailed a PDF that looks like a signed contract (mentions a signature + the client's name): file it on
    their page as a signed contract, labelled with its event date, and say so on the alert. Never for SHADOW runs."""
    if SHADOW: return []
    import base64, io
    filed = []
    for fn, data in signed_pdf_parts(m)[:3]:
        try:
            import pypdf
            txt = " ".join((pg.extract_text() or "") for pg in pypdf.PdfReader(io.BytesIO(data)).pages[:12])
        except Exception:
            continue
        toks = [t for t in re.findall(r"[a-z]{3,}", lead["client"].lower()) if t not in ("and", "the", "planner")]
        if not (re.search(r"signature|signed|sign here", txt, re.I) and re.search(r"agreement|contract", txt, re.I) and any(t in txt.lower() for t in toks)):
            continue
        has = bool((lead.get("contract_terms") or {}).get("signed_file"))
        try:
            r = post("/api/contract/upload-signed", {"id": lead["id"], "filename": fn if fn.lower().endswith(".pdf") else fn + ".pdf",
                                                     "data": base64.b64encode(data).decode(), "mode": "add" if has else ""})
            filed.append(f"Signed contract filed on their page ({r.get('label') or 'no date found'}): check it")
        except Exception as ex:
            filed.append(f"Looks like a signed contract ({fn}) but filing failed: upload it from their page ({str(ex)[:60]})")
    return filed

def form_fields(t):
    """The website form's answers only (Formspree email): the part after "had to say:" and before the
    "Submitted <time>" footer, split on the form's own field names, so an empty message stays empty (it used to pick
    up the footer) and a colon inside the message ("Time: 5pm") doesn't cut it off. HTML entities decoded."""
    body = re.split(r"had to say:\s*", t, maxsplit=1)[-1]
    body = re.split(r"\s*Submitted \d{1,2}:\d{2}\s*[AP]M\b", body, maxsplit=1)[0]
    keys = "|".join(re.escape(k) for k in FORM_KEYS)
    out = {}
    marks = list(re.finditer(rf"(?:^|\s)({keys}):\s*", body, re.I))
    for i, mk in enumerate(marks):
        k = mk.group(1).lower()
        if k in out: continue                     # first occurrence = the form field; later "name:" is message text
        end = len(body) if k == "message" else (marks[i + 1].start() if i + 1 < len(marks) else len(body))
        out[k] = html.unescape(body[mk.end():end]).strip()
        if k == "message": break                  # the message is the last field: everything after belongs to it
    return out

def field(t, name):
    m = re.search(rf"\b{name}:\s*(.+?)(?=\s+\w+:\s|\s+Submitted\b|$)", t, re.I)
    return m.group(1).strip() if m else ""

class State:
    """Which emails were handled. JSON mode: watch_state.json (seen + retry counts). Supabase: the
    emails table (status + attempts) and app_state 'watch_state' (since / last_run / last_ok).
    An email counts as seen only once it was handled (processed or skipped), or after MAX_TRIES
    failures that a person was alerted about."""

    def __init__(self):
        self.meta = db.doc_read("watch_state") or {}
        if db.CLOUD:
            self.rows = db.email_rows()
        else:
            self.rows = {k: ("processed", 0) for k in self.meta.get("seen", [])}
            self.rows.update({k: ("failed", n) for k, n in (self.meta.get("retry") or {}).items()})
        self.changed = {}

    def seen(self, key):
        r = self.rows.get(key)
        return bool(r) and (r[0] in ("processed", "skipped") or (r[0] == "failed" and r[1] >= MAX_TRIES))

    def attempts(self, key):
        return (self.rows.get(key) or ("", 0))[1]

    def mark(self, key, status, folder, attempts=None):
        a = self.attempts(key) if attempts is None else attempts
        self.rows[key] = (status, a)
        self.changed[key] = (key, folder, status, a)

    def save(self, all_ok):
        y = (evtime.today_ct() - datetime.timedelta(days=1)).isoformat()
        prev_ok = self.meta.get("last_ok")
        meta = {"since": min(y, prev_ok) if prev_ok else (y if all_ok else self.meta.get("since") or y),
                "last_run": evtime.now_ct().isoformat(timespec="seconds"),
                "last_ok": y if all_ok else prev_ok}
        if db.CLOUD:
            db.emails_upsert(list(self.changed.values()))
            db.doc_write("watch_state", meta)
        else:
            done = sorted(k for k, r in self.rows.items() if self.seen(k))[-3000:]
            retry = {k: r[1] for k, r in self.rows.items() if r[0] == "failed" and r[1] < MAX_TRIES}
            out = {"since": meta["since"], "seen": done, "last_run": meta["last_run"], "last_ok": meta["last_ok"]}
            if retry: out["retry"] = retry
            db.doc_write("watch_state", out)


def heartbeat(ok):
    """Proof of life: a heartbeat in the database every run, and (only when everything worked) a ping
    to the free healthchecks.io monitor in EV_HEALTHCHECK_URL, which emails Ibrahim + Eman if the Mac
    goes quiet. Never fails the run."""
    try:
        now = evtime.now_ct().isoformat(timespec="seconds")
        prev = (db.doc_read("heartbeat_watch") or {}).get("last_ok_at") if not ok else None
        db.doc_write("heartbeat_watch", {"at": now, "ok": ok, "shadow": SHADOW, "last_ok_at": now if ok else prev})
    except Exception as ex:
        ok = False      # database unreachable: no "all good" ping, so healthchecks.io alerts if it lasts
        print("heartbeat not saved:", ex)
    url = os.environ.get("EV_HEALTHCHECK_URL")
    if ok and url and not SHADOW:
        try: urllib.request.urlopen(url, timeout=10).read()
        except Exception as ex: print("healthcheck ping failed:", ex)


def search_all(mailbox, since, size=200, max_pages=25):
    """Every envelope since `since`, page by page (a laptop offline for weeks can have more than one
    page; the old single page silently skipped the rest once `since` moved on)."""
    out = []
    for page in range(1, max_pages + 1):
        got = hj("envelope", "search", "-m", mailbox, "-s", str(size), "-p", str(page), f"after {since} order by date asc")["envelopes"]
        out.extend(got)
        if len(got) < size:
            return out
    raise RuntimeError(f"{mailbox}: more than {size * max_pages} emails since {since}; not marking the run OK")


# ---- Phase 8: cheap check. Most runs find no new mail; a full run downloads the whole dataset from
# Supabase (~300-400 KB). The quick check asks iCloud for the envelope lists only (same folders, same
# window, same keys as the full run) and compares them with a local cache that is written only after a
# full run's state is saved in Supabase. The cache can only cause an EXTRA full run, never a skipped
# email: anything unknown, missing, failed or unreadable -> full run.
QUICK = os.environ.get("EV_WATCH_QUICK") == "1"                 # prod launchd job only; tests run full every time
CACHE_PATH = os.path.expanduser(os.environ.get("EV_WATCH_CACHE", "~/Library/Caches/emanant-hq/watch_quick.json"))
CACHE_V = 1
FULL_AT = ((6, 45), (21, 0))       # forced full runs: before the 7 AM brief (sign-by reminders) + end-of-day sweep
FULL_MAX_GAP = datetime.timedelta(hours=12)


def env_key(e):
    """The exact key the full run uses for an Inbox/Junk envelope."""
    mid = e.get("message-id")
    return mid or f"{'junk' if e.get('junk') else 'inbox'}:{e['id']}"


def unread_flags(envs):
    return {(e.get("message-id") or e["id"]): not any(f.get("iana") == "seen" for f in e.get("flags", [])) for e in envs}


def full_due(c, now):
    """Reason a full run is needed regardless of mail, or '' if none."""
    try:
        last = datetime.datetime.fromisoformat(c["last_full"])
    except Exception:
        return "no last full run"
    if not c.get("ok"):
        return "last full run had failures"
    if not (now - FULL_MAX_GAP < last <= now):
        return "last full run over 12 h ago (or clock moved)"
    for h, m in FULL_AT:
        b = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if last < b <= now:
            return f"scheduled sweep {h:02d}:{m:02d}"
    return ""


def quick_check(now=None):
    """'' = nothing new since the last full run (safe to stop), else the reason a full run is needed."""
    now = now or evtime.now_ct()
    try:
        with open(CACHE_PATH) as fh:
            c = json.load(fh)
        if c.get("v") != CACHE_V or not isinstance(c.get("seen"), list) or not c.get("since"):
            return "cache unreadable"
    except Exception:
        return "no cache"
    why = full_due(c, now)
    if why:
        return why
    seen = set(c["seen"])
    try:
        envs = search_all("Inbox", c["since"]) + [dict(j, junk=True) for j in search_all("Junk", c["since"])]
        sent = search_all("Sent Messages", c["since"])
    except Exception as ex:
        return f"mailbox check failed ({str(ex)[:80]})"
    for e in envs:
        if env_key(e) not in seen and not (not e.get("message-id") and e["id"] in seen):
            return "new mail"
    for e in sent:
        if "sent:" + (e.get("message-id") or e["id"]) not in seen:
            return "new sent mail"
    if unread_flags(envs) != c.get("flags"):
        return "read/unread changed"
    return ""


def write_cache(S, since, flags, ok):
    """After the full run's state is saved: what the next quick checks compare against."""
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    c = {"v": CACHE_V, "since": since, "seen": sorted(k for k in S.rows if S.seen(k)), "flags": flags, "ok": bool(ok),
         "last_full": evtime.now_ct().isoformat(timespec="seconds")}
    tmp = CACHE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(c, fh)
    os.replace(tmp, CACHE_PATH)


def drop_cache():
    try:
        os.remove(CACHE_PATH)
    except FileNotFoundError:
        pass


def main():
    os.makedirs(os.path.dirname(LOCK_PATH), exist_ok=True)
    lock = open(LOCK_PATH, "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)        # one run at a time
    except BlockingIOError:
        print("another run is still going; skipped"); return
    if QUICK:
        why = quick_check()
        if not why:
            heartbeat(True)
            print(f"{datetime.datetime.now():%Y-%m-%d %H:%M} quick check: no new mail")
            return
        drop_cache()          # a full run that dies half-way must not leave a cache that looks current
        print("full run:", why)
    S = State()
    st = S.meta
    all_ok = True
    # always look back 3 days (IMAP "after" is strict and mail can arrive late around midnight); `seen` dedupes
    since = min(st.get("since") or "9999", (evtime.today_ct() - datetime.timedelta(days=3)).isoformat())
    envs = search_all("Inbox", since)
    junk_ok = True
    try:  # also screen Junk so inquiries caught by the spam filter aren't missed
        for j in search_all("Junk", since):
            j["junk"] = True; envs.append(j)
    except Exception as ex:
        junk_ok = False
        print("junk scan skipped:", ex)
    data = json.load(urllib.request.urlopen(API + "/api/data", timeout=20))
    known = {}
    for l in data["leads"]:          # a client writes from their first address, a second address, or the one on their contract
        for a in (l.get("src_email"), l.get("alt_email"), ((l.get("contract_terms") or {}).get("fields") or {}).get("client_email")):
            if a and a.strip(): known.setdefault(a.strip().lower(), l)
    ignore = [x.lower() for x in data.get("ignore_senders", [])]
    watching = set(x.lower() for x in data.get("watch_senders", []))
    FREE = {"gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "hotmail.com", "outlook.com", "live.com", "msn.com", "icloud.com",
            "me.com", "mac.com", "aol.com", "proton.me", "protonmail.com", "comcast.net", "att.net", "sbcglobal.net", "verizon.net", "gmx.com"}
    ignore = [x for x in ignore if not (x.startswith("@") and x[1:] in FREE)]   # a whole free-mail domain is never blocked
    blocked = lambda f: any(f == x or (x.startswith("@") and (f.endswith(x) or f.endswith("." + x[1:]))) for x in ignore)
    def handle(e, key):
        """Returns 'alert' (an alert was posted) or 'skipped'. Raises on failure (retried next run)."""
        frm = (e["from"][0]["email"] if e.get("from") else "").lower()
        name = (e["from"][0].get("name") if e.get("from") else "") or frm
        subj = e.get("subject") or ""
        when = ct_time(e.get("date", ""))
        if frm in OWN_ADDRESSES: return "skipped"
        if "docuseal" in frm and re.search(r"complet|signed", subj, re.I):
            m = email.message_from_bytes(raw(e["id"], "Junk" if e.get("junk") else "Inbox"), policy=policy.default); t = text_of(m)
            hay = (subj + " " + t).lower()
            cands = [l for l in data["leads"] if l.get("contract_terms") and l.get("contract") != "signed"]
            def score(l):
                sc = 0
                if l.get("src_email") and l["src_email"].lower() in hay: sc += 5
                ce = ((l["contract_terms"].get("fields") or {}).get("client_email") or "").strip().lower()
                if ce and ce != (l.get("src_email") or "").lower() and ce in hay: sc += 5
                toks = set(re.findall(r"[a-z]{3,}", (l["client"] + " " + l["contract_terms"]["fields"].get("client_names", "")).lower())) - {"and", "the", "via"}
                sc += sum(1 for x in toks if x in hay)
                return sc
            ranked = sorted(((score(l), l) for l in cands), key=lambda x: -x[0])
            pdf = next((b for fn, b in signed_pdf_parts(m) if not fn.lower().startswith("audit log")), None)   # inline parts too
            if ranked and ranked[0][0] >= 2 and (len(ranked) == 1 or ranked[0][0] > ranked[1][0]):
                import base64
                lead = ranked[0][1]
                post("/api/contract-signed", {"lead_id": lead["id"], "pdf_b64": base64.b64encode(pdf).decode() if pdf else None})
                notify("Contract signed 🎉", lead["client"] + (" · signed PDF saved" if pdf else " · download the signed PDF from DocuSeal"))
            else:
                post("/api/alert-new", {"type": "contract_signed", "title": "DocuSeal: signed contract (match needed)", "detail": subj + " — couldn't tell which client; set their Contract to Signed in the dashboard.", "email_id": key, "at": when})
                notify("Signed contract received", subj)
        elif subj.startswith("[EV Intake]"):
            # Eman's Google Form "Contract Intake" (11/30): every answer of one client, emailed by the form's script.
            m = email.message_from_bytes(raw(e["id"], "Junk" if e.get("junk") else "Inbox"), policy=policy.default); t = text_of(m)
            if "EV-INTAKE-V1" not in t: return "skipped"
            ans = intake_answers(m)
            who = ans.get("Client full name(s)") or subj[12:].split(" – ")[0] or "New client"
            cem = (ans.get("Email") or "").strip().lower()
            day = ans.get("Event date (one-day events)", "")
            multi = ans.get("Multi-day: one line per day", "")
            match = [l for l in data["leads"] if cem and cem in ((l.get("src_email") or "").lower(), (l.get("alt_email") or "").lower())] or \
                    [l for l in data["leads"] if l["client"].strip().lower() == who.strip().lower() and l.get("status") in ("unanswered", "open", "booked")]
            detail = "Contract details from Eman's intake form. Open the client → Create contract (or tell Claude).\n\n" + \
                     "\n".join(f"{k}: {v}" for k, v in ans.items())
            body = {"type": "intake", "title": f"Contract details ready: {who}", "detail": detail[:3200], "email_id": key, "from_email": cem, "at": when}
            if match: body["lead_id"] = match[0]["id"]
            else:
                body["create_lead"] = {"client": who, "channel": ans.get("How did they reach us?") or "Intake form", "src_email": cem,
                                       "notes": f"Intake form {when[:10]}: " + "; ".join(f"{k}: {v}" for k, v in ans.items())[:900],
                                       "event": day if re.match(r"^\d{4}-\d{2}-\d{2}$", day) else "", "event_text": (day or multi.split("\n")[0])[:120]}
            post("/api/alert-new", body); notify("Contract details ready", who)
        elif "formspree" in frm and not subj.lower().startswith("new submission"):
            return "skipped"  # Formspree account mail (verification etc.), not an inquiry  # leak-check: allow: the app word "inquiry" (default lead name), not client data
        elif "formspree" in frm:
            m = email.message_from_bytes(raw(e["id"], "Junk" if e.get("junk") else "Inbox"), policy=policy.default); t = text_of(m)
            ff = form_fields(t)
            rt = getaddresses([m.get("Reply-To", "")]); cem = (rt[0][1] if rt else ff.get("email", "")).lower()
            cname = ff.get("name") or cem; svc = ff.get("service", "")
            extra = " · ".join(f"{k.capitalize()}: {v}" for k, v in ff.items() if k not in ("name", "email", "service", "message") and v)
            msg = (ff.get("message") or "(no message written on the form)") + (f" · {extra}" if extra else "")
            body = {"type": "new_inquiry", "title": f"New website inquiry: {cname}", "detail": f"{svc} — {msg}"[:FULL] + call_tip(svc, msg), "email_id": key, "from_email": cem, "at": when,  # leak-check: allow: the app word "inquiry" (default lead name), not client data
                    "create_lead": {"client": cname, "channel": "Website form", "src_email": cem, "notes": f"{svc}: {msg}"[:900], "event_text": ""}}
            post("/api/alert-new", body); notify("New website inquiry", f"{cname}: {svc}")  # leak-check: allow: the app word "inquiry" (default lead name), not client data
        elif "chase.com" in frm and "received money" in subj.lower():
            if not SHADOW:
                z = subprocess.run([sys.executable, os.path.join(HERE, "zelle_import.py")], capture_output=True, timeout=600)
                if z.returncode != 0: raise RuntimeError("zelle import failed: " + z.stderr.decode()[-200:])
            m = email.message_from_bytes(raw(e["id"], "Junk" if e.get("junk") else "Inbox"), policy=policy.default); t = text_of(m)
            amt = re.search(r"\$\s?([\d,]+\.\d{2})", t); who = re.search(r"([A-Z][\w'.-]+(?: [A-Z][\w'.-]+){0,3}) sent you money", t)
            a = amt.group(1) if amt else "?"; w = who.group(1) if who else "someone"
            post("/api/alert-new", {"type": "payment", "title": f"Zelle received: ${a} from {w}", "detail": "Check it's matched to the right booking (Financials → Payments received).", "email_id": key, "at": when})
            notify("Payment received", f"${a} from {w}")
        elif frm in watching and frm not in known:
            m = email.message_from_bytes(raw(e["id"], "Junk" if e.get("junk") else "Inbox"), policy=policy.default); t = text_of(m)
            fresh = re.split(r"\sOn .{5,80} wrote:", t)[0][:FULL]
            if STRICT.search(subj + " " + fresh) or INQ.search(fresh):
                post("/api/alert-new", {"type": "possible_inquiry", "title": f"Replied with details: {name}", "detail": fresh + call_tip(subj, fresh), "email_id": key, "from_email": frm, "at": when})
                notify("Inquiry details received", f"{name}: {fresh[:80]}")  # leak-check: allow: the app word "inquiry" (default lead name), not client data
            else:
                post("/api/alert-new", {"type": "email", "title": f"Reply not about photography: {name}", "detail": "Auto-ignored. Reopen if this is wrong. " + fresh[:400], "email_id": key, "from_email": frm, "at": when, "done": True})
        elif frm in known:
            l = known[frm]
            m = email.message_from_bytes(raw(e["id"], "Junk" if e.get("junk") else "Inbox"), policy=policy.default)
            body = re.split(r"\sOn .{5,80} wrote:", text_of(m))[0][:FULL].strip()
            filed = file_signed_contracts(m, l)
            if filed: body = "📎 " + "; ".join(filed) + "\n\n" + body
            post("/api/alert-new", {"type": "client_email", "title": f"Email from {l['client']}", "detail": (subj + " — " + body).strip(" —"), "email_id": key, "from_email": frm, "lead_id": l["id"], "at": when})
            notify("Client emailed", f"{l['client']}: {subj}")
        elif not NOISE.search(frm) and not blocked(frm):
            m = email.message_from_bytes(raw(e["id"], "Junk" if e.get("junk") else "Inbox"), policy=policy.default)
            t = text_of(m)
            # ads/newsletters: mailing-list headers or an unsubscribe link -> not a person writing to us
            if m.get("List-Unsubscribe") or m.get("List-Id") or (m.get("Precedence", "").lower() in ("bulk", "list")) or re.search(r"unsubscribe|opt[- ]out|view (this email )?in (your )?browser", t, re.I):
                return "skipped"
            hit = INQ.search(subj) or STRICT.search(t[:1500])
            if not hit:
                # vague message ("are you free March 3?") from someone who has never emailed before -> ask what it's about
                vague = re.search(r"\b(free|available|availability|book|booking|rates?|prices?|cost|how much|quote|interested|hire|services?)\b", subj + " " + t[:800], re.I) or \
                        re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d{1,2}\b|\b\d{1,2}/\d{1,2}\b", t[:800], re.I)
                if not vague or len(t) > 2500 or history(frm) > 1: return "skipped"
                post("/api/alert-new", {"type": "unclear", "title": f"Unclear message: {name}" + (" (in Junk!)" if e.get("junk") else ""), "detail": (subj + " — " + t[:FULL]).strip(" —") + call_tip(subj, t[:1500]), "email_id": key, "from_email": frm, "at": when})
                notify("Unclear message", f"{name}: {subj or t[:60]}")
                return "alert"
            post("/api/alert-new", {"type": "possible_inquiry", "title": f"Possible inquiry: {name}" + (" (in Junk!)" if e.get("junk") else ""), "detail": (subj + " — " + re.split(r"\sOn .{5,80} wrote:", t)[0][:FULL]).strip(" —") + call_tip(subj, t[:1500]), "email_id": key, "from_email": frm, "at": when})  # leak-check: allow: the app word "inquiry" (default lead name), not client data
            notify("Possible inquiry", f"{name}: {subj}")  # leak-check: allow: the app word "inquiry" (default lead name), not client data
        else:
            return "skipped"   # newsletter / noise / blocked sender
        return "alert"

    made = 0
    for e in envs:
        mid = e.get("message-id")
        folder = "junk" if e.get("junk") else "inbox"
        key = mid or f"{folder}:{e['id']}"
        if S.seen(key) or (not mid and S.seen(e["id"])): continue     # older runs keyed by bare id
        try:
            out = handle(e, key)
            S.mark(key, "processed" if out == "alert" else "skipped", folder)
            made += out == "alert"
        except Exception as ex:
            all_ok = False
            n = S.attempts(key) + 1
            print("error on", e["id"], ex)
            if n >= MAX_TRIES:
                try:   # give up only once a person has been told
                    post("/api/alert-new", {"type": "unclear", "title": "Couldn't process an email (check the inbox)",
                                            "detail": f"{(e.get('subject') or '')[:200]} — tried {n} times: {str(ex)[:200]}", "email_id": key,
                                            "from_email": (e["from"][0]["email"] if e.get("from") else "").lower(), "at": ct_time(e.get("date", ""))})
                    S.mark(key, "failed", folder, n)
                except Exception as ex2:
                    print("could not alert about", e["id"], ex2); S.mark(key, "failed", folder, n - 1)
            else:
                S.mark(key, "failed", folder, n)
    # look back from the LAST SUCCESSFUL run (minus a day), so a sleeping/offline laptop never skips emails
    # sign-by reminders (7 days, 3 days, deadline) for contracts sent but not signed
    for l in data["leads"]:
        t = l.get("contract_terms") or {}
        if l.get("contract") != "sent" or not t.get("sign_by"): continue
        try:
            left = (datetime.date.fromisoformat(str(t["sign_by"])[:10]) - evtime.today_ct()).days
        except ValueError:
            print("bad sign-by date on", l.get("id")); continue      # one bad date must not stop the whole run
        for mark, msg in ((3, "3 days left to sign — send a friendly reminder"), (1, "1 day left to sign — last reminder"),
                          (0, "Sign-by deadline today — final notice: unsigned contracts become invalid; the date is not held"), (-1, "Sign-by date passed — offer expired; release the date or re-issue")):
            if (left == mark) or (mark == -1 and left < 0):
                try: post("/api/alert-new", {"type": "reminder", "title": f"{l['client']}: {msg}", "detail": f"Sign-by date {t['sign_by']}. Contract sent but not signed.", "email_id": f"signby:{l['id']}:{mark}", "lead_id": l["id"]})
                except Exception as ex: all_ok = False; print("reminder failed:", ex)
    # Zelle import on every full run too (review H2, 11/24): Eman often deletes the Chase emails before this watcher
    # sees them in the Inbox, and the importer also reads Deleted Messages
    if not SHADOW and not QUICK:
        try:
            z = subprocess.run([sys.executable, os.path.join(HERE, "zelle_import.py")], capture_output=True, timeout=600)
            if z.returncode != 0: all_ok = False; print("zelle import failed:", z.stderr.decode()[-300:])
        except Exception as ex:
            all_ok = False; print("zelle import skipped:", ex)
    # once a day: the deep contract sweep (all folders, inline PDFs, PDF text) files any signed contract a client sent
    # that isn't on their page yet, so nothing depends on a person finding it (Ibrahim 11/29: "no gaps")
    if not SHADOW and not QUICK:
        try:
            stamp = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".sweep_day")
            today_s = evtime.today_ct().isoformat()
            if not os.path.exists(stamp) or open(stamp).read().strip() != today_s:
                since = (evtime.today_ct() - datetime.timedelta(days=120)).isoformat()
                sw = subprocess.run([sys.executable, os.path.join(HERE, "scripts", "sweep_contracts.py"), "--file", "--since", since],
                                    capture_output=True, text=True, timeout=900)
                for line in sw.stdout.splitlines():
                    if not line.startswith("{"): continue
                    x = json.loads(line)
                    post("/api/alert-new", {"type": "contract_signed", "title": f"Signed contract filed: {x['client']}" if "error" not in x else f"Signed contract found, NOT filed: {x['client']}",
                                            "detail": (f"Found in Eman's email ({x['file']}) and added to their page" + (f" as {x['label']}" if x.get("label") else "") + ". Check it.") if "error" not in x else f"{x['file']}: {x['error']} — upload it from their page.",
                                            "email_id": f"sweep:{x['lead_id']}:{x['file']}", "lead_id": x["lead_id"], "at": evtime.now_ct().isoformat(timespec="minutes")})
                if sw.returncode == 0: open(stamp, "w").write(today_s)
                else: print("contract sweep failed:", sw.stderr[-300:])
        except Exception as ex:
            print("contract sweep skipped:", ex)
    # Eman's Sent folder: replying to a lead moves it from unanswered -> open (waiting on client) and records last contact
    try:
        sent = search_all("Sent Messages", since)
        byaddr = {}
        for l in data["leads"]:
            for a2 in (l.get("src_email"), l.get("alt_email")):
                if a2: byaddr.setdefault(a2.lower(), []).append(l)
        for e in sent:
            k = "sent:" + (e.get("message-id") or e["id"])
            if S.seen(k): continue
            day = ct_time(e["date"])[:10]
            try:
                for t in e.get("to", []) or []:
                    for l in byaddr.get((t.get("email") or "").lower(), []):
                        if l.get("status") in ("completed", "lost") and (l.get("inquiry") or "") < "2026-10-01": continue  # leak-check: allow: the app word "inquiry" (default lead name), not client data
                        if l.get("status") == "unanswered": post("/api/update", {"id": l["id"], "field": "status", "value": "open"}); l["status"] = "open"
                        if (l.get("last_contact") or "") < day: post("/api/update", {"id": l["id"], "field": "last_contact", "value": day}); l["last_contact"] = day
                S.mark(k, "processed", "sent")
            except Exception as ex:
                all_ok = False; S.mark(k, "failed", "sent", S.attempts(k) + 1); print("sent update failed:", ex)
    except Exception as ex:
        all_ok = False
        print("sent check skipped:", ex)
    flags = unread_flags(envs)
    flags_ok = True
    try:
        post("/api/alert-meta", flags)
    except Exception as ex:
        flags_ok = False
        print("unread sync skipped:", ex)
    S.save(all_ok)
    if QUICK:
        # only now is everything in Supabase; a failed unread sync is retried by forcing the next run to be full
        write_cache(S, since, flags if flags_ok else None, all_ok and junk_ok)
    heartbeat(all_ok)
    print(f"{datetime.datetime.now():%Y-%m-%d %H:%M} checked {len(envs)} emails, {made} alerts" + ("" if all_ok else " (some failed: will retry)"))

if __name__ == "__main__":
    main()
