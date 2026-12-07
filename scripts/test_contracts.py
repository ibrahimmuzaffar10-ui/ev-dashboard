"""Contract + payment-matching checks (pure functions and one local render; no database writes, no email).

    EV_BACKEND=supabase .venv/bin/python scripts/test_contracts.py     (expect: 52/52 ALL PASS; reads nothing live)

Uses made-up people only. The render check needs the contract wording (EV_CONTRACT_CONTENT_DIR) and the
renderer Python (EV_PYTHON); it is skipped where those are missing.
"""
import datetime, os, re, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE); sys.path.insert(0, os.path.join(HERE, "scripts"))
import server, zelle_import as z, send_contract as sc  # noqa: E402

results = []
def check(name, ok):
    results.append((name, bool(ok))); print(("PASS " if ok else "FAIL ") + name)

D = datetime.date
# sign-by: 7 days, or the day before the event if sooner, never before today
t0 = D(2026, 11, 23)
for ev, exp in ((None, "2026-11-30"), ("2026-11-28", "2026-11-27"), ("2026-12-19", "2026-11-30"),
                ("2026-11-24", "2026-11-23"), ("2026-11-23", "2026-11-23"), ("2026-12-01", "2026-11-30")):
    check(f"sign_by event={ev}", server.sign_by_date(t0, [ev] if ev else []) == exp)

terms = {"fields": {"client_names": "Test Person", "first_names": "Test", "privacy_option": "Full Privacy (+$N)".replace("N", "1"),
                    "session_type": "Engagement Shoot", "client_email": "test" + "@" + "example.com"},
         "days": [{"event": "Shoot", "date": "2026-12-05", "start": "4 PM", "end": "6 PM", "hours": "2"}],
         "plan": [{"label": "Final balance", "due": "2026-12-05", "amount": 40}], "issue": "2026-11-23", "sign_by": "2026-11-30",
         "total": 50, "retainer": 10}
plan = server.plan_from_terms(terms, "2026-11-30")
check("plan: deposit + installments, all unpaid", [(x["amount"], x["paid"]) for x in plan] == [(10, False), (40, False)])
check("plan: deposit due by sign-by", plan[0]["due"] == "2026-11-30")
check("plan total = contract total", sum(x["amount"] for x in plan) == terms["total"])

os.environ["EV_REP_NAME"] = "Rep Name"
f = server.build_fill(terms)
check("privacy line has no fee", f["privacy_option"] == "Full Privacy")
check("rep pre-signs", f["rep_name"] == "Rep Name" and f["rep_presign"] is True)
check("offer days = 7", f["offer_days"] == 7)
t2 = dict(terms, fields=dict(terms["fields"], privacy_option=""))
check("no privacy tier = Standard usage", server.build_fill(t2)["privacy_option"] == "Standard usage")

check("plan check: lines add up to the balance", server.plan_ok([{"amount": 20}, {"amount": 20}], 50, 10))
check("plan check: zero lines refused", not server.plan_ok([{"amount": 0}, {"amount": 0}], 50, 20))
check("plan check: wrong sum refused", not server.plan_ok([{"amount": 10}], 50, 10))

# client email
to, subj, body = sc.contract_email(terms, "https://docuseal.com/s/TEST", 2026)
check("email: Hi + first name", body.startswith("Hi Test,"))
check("email: event lower case, date", "your engagement shoot on Sat Dec 5 is ready" in body)
check("email: sign-by in subject + body", "sign by Nov 30" in subj and "Please sign by Nov 30" in body)
check("email: deposit amount", "the " + "$" + "10 deposit" in body)
t3 = dict(terms, fields=dict(terms["fields"], first_names="Dr. Test"))
check("email: title skipped", sc.contract_email(t3, "x", 2026)[2].startswith("Hi Test,"))

# --draft (free DocuSeal plan): the approved email goes to Eman's Drafts, never sent and never queued
import types  # noqa: E402
got = []
sys.modules["mailer"] = types.SimpleNamespace(build=lambda to, s_, b: ("MSG", to, s_), save_draft=lambda m: got.append(("draft", m)))
real_q = sc.db.outbox_enqueue
sc.db.outbox_enqueue = lambda to, s_, b: got.append(("outbox", to))
try:
    w = sc.deliver("c" + "@" + "x.test", "S", "B", True)
    check("draft: saved in Eman's Drafts only", got == [("draft", ("MSG", "c" + "@" + "x.test", "S"))] and "Drafts" in w)
    got.clear(); sc.deliver("c" + "@" + "x.test", "S", "B", False)
    check("no --draft: queued to the client (outbox), no draft", got == [("outbox", "c" + "@" + "x.test")])
