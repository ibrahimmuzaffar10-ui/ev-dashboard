"use client";
import { useRef, useState } from "react";
import { useRouter } from "next/navigation";

// Photos are shrunk on the phone first (a signed page stays readable at 1800 px) so uploads stay under the limit.
async function shrinkImage(f: File): Promise<Blob> {
  const url = URL.createObjectURL(f);
  try {
    const img = await new Promise<HTMLImageElement>((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = bad; i.src = url; });
    const k = Math.min(1, 1800 / Math.max(img.width, img.height));
    const c = document.createElement("canvas"); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
    c.getContext("2d")!.drawImage(img, 0, 0, c.width, c.height);
    return await new Promise<Blob>((ok, bad) => c.toBlob((b) => (b ? ok(b) : bad(new Error("could not read the photo"))), "image/jpeg", 0.85));
  } finally { URL.revokeObjectURL(url); }
}
const b64 = (b: Blob) => new Promise<string>((ok, bad) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] || ""); r.onerror = bad; r.readAsDataURL(b); });

export function UploadSigned({ id, hasSigned }: { id: string; hasSigned: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [pending, setPending] = useState<File | null>(null);
  const [label, setLabel] = useState("");
  const router = useRouter();

  async function send(f: File, mode: "" | "add" | "replace" = "") {
    setBusy(true); setMsg(null); setPending(null);
    try {
      const isPdf = f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf");
      const blob = isPdf ? f : await shrinkImage(f);
      const name = isPdf ? f.name : f.name.replace(/\.[^.]+$/, "") + ".jpg";
      const r = await fetch("/upload-signed", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, filename: name, data: await b64(blob), mode, label: label.trim() }) });
      const j = (await r.json()) as { ok: boolean; msg: string; exists?: boolean };
      if (j.exists) { setPending(f); setMsg({ ok: false, text: "This client already has a signed contract. Is this one for another event/day of the booking, or a newer version of the same contract?" }); }
      else { setMsg({ ok: j.ok, text: j.msg }); if (j.ok) { setLabel(""); router.refresh(); } }
    } catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : "Upload failed" }); }
    finally { setBusy(false); if (input.current) input.current.value = ""; }
  }

  return (
    <div className="card mt-3 p-4">
      <div className="text-[15px] font-semibold">⬆️ Upload signed contract</div>
      <p className="mt-1 text-[13px] leading-snug text-[var(--muted)]">
        For contracts signed outside DocuSeal (iMessage, paper). From iMessage: press and hold the file or photo → <b>Save</b> (to Files or Photos), then tap below and pick it from <b>Photo Library</b> or <b>Choose File</b>. On the Mac: any PDF or image.
        {hasSigned ? " Multi-day booking? Upload each event's contract and choose “Another event”: they all stay current, each labelled with its date." : ""}
      </p>
      <label className="mt-3 block text-[13px] font-medium">What is it for? <span className="font-normal text-[var(--muted)]">(optional: event or date, e.g. “Jan 2 · Walima”; left blank, the date is read from the PDF)</span>
        <input className="mt-1 w-full rounded-lg border border-[var(--line)] bg-transparent px-3 py-2 text-[15px]" value={label} maxLength={60} onChange={(e) => setLabel(e.target.value)} placeholder="Jan 2 · Walima" />
      </label>
      <input ref={input} type="file" accept="application/pdf,image/*" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) send(f); }} />
      <button className="btn mt-3 w-full" disabled={busy} onClick={() => input.current?.click()}>{busy ? "Uploading…" : "Choose PDF or photo"}</button>
      {pending && (
        <div className="mt-2 grid gap-2">
          <button className="btn btn-primary" disabled={busy} onClick={() => send(pending, "add")}>➕ Another event / day (keep both current)</button>
          <button className="btn" disabled={busy} onClick={() => send(pending, "replace")}>🔁 Newer version (replace; old one kept as an older copy)</button>
          <button className="btn" onClick={() => { setPending(null); setMsg(null); }}>Cancel</button>
        </div>
      )}
      {msg && <p className="mt-2 text-[13px]" style={{ color: msg.ok ? "var(--green)" : "var(--red)" }}>{msg.text}</p>}
    </div>
  );
}
