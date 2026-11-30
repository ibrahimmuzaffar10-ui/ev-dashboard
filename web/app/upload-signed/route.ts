// Upload a contract that was signed outside DocuSeal (iMessage, paper) to a client's page (Ibrahim 11/29).
// A route, not a server action: actions accept ~1 MB and contracts can be larger. Signed-in users only (proxy.ts
// redirects everyone else); the save goes through the Python API with the user's own token (bridge), which checks
// the file type, size and the client again and files it as the client's signed contract.
import { revalidatePath } from "next/cache";
import { oldApi } from "@/lib/bridge";

export async function POST(req: Request) {
  try {
    const b = (await req.json()) as { id?: string; filename?: string; data?: string; mode?: "add" | "replace" | ""; label?: string };
    if (!b.id || !b.filename || !b.data) return Response.json({ ok: false, msg: "Missing file" }, { status: 400 });
    if (b.data.length > 4_400_000) return Response.json({ ok: false, msg: "File too big (max about 3 MB): email it to Eman instead" }, { status: 413 });
    const r = await oldApi<{ file: string; label: string }>("/api/contract/upload-signed", { id: b.id, filename: b.filename, data: b.data, mode: b.mode || "", label: b.label || "" });
    revalidatePath(`/leads/${b.id}`);
    return Response.json({ ok: true, msg: `Saved ✓ ${r.label ? "· " + r.label : "· no date found in it: add one in the box next time"}` });
  } catch (e) {
    const msg = e instanceof Error ? e.message : "Not saved";
    return Response.json({ ok: false, msg, exists: msg.includes("already has a signed contract") }, { status: 400 });
  }
}