finally:
    sc.db.outbox_enqueue = real_q; sys.modules.pop("mailer", None)

# Zelle matching: one person's name at a time; never above the booking total
lead = {"id": "L900", "client": "Kiwi Lime & Mango Y (planner Plum)", "total": 300, "contract_terms": {"fields": {"client_names": "Kiwi Lime"}}}
toks = lambda s: set(re.findall(r"[a-z]{3,}", (s or "").lower())) - {"and", "the", "via", "muhammad", "mohammad", "ali"}  # leak-check: allow: very common names excluded from fuzzy matching (same list as zelle_import.py), not a person
hit = lambda payer: any(len(toks(payer) & toks(seg)) >= min(2, len(toks(payer))) for seg in z.name_segments(lead))
check("match: Kiwi Lime", hit("KIWI LIME"))
check("match: one-name payer MANGO matches its person", hit("MANGO"))
check("no match: Mango Lime (two people mixed)", not hit("MANGO LIME"))
pays = [{"lead_id": "L900", "amount": 200}]
check("over total: 200 + 100 = 300 ok", not z.over_total(lead, {"amount": 100}, pays))
check("over total: 200 + 150 > 300 held", z.over_total(lead, {"amount": 150}, pays))
check("over total: counts this run's matches", z.over_total(lead, {"amount": 100}, pays, extra=50))

# credit vs link only (11/29: auto-linked Zelles never raised "paid" on bookings without a plan)
plain = {"id": "L901", "client": "Fig Date", "total": 300, "paid": 100}
check("credit: paid = linked -> credit", z.should_credit(plain, [{"lead_id": "L901", "amount": 100}]))
check("credit: hand-typed paid > linked -> link only", not z.should_credit(plain, [{"lead_id": "L901", "amount": 50}]))
check("credit: unpaid plan line -> credit", z.should_credit(dict(plain, schedule=[{"paid": False}]), []))
check("credit: sent contract -> credit", z.should_credit(dict(plain, contract_terms={"x": 1}, contract="sent"), []))

# website form (Formspree) reader: answers only, never the footer
import watch  # noqa: E402
foot = " Submitted 03:15 AM - 29 November 2026 --- You are receiving this because you confirmed this email address on Formspree."
f1 = watch.form_fields("Here's what they had to say: name: Fig Date email: " + "f" + "@" + "x.test" + " service: Wedding message:" + foot)
check("form: empty message stays empty (no footer)", f1.get("message") == "" and f1.get("service") == "Wedding")
f2 = watch.form_fields("had to say: name: Fig Date email: " + "f" + "@" + "x.test" + " service: Walima message: Dec 5 at the hall. Time: 5pm &amp; after" + foot)
check("form: colon inside message kept, entities decoded", f2.get("message") == "Dec 5 at the hall. Time: 5pm & after")
check("form: name parsed", f2.get("name") == "Fig Date")

# client emails back a signed contract as an INLINE pdf (11/29 miss): found and filed; unsigned/other PDFs ignored
from email.message import EmailMessage  # noqa: E402
def tiny_pdf(text):
    body = f"BT /F1 12 Tf 50 750 Td ({text}) Tj ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>stream\n" % len(body) + body + b"\nendstream", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1): offs.append(len(out)); out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out); out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    return out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, x)
def mail(pdf, inline=True):
    m = EmailMessage(); m["Subject"] = "Re: Xmas"; m.set_content("Here you go!")
    m.add_attachment(pdf, maintype="application", subtype="pdf", filename="Package.pdf", disposition="inline" if inline else "attachment")
    return m
check("inline pdf is found", len(watch.signed_pdf_parts(mail(tiny_pdf("x")))) == 1)
calls = []
watch.post = lambda path, body: (calls.append((path, body["id"], body["mode"])), {"label": "Dec 5, 2026"})[1]
watch.SHADOW = False
lead = {"id": "L902", "client": "Fig Date", "contract_terms": {}}
out = watch.file_signed_contracts(mail(tiny_pdf("Agreement Client Signature Fig Date 12/05/2026")), lead)
check("signed contract from the client gets filed", calls == [("/api/contract/upload-signed", "L902", "")] and "Dec 5, 2026" in out[0])
calls.clear(); watch.file_signed_contracts(mail(tiny_pdf("Pricing guide 2027 packages")), lead)
check("a non-contract PDF is not filed", calls == [])
calls.clear(); watch.file_signed_contracts(mail(tiny_pdf("Agreement Client Signature Other Person")), lead)
check("someone else's contract is not filed", calls == [])

