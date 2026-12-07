"use client";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { addAsLead, markManyDone, notALead, reopenMany, type Result } from "../../actions";
import { Compose } from "../../compose";

type P = { to: string; subject: string; first: string; ids: string[]; leadId: string | null; who: string; pamphlets: string[];
  canReply: boolean; isPerson: boolean; leadNote: string; leadEvent: string; firstId: string };

export function ConvActions(p: P) {
  const router = useRouter();
  const [mode, setMode] = useState<"" | "reply" | "lead">("");
  const [name, setName] = useState(p.who);
  const [msg, setMsg] = useState<Result | null>(null);
  const [handled, setHandled] = useState(false);
  const [pending, start] = useTransition();

  if (handled) return (
    <div className="card mt-4 flex items-center justify-between gap-3 p-4 text-[14px]">
      <span>Moved to Done. <span className="block text-[12px] text-[var(--muted)]">No email was sent.</span></span>
      <span className="flex gap-2">
        <button className="btn" disabled={pending} onClick={() => start(async () => { const r = await reopenMany(p.ids); if (r.ok) setHandled(false); else setMsg(r); })}>Undo</button>
        <button className="btn btn-primary" onClick={() => router.push("/inbox")}>Inbox</button>
      </span>
    </div>
  );
  return (
    <div className="mt-4 pb-6">
      {mode === "reply" && <Compose to={p.to} subject={p.subject} first={p.first} ids={p.ids} leadId={p.leadId} pamphlets={p.pamphlets} onClose={() => { setMode(""); router.refresh(); }} />}
      {mode === "lead" && (
        <div className="card mt-3 space-y-2 p-4">
          <label className="block text-sm text-[var(--muted)]">Client name
            <input value={name} onChange={(e) => setName(e.target.value)} className="mt-1 w-full rounded-xl border border-[var(--line)] bg-[var(--bg)] px-3 py-2.5 text-[15px] text-[var(--ink)]" />
          </label>
          <button disabled={pending || !name.trim()} className="btn btn-primary w-full"
                  onClick={() => start(async () => { const r = await addAsLead(p.firstId, name.trim(), p.leadNote, p.leadEvent, p.to || null); setMsg(r); if (r.ok) setMode(""); })}>
            {pending ? "Adding…" : "Add lead"}
          </button>
        </div>
      )}
      {mode !== "reply" && (
        <div className="mt-3 grid grid-cols-2 gap-2">
          {p.canReply && <button className="btn btn-primary col-span-2" onClick={() => setMode("reply")}>↩︎ Reply</button>}
          {p.ids.length > 0 && <button className="btn" disabled={pending} onClick={() => start(async () => { const r = await markManyDone(p.ids); if (r.ok) setHandled(true); else setMsg(r); })}>✓ Mark handled</button>}
          {p.isPerson && !p.leadId && p.firstId && <button className="btn" onClick={() => setMode(mode === "lead" ? "" : "lead")}>＋ Add as lead</button>}
          {p.isPerson && !p.leadId && p.firstId && <button className="btn text-[var(--muted)]" disabled={pending} onClick={() => start(async () => { const r = await notALead(p.firstId); setMsg(r); if (r.ok) router.push("/inbox"); })}>Not a lead</button>}
        </div>
      )}
      {msg && <p role="status" className="mt-2 text-[13px]" style={{ color: msg.ok ? "var(--green)" : "var(--red)" }}>{msg.ok ? "✓ " : ""}{msg.msg}</p>}
    </div>
  );
}
