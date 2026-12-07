"use client";
import { useState, useTransition } from "react";
import { sendMail, type Result } from "./actions";

const offerCall = (first: string) => `Hi ${first},\n\nThank you so much for reaching out, and congratulations! [Pick one: Great news, that date works for us! / Unfortunately that date doesn't work for us, but I'd still love to help.]\n\nI'd be more than happy to hop on a quick 15-minute call to hear more about what you have in mind and make sure we can cover everything you need. Just let me know a day and time that works best for you.\n\nLooking forward to chatting!\nEman`;
const askDetails = (first: string) => `Hi ${first},\n\nThank you so much for reaching out! I'd love to help. Could you share a little more about what you're looking for: the type of event or session, the date and location, and roughly how many hours of coverage you have in mind?\n\nOnce I know a bit more, I'll send over the details. I'm also happy to hop on a quick 15-minute call if that's easier.\n\nLooking forward to hearing from you!\nEman`;
const packages = (first: string) => `Hi ${first},\n\nThank you so much for reaching out! I've attached my pricing guide so you can see my packages.\n\nLet me know which one catches your eye, along with your date, location and how many hours you have in mind, and I'll put everything together for you. I'm also happy to hop on a quick 15-minute call if that's easier.\n\nLooking forward to hearing from you!\nEman`;

export type ComposeProps = { to: string; subject: string; first: string; ids: string[]; leadId: string | null; pamphlets: string[]; onClose?: () => void };

export function Compose({ to: to0, subject: subject0, first, ids, leadId, pamphlets, onClose }: ComposeProps) {
  const blank = `Hi ${first},\n\n\n\nEman`;
  const [to, setTo] = useState(to0);
  const [subject, setSubject] = useState(subject0);
  const [body, setBody] = useState(blank);
  const [files, setFiles] = useState<string[]>([]);
  const [confirm, setConfirm] = useState(false);
  const [msg, setMsg] = useState<Result | null>(null);
  const [done, setDone] = useState<"" | "send" | "draft">("");
  const [pending, start] = useTransition();
  const squash = (t: string) => t.replace(/\s+/g, " ").trim();
  const empty = body.trim().length < 20 || squash(body) === squash(blank);
  const go = (mode: "send" | "draft") => start(async () => {
    const r = await sendMail({ mode, to: to.trim(), subject: subject.trim(), body, ids, leadId, pamphlets: files });
    setMsg(r); setConfirm(false); if (r.ok) setDone(mode);
  });
  const toggle = (n: string) => setFiles((f) => (f.includes(n) ? f.filter((x) => x !== n) : [...f, n]));

  if (done) return (
    <div className="card mt-3 p-4 text-[14.5px]">
      <p style={{ color: "var(--green)" }}>✓ {msg?.msg}</p>
      {onClose && <button className="btn mt-3 w-full" onClick={onClose}>Close</button>}
    </div>
  );
  return (
    <div className="card mt-3 overflow-hidden">
      <label className="flex items-center gap-2 border-b border-[var(--line)] px-4 py-2 text-[14px]"><span className="w-14 text-[var(--muted)]">To</span>
        <input value={to} onChange={(e) => setTo(e.target.value)} inputMode="email" autoCapitalize="none" className="min-w-0 flex-1 bg-transparent py-1 outline-none" /></label>
      <label className="flex items-center gap-2 border-b border-[var(--line)] px-4 py-2 text-[14px]"><span className="w-14 text-[var(--muted)]">Subject</span>
        <input value={subject} onChange={(e) => setSubject(e.target.value)} className="min-w-0 flex-1 bg-transparent py-1 outline-none" /></label>
      <div className="flex gap-2 overflow-x-auto border-b border-[var(--line)] px-4 py-2 text-[13px]">
        <span className="shrink-0 self-center text-[var(--muted)]">Start from:</span>
        <button className="chip shrink-0" onClick={() => setBody(offerCall(first))}>📞 Offer a call</button>
        <button className="chip shrink-0" onClick={() => setBody(askDetails(first))}>✉️ Ask details</button>
        <button className="chip shrink-0" onClick={() => { setBody(packages(first)); if (pamphlets[0] && !files.length) setFiles([pamphlets[0]]); }}>💰 Send packages</button>
        <button className="chip shrink-0" onClick={() => setBody(blank)}>✍️ Blank</button>
      </div>
      <textarea value={body} onChange={(e) => { setBody(e.target.value); setConfirm(false); }} rows={11} className="block w-full resize-y bg-[var(--bg)] p-4 text-[15px] leading-snug outline-none" />
      <div className="border-t border-[var(--line)] px-4 py-2">
        <div className="text-[12px] font-semibold uppercase tracking-wide text-[var(--muted)]">📎 Attach a pamphlet</div>
        {pamphlets.length ? (
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {pamphlets.map((n) => (
              <button key={n} onClick={() => toggle(n)} className="chip" style={files.includes(n) ? { background: "var(--accent)", color: "white", borderColor: "var(--accent)" } : undefined}>
                {files.includes(n) ? "✓ " : ""}{n.replace(/\.(pdf|jpe?g|png)$/i, "")}
              </button>
            ))}
          </div>
        ) : <p className="mt-1 text-[13px] text-[var(--muted)]">None yet. Add them in Inbox → Pamphlets.</p>}
      </div>
      <div className="flex gap-2 border-t border-[var(--line)] p-3">
        <button className="btn flex-1" disabled={pending || empty} onClick={() => go("draft")}>{pending ? "Saving…" : "📝 Eman's Drafts"}</button>
        {confirm
          ? <button className="btn btn-primary flex-1" disabled={pending} onClick={() => go("send")}>{pending ? "Sending…" : "Tap again to send ➤"}</button>
          : <button className="btn btn-primary flex-1" disabled={pending || empty} onClick={() => setConfirm(true)}>Send ➤</button>}
      </div>
      {confirm && !pending && <p className="px-4 pb-3 text-[12.5px] text-[var(--muted)]">This emails <b>{to}</b> right away from Eman&apos;s address{files.length ? ` with ${files.length} attachment${files.length > 1 ? "s" : ""}` : ""}.</p>}
      {onClose && <button className="w-full border-t border-[var(--line)] py-2.5 text-[14px] text-[var(--muted)]" disabled={pending} onClick={onClose}>Discard</button>}
      {msg && !msg.ok && <p role="status" className="px-4 pb-3 text-[13px]" style={{ color: "var(--red)" }}>{msg.msg}</p>}
    </div>
  );
}
