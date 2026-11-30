"use server";
import { redirect } from "next/navigation";
import { revalidatePath } from "next/cache";
import { oldApi } from "@/lib/bridge";

export type Result = { ok: boolean; msg: string; id?: string };
const fail = (e: unknown): Result => ({ ok: false, msg: e instanceof Error ? e.message : "Not saved" });

// One field at a time, through the current dashboard's validation (same rules, same allowed values)
export async function updateField(id: string, field: string, value: string | number | null): Promise<Result> {
  try { await oldApi("/api/update", { id, field, value }); revalidatePath(`/leads/${id}`); return { ok: true, msg: "Saved" }; } catch (e) { return fail(e); }
}

export async function markReceived(id: string, index: number): Promise<Result> {
  try { await oldApi("/api/pay", { id, index }); revalidatePath(`/leads/${id}`); revalidatePath("/money"); return { ok: true, msg: "Marked received" }; } catch (e) { return fail(e); }
}

export type NewLeadState = { error?: string } | undefined;
export async function addLead(_: NewLeadState, form: FormData): Promise<NewLeadState> {
  const client = String(form.get("client") || "").trim();
  if (!client) return { error: "Enter the client's name" };
  const event = String(form.get("event") || "");
  let id = "";
  try {
    const r = await oldApi<{ lead: { id: string } }>("/api/add", {
      client, channel: String(form.get("channel") || ""), service: String(form.get("service") || "unknown"),
      src_email: String(form.get("email") || ""), notes: String(form.get("notes") || "").slice(0, 1000), ...(event ? { event } : {}),
    });
    id = r.lead.id;
  } catch (e) { return { error: e instanceof Error ? e.message : "Not added" }; }
  revalidatePath("/leads");
  redirect(`/leads/${id}`);
}

export type ContractBody = {
  id: string; fields: Record<string, string>; total: number; retainer: number;
  days: { event: string; date: string; start: string; end: string; hours: string }[];
  plan: { label: string; amount: number; due: string }[];
};
export async function createContract(body: ContractBody): Promise<Result> {
  try {
    const r = await oldApi<{ mailed: true | string }>("/api/contract/create", body);
    revalidatePath(`/leads/${body.id}`);
    return r.mailed === true ? { ok: true, msg: "Contract draft made · emailed to Eman to review (sent by the Mac)" } : { ok: true, msg: `Draft saved, but the email failed: ${r.mailed}` };
  } catch (e) { return fail(e); }
}

// "+ New contract" (11/30): a client who isn't in HQ yet. Adds them as a lead, then makes the contract the same way
// as on a client's page. If the contract step fails, the client is still saved and the message links to them.
export type NewClient = { client: string; channel: string; service: string; src_email: string; notes: string };
export async function createNewContract(who: NewClient, body: Omit<ContractBody, "id">): Promise<Result> {
  let id = "";
  try {
    const r = await oldApi<{ lead: { id: string } }>("/api/add", {
      client: who.client.trim(), channel: who.channel.trim(), service: who.service || "unknown", src_email: who.src_email.trim(),
      notes: who.notes.trim().slice(0, 1000), status: "open", ...(body.days[0]?.date ? { event: body.days.map((d) => d.date).filter(Boolean).sort()[0] } : {}),
    });
    id = r.lead.id;
  } catch (e) { return fail(e); }
  revalidatePath("/leads");
  const r = await createContract({ ...body, id });
  return r.ok ? { ...r, id } : { ok: false, id, msg: `Client saved, but the contract wasn't made: ${r.msg}. Open the client and try Create contract again.` };
}

export async function schedule(id: string, payload: { action: "add" | "update" | "delete"; index?: number; label?: string; amount?: number; due?: string; paid?: boolean }): Promise<Result> {
  try { await oldApi("/api/schedule", { id, ...payload }); revalidatePath(`/leads/${id}`); revalidatePath("/money"); return { ok: true, msg: payload.action === "delete" ? "Removed" : "Saved" }; } catch (e) { return fail(e); }
}

// Close a lead that is no longer going anywhere. Nothing is deleted: the lead moves to the Lost tab (status
// "ghosted" when the client stopped replying, else "lost"), keeps every detail, and its notes get a dated "Closed" line.
// Reason + side are saved before the status, so a lead never shows as lost without a reason.
export async function closeLead(id: string, reason: string, fault: string, note: string, notesBefore: string, stamp: string): Promise<Result> {
  try {
    await oldApi("/api/update", { id, field: "lost_reason", value: reason });
    await oldApi("/api/update", { id, field: "fault", value: fault });
    const line = `Closed ${stamp}${note.trim() ? `: ${note.trim().slice(0, 300)}` : ""}`;
    await oldApi("/api/update", { id, field: "notes", value: notesBefore ? `${notesBefore}\n${line}` : line });
    await oldApi("/api/update", { id, field: "status", value: reason === "client_ghosted" ? "ghosted" : "lost" });
    revalidatePath(`/leads/${id}`); revalidatePath("/leads"); revalidatePath("/");
    return { ok: true, msg: "Moved to Lost" };
  } catch (e) { return fail(e); }
}

export async function reopenLead(id: string, notesBefore: string, stamp: string): Promise<Result> {
  try {
    await oldApi("/api/update", { id, field: "status", value: "open" });
    await oldApi("/api/update", { id, field: "notes", value: `${notesBefore ? notesBefore + "\n" : ""}Reopened ${stamp}` });
    revalidatePath(`/leads/${id}`); revalidatePath("/leads"); revalidatePath("/");
    return { ok: true, msg: "Reopened · now Waiting on client" };
  } catch (e) { return fail(e); }
}
