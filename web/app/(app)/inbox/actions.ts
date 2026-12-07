"use server";
import { revalidatePath } from "next/cache";
import { oldApi, oldGet } from "@/lib/bridge";

export type Result = { ok: boolean; msg: string };
const fail = (e: unknown): Result => ({ ok: false, msg: e instanceof Error ? e.message : "Something went wrong" });

// refresh=false keeps the card on screen showing "Moved to Handled · Undo" (the Inbox refreshes on its own later)
export async function markDone(id: string, refresh = true): Promise<Result> {
  try { await oldApi("/api/alert", { id, action: "done" }); if (refresh) revalidatePath("/inbox"); return { ok: true, msg: "Marked handled" }; } catch (e) { return fail(e); }
}

export async function notALead(id: string): Promise<Result> {
  try { await oldApi("/api/alert", { id, action: "ignore" }); revalidatePath("/inbox"); return { ok: true, msg: "Hidden · future emails from this sender won't alert" }; } catch (e) { return fail(e); }
}

export async function addAsLead(id: string, client: string, notes: string, event: string, email: string | null): Promise<Result> {
  try {
    const today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago" }).format(new Date());
    const r = await oldApi<{ lead: { id: string } }>("/api/add", { client, channel: "Email", inquiry: today, notes: notes.slice(0, 1000), src_email: email || "", ...(event ? { event } : {}) });  // leak-check: allow: the app word "inquiry", not client data
    await oldApi("/api/alert", { id, action: "done", lead_id: r.lead.id });
    revalidatePath("/inbox"); revalidatePath("/leads");
    return { ok: true, msg: `Added ${client} as a lead` };
  } catch (e) { return fail(e); }
}

export async function sendReply(id: string, subject: string, body: string, callOffer: boolean): Promise<Result> {
  try {
    if (body.includes("[Pick one")) return { ok: false, msg: "Pick one of the [ ] options first" };
    await oldApi("/api/send-reply", { id, subject, body, call_offer: callOffer });
    revalidatePath("/inbox");
    return { ok: true, msg: "Sent · it goes out from Eman's email within a minute (when the Mac is on)" };
  } catch (e) { return fail(e); }
}

export async function checkNow(): Promise<{ ok: boolean; requested?: string; msg?: string }> {
  try { const r = await oldApi<{ requested: string }>("/api/check-now", {}); return { ok: true, requested: r.requested }; } catch (e) { return { ok: false, msg: fail(e).msg }; }
}

export async function lastCheck(): Promise<string | null> {
  const d = await oldGet<{ watcher_at?: string }>("/api/outbox");
  return d?.watcher_at || null;
}

export async function outboxAction(id: number, action: "cancel" | "retry"): Promise<Result> {
  try { await oldApi("/api/outbox-action", { id, action }); revalidatePath("/inbox"); return { ok: true, msg: action === "retry" ? "Queued to send" : "Cancelled" }; } catch (e) { return fail(e); }
}

export async function reopen(id: string, refresh = true): Promise<Result> {
  try { await oldApi("/api/alert", { id, action: "undo" }); if (refresh) revalidatePath("/inbox"); return { ok: true, msg: "Reopened" }; } catch (e) { return fail(e); }
}

// For now (Ibrahim 11/18) replies go to the reviewer's inbox (Ibrahim; set on the Mac) as a draft; he sends it to the client himself.
export async function draftToEman(id: string, subject: string, body: string): Promise<Result> {
  try { await oldApi("/api/draft-to-eman", { id, subject, body }); return { ok: true, msg: "Draft emailed to Ibrahim. Nothing was sent to the client" }; } catch (e) { return fail(e); }
}

// One card per client (12/4): "Mark handled" / "Undo" act on every open message on the card
export async function markManyDone(ids: string[]): Promise<Result> {
  try { for (const id of ids) await oldApi("/api/alert", { id, action: "done" }); return { ok: true, msg: "Marked handled" }; } catch (e) { return fail(e); }
}
export async function reopenMany(ids: string[]): Promise<Result> {
  try { for (const id of ids) await oldApi("/api/alert", { id, action: "undo" }); revalidatePath("/inbox"); return { ok: true, msg: "Reopened" }; } catch (e) { return fail(e); }
}

// 12/6 mail-style Inbox: "send" = to the client now from Eman's email (copy in her Sent); "draft" = into Eman's Mail Drafts
export async function sendMail(m: { mode: "send" | "draft"; to: string; subject: string; body: string; ids: string[]; leadId: string | null; pamphlets: string[] }): Promise<Result> {
  try {
    if (m.body.includes("[Pick one")) return { ok: false, msg: "Pick one of the [ ] options first" };
    await oldApi("/api/mail", { mode: m.mode, to: m.to, subject: m.subject, body: m.body, ids: m.ids, lead_id: m.leadId, pamphlets: m.pamphlets });
    revalidatePath("/inbox");
    return { ok: true, msg: m.mode === "send" ? "Sent · goes out from Eman's email within a minute (when the Mac is on)" : "Saved to Eman's Drafts · she checks it and taps Send (within a minute, when the Mac is on)" };
  } catch (e) { return fail(e); }
}

export async function uploadPamphlet(name: string, b64: string): Promise<Result> {
  try { await oldApi("/api/pamphlet", { name, b64 }); revalidatePath("/inbox/pamphlets"); return { ok: true, msg: "Saved" }; } catch (e) { return fail(e); }
}
