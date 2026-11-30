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
  const [replace, setReplace] = useState<File | null>(null);
  const router = useRouter();

  async function send(f: File, rep = false) {
    setBusy(true); setMsg(null); setReplace(null);
    try {
      const isPdf = f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf");
      const blob = isPdf ? f : await shrinkImage(f);
      const name = isPdf ? f.name : f.name.replace(/\.[^.]+$/, "") + ".jpg";
      const r = await fetch("/upload-signed", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, filename: name, data: await b64(blob), replace: rep }) });
      const j = (await r.json()) as { ok: boolean; msg: string; exists?: boolean };
      if (j.exists) { setReplace(f); setMsg({ ok: false, text: "This client already has a signed contract. Upload this one as the new CURRENT copy?" }); }
      else { setMsg({ ok: j.ok, text: j.msg }); if (j.ok) router.refresh(); }
    } catch (e) { setMsg({ ok: false, text: e instanceof Error ? e.message : "Upload failed" }); }
    finally { setBusy(false); if (input.current) input.current.value = ""; }
  }

  return (
    <div className="card mt-3 p-4">
      <div className="text-[15px] font-semibold">⬆️ Upload signed contract</div>
      <p className="mt-1 text-[13px] leading-snug text-[var(--muted)]">
        For contracts signed outside DocuSeal (iMessage, paper). From iMessage: press and hold the file or photo → <b>Save</b> (to Files or Photos), then tap below and pick it from <b>Photo Library</b> or <b>Choose File</b>. On the Mac: any PDF or image.
        {hasSigned ? " This client already has a signed copy; a new upload becomes the CURRENT one." : ""}
      </p>
      <input ref={input} type="file" accept="application/pdf,image/*" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; if (f) send(f); }} />
      <button className="btn mt-3 w-full" disabled={busy} onClick={() => input.current?.click()}>{busy ? "Uploading…" : "Choose PDF or photo"}</button>
      {replace && (
        <div className="mt-2 flex gap-2">
          <button className="btn btn-primary flex-1" disabled={busy} onClick={() => send(replace, true)}>Yes, make it CURRENT</button>
          <button className="btn flex-1" onClick={() => { setReplace(null); setMsg(null); }}>Cancel</button>
        </div>
      )}
      {msg && <p className="mt-2 text-[13px]" style={{ color: msg.ok ? "var(--green)" : "var(--red)" }}>{msg.text}</p>}
    </div>
  );
}