# Inbox 12/4: past event dates -> lost; Eman's sent email clears what she answered and joins the timeline
mk = lambda i, st, ev, **k: dict(id=i, client="T", status=st, event=ev, contract=k.get("c", "n/a"), contract_terms=k.get("t"))
d = {"leads": [mk("L1", "open", "2026-12-01"), mk("L2", "unanswered", "2026-12-10"), mk("L3", "booked", "2026-11-01"),
               mk("L4", "open", "2026-11-01", c="signed"), mk("L5", "open", ""), mk("L6", "open", "2026-12-01", t={"days": [{"date": "2026-12-01"}, {"date": "2026-12-20"}]})],
     "alerts": [{"id": "A0001", "lead_id": "L1", "type": "client_email", "done": False}, {"id": "A0002", "lead_id": None, "type": "payment", "done": False}]}
closed = server.close_past_dates(d, "2026-12-04")
check("date passed: only the open past one closes", closed == ["L1"] and d["leads"][0]["status"] == "lost" and d["leads"][0]["lost_reason"] == "date_passed")
check("date passed: its open message leaves the Inbox", d["alerts"][0]["done"] is True and d["alerts"][1]["done"] is False)
check("date passed: multi-day with a future day stays open", d["leads"][5]["status"] == "open")
d = {"leads": [], "alerts": [{"id": "A0001", "lead_id": "L7", "type": "client_email", "at": "2026-12-03 18:16", "done": False},
                             {"id": "A0002", "lead_id": "L7", "type": "client_email", "at": "2026-12-04T09:00", "done": False},
                             {"id": "A0003", "lead_id": "L7", "type": "reminder", "at": "2026-12-01T09:00", "done": False}]}
al = server.log_reply(d, "L7", "2026-12-04 08:30", "Re: hi", "Talk soon", "sent:x", "2026-12-04")
check("reply: earlier message cleared, later one + reminder stay", [a["done"] for a in d["alerts"][:3]] == [True, False, False])
check("reply: logged as a handled 'sent' entry", al and al["type"] == "sent" and al["done"] and al["lead_id"] == "L7" and al["id"] == "A0004")
check("reply: same sent email never logged twice", server.log_reply(d, "L7", "2026-12-04 08:30", "Re: hi", "", "sent:x", "2026-12-04") is None and len(d["alerts"]) == 4)

# 12/6 mail-style Inbox: /api/mail sends or saves to Eman's Drafts (outbox "draft:" prefix), threads on a real email, attaches pamphlets
class FakeH:
    _mail = server.H._mail
    def _send(self, code, body, ctype=None): self.out = (code, body)
def mailcase(body, alerts=None, leads=None, files=None):
    q, saved = [], []
    real = (server.db.CLOUD, server.db.outbox_enqueue, server.db.file_get, server.store)
    server.db.CLOUD = True
    server.db.outbox_enqueue = lambda to, s, b, r=None, f=(): q.append((to, s, r, [x[0] for x in f])) or "<m@x>"
    server.db.file_get = lambda k: (files or {}).get(k)
    server.store = lambda d, ch: saved.append(ch)
    try:
        dd = {"leads": leads or [], "alerts": alerts or []}; h = FakeH(); h._mail(dd, body); return h.out, q, dd, saved
    finally:
        server.db.CLOUD, server.db.outbox_enqueue, server.db.file_get, server.store = real
cli = "c" + "@" + "x.test"
A = lambda i, t, at, eid, **k: dict(id=i, type=t, at=at, email_id=eid, lead_id=k.get("lead"), done=False, from_email=cli)
base = dict(to=cli, subject="Re: hi", body="Hi Test,\n\nThank you so much for reaching out!\n\nEman", ids=["A0002"])
alerts = [A("A0001", "new_inquiry", "2026-12-01 10:00", "form@x", lead="L9"), A("A0002", "client_email", "2026-12-03 10:00", "real@x", lead="L9"),
          A("A0003", "sent", "2026-12-02 10:00", "sent:mine@x", lead="L9")]
