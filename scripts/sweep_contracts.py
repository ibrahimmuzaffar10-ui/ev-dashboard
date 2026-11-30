"""Read-only sweep of Eman's whole mailbox for contract files (11/29: "no gaps"). Opens every email in every folder
(Inbox, Sent, Deleted, Archive, Junk) that carries a PDF / image / Word file, INCLUDING inline parts, reads PDF text,
and lists per booked/completed client what was found (name or client address + contract-ish words: contract,
agreement, sign, photo, session, shoot, package, booking, invoice). Prints; changes nothing.

    EV_BACKEND=supabase .venv/bin/python scripts/sweep_contracts.py [--since 2026-06-01]
"""
import argparse, email, imaplib, io, os, re, sys
from email import policy

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import evenv, db, mailer  # noqa: E402,F401

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
KEY = re.compile(r"contract|agreement|sign|photo|session|shoot|package|booking|invoice", re.I)
STOP = {"and", "the", "via", "planner", "studios", "eman", "associate", "photographer", "wedding", "photography"}  # leak-check: allow: generic words skipped in name matching, not a person


def pdf_text(b):
    try:
        import pypdf
        return " ".join((p.extract_text() or "") for p in pypdf.PdfReader(io.BytesIO(b)).pages[:10])
    except Exception:
        return ""


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--since", default="2026-06-01"); a = ap.parse_args()
    since = a.since
    leads = [l for l in db.load()["leads"] if l.get("status") in ("booked", "completed") and str(l.get("event") or "") >= since]
    who = {}
    for l in leads:
        ems = {(x or "").strip().lower() for x in (l.get("src_email"), l.get("alt_email"), ((l.get("contract_terms") or {}).get("fields") or {}).get("client_email"))} - {""}
        who[l["id"]] = (l["client"][:28], [t for t in re.findall(r"[a-z]{3,}", l["client"].lower()) if t not in STOP], ems)
    im = imaplib.IMAP4_SSL("imap.mail.me.com", timeout=60); im.login(evenv.need("EV_ICLOUD_LOGIN"), mailer.icloud_pw())
    y, mo = int(since[:4]), int(since[5:7])
    hits, opened = {}, 0
    for folder in ["INBOX", "Sent Messages", "Deleted Messages", "Archive", "Junk"]:
        if im.select(f'"{folder}"', readonly=True)[0] != "OK": continue
        uids = (im.uid("search", None, "ALL")[1][0] or b"").split(); want = []
        for i in range(0, len(uids), 300):
            for row in im.uid("fetch", b",".join(uids[i:i + 300]), "(INTERNALDATE BODYSTRUCTURE)")[1]:
                s = row.decode(errors="ignore") if isinstance(row, bytes) else (row[0].decode(errors="ignore") if isinstance(row, tuple) else "")
                dm = re.search(r'INTERNALDATE "\d+-(\w+)-(\d{4})', s)
                if dm and (int(dm.group(2)), MON.index(dm.group(1)) + 1) < (y, mo): continue
                if re.search(r'"(APPLICATION" "(PDF|MSWORD|VND\.OPENXML)|IMAGE" "(JPEG|PNG|HEIC))', s, re.I):
                    u = re.search(r"UID (\d+)", s); want.append(u.group(1)) if u else None
        print(f"[{folder}] {len(uids)} emails, {len(want)} with files since {since}", flush=True)
        for uid in want:
            body = next((x[1] for x in im.uid("fetch", uid, "(RFC822)")[1] if isinstance(x, tuple)), None)
            if not body: continue
            m = email.message_from_bytes(body, policy=policy.default); opened += 1
            addrs = " ".join(str(m.get(h, "")) for h in ("From", "To", "Cc")).lower(); subj = str(m.get("Subject", ""))
            frm_client = lambda ems: any(e in str(m.get("From", "")).lower() for e in ems)
            for p in m.walk():
                fn = p.get_filename() or ""; ct = p.get_content_type()
                if not (re.search(r"pdf|word|officedocument", ct) or (ct.startswith("image/") and fn)): continue
                txt = pdf_text(p.get_payload(decode=True) or b"") if "pdf" in ct else ""
                hay = (fn + " " + subj + " " + txt[:30000]).lower()
                for lid, (cl, toks, ems) in who.items():
                    by_name = bool(toks) and sum(t in hay for t in toks) >= min(2, len(toks))
                    if (by_name or any(e in addrs for e in ems)) and (KEY.search(hay) or "pdf" in ct):
                        signed = bool(re.search(r"signature|signed", txt, re.I)) and frm_client(ems)
                        hits.setdefault(lid, set()).add(f"[{folder}] {str(m.get('Date', ''))[5:16]} '{subj[:40]}' -> {fn[:50]}"
                                                        f"{'  ⬅ FROM CLIENT, looks signed' if signed else ''}")
    im.logout()
    print(f"\nopened {opened} emails with files\n")
    for lid, (cl, _, _) in who.items():
        h = sorted(hits.get(lid, []))
        print(f"== {lid} {cl}: {len(h)}")
        for x in h[:12]: print("   ", x)


if __name__ == "__main__":
    main()