out, q, dd, saved = mailcase(dict(base, mode="send", lead_id="L9"), [dict(a) for a in alerts], [dict(id="L9", client="T", replied="no")])
check("mail send: queued to the client, threaded on their newest real email", out[0] == 200 and q == [(cli, "Re: hi", "real@x", [])])
check("mail send: their message handled, lead replied, sender watched", dd["alerts"][1]["done"] is True and dd["alerts"][0]["done"] is False and dd["leads"][0]["replied"] == "yes" and cli in dd["watch_senders"])
out, q, dd, saved = mailcase(dict(base, mode="draft", ids=["A0001"]), [dict(alerts[0])])
check("mail draft: 'draft:' outbox row, never threads on a website-form notice, stays in Inbox", out[0] == 200 and q == [("draft:" + cli, "Re: hi", None, [])] and dd["alerts"][0]["done"] is False and dd["alerts"][0].get("draft_saved"))
out, q, *_ = mailcase(dict(base, mode="send", lead_id="L9", ids=[]), [dict(alerts[2])], [dict(id="L9", client="T")])
check("mail: threads on Eman's own sent email (sent: prefix removed)", q and q[0][2] == "mine@x")
out, q, *_ = mailcase(dict(base, mode="send", pamphlets=["Guide 2026.pdf"]), files={"pamphlets/Guide 2026.pdf": ("application/pdf", b"%PDF-1")})
check("mail: pamphlet attached by name", out[0] == 200 and q[0][3] == ["Guide 2026.pdf"])
bad = [mailcase(dict(base, mode="send", to="not-an-email"))[0][0], mailcase(dict(base, mode="send", body="short"))[0][0],
       mailcase(dict(base, mode="send", body=base["body"] + " [Pick one: a / b]"))[0][0], mailcase(dict(base, mode="post"))[0][0],
       mailcase(dict(base, mode="send", pamphlets=["missing.pdf"]))[0][0], mailcase(dict(base, mode="send", subject=" "))[0][0]]
check("mail: bad address / too short / [Pick one] / bad mode / missing pamphlet / no subject all refused, nothing queued", bad == [400, 400, 400, 400, 404, 400])
try: server.pamphlet_name("../../etc/passwd"); ok = False
except ValueError: ok = True
check("pamphlet names: folders and odd types refused, safe names kept", ok and server.pamphlet_name("../x/2027 Guide (v2).pdf") == "2027 Guide (v2).pdf")
import outbox_send as ob  # noqa: E402
sent_or_saved = []
real_ob = (ob.tx, ob.DRY, ob.mailer.send, ob.mailer.save_draft)
ob.tx = lambda c, sql, **kw: []; ob.DRY = None
ob.mailer.send = lambda m: sent_or_saved.append(("send", m["To"])); ob.mailer.save_draft = lambda m: sent_or_saved.append(("draft", m["To"]))
try:
    ob.send_one(None, (1, "<a@x>", "draft:" + cli, "S", "B", None)); ob.send_one(None, (2, "<b@x>", cli, "S", "B", None))
finally:
    ob.tx, ob.DRY, ob.mailer.send, ob.mailer.save_draft = real_ob
check("Mac sender: 'draft:' rows go to Eman's Drafts (not sent), others are sent", sent_or_saved == [("draft", cli), ("send", cli)])

# one local render: one box ticked, deliverables, short-notice wording, signature row
if os.environ.get("EV_CONTRACT_CONTENT_DIR") and os.path.exists(server.VENV_PY):
    t4 = dict(terms, sign_by="2026-11-27", fields=dict(terms["fields"], image_estimate="99+ fully edited images · 1 roll of film"))
    out = os.path.join(tempfile.mkdtemp(), "t")
    try:
        server.render("contract", server.build_fill(t4), out)
        txt = subprocess.run([server.VENV_PY, "-c", "import pypdfium2,sys;d=pypdfium2.PdfDocument(sys.argv[1]);print(len(d));print(''.join(d[i].get_textpage().get_text_range() for i in range(len(d))))", out + ".pdf"],
                             capture_output=True, text=True).stdout
        flat = re.sub(r"\s+", " ", txt)
        check("render: only the chosen privacy option shown, ticked", flat.count("[X]") == 1 and "[X] Full Privacy" in flat and "Selected: [X] Full Privacy" in flat and "[  ] Standard" not in flat and "[  ] Limited" not in flat)
        check("render: deliverables written out", "Estimated deliverables: 99+ fully edited images · 1 roll of film" in flat and "edited images+ edited" not in flat)
        check("render: short-notice wording (4 days)", "valid from the date it is sent until the sign-by date" in flat and "seven (7) days from the date" not in flat)
        check("render: rep row signed + dated", "Rep Name" in flat and "Nov 23, 2026" in flat)
        check("render: 8 pages (DocuSeal field positions)", txt.split("\n", 1)[0].strip() == "8")
    finally:
        for ext in (".pdf", ".docx"):
            if os.path.exists(out + ext): os.remove(out + ext)
    bad = dict(terms, fields=dict(terms["fields"], privacy_option="Platinum Privacy"))
    try:
        server.render("contract", server.build_fill(bad), os.path.join(tempfile.mkdtemp(), "bad")); check("render: unknown privacy choice refused", False)
    except RuntimeError:
        check("render: unknown privacy choice refused", True)
else:
    print("SKIP render checks (no contract wording / renderer here)")

n = sum(ok for _, ok in results)
print(f"\n{n}/{len(results)} passed" + ("  ALL PASS" if n == len(results) else ""))
sys.exit(0 if n == len(results) else 1)
