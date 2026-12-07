"use client";
import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { uploadPamphlet, type Result } from "../actions";

// Add a new pamphlet, or replace one by giving it the same name (e.g. when Eman redoes the 2027 guide)
export function AddPamphlet({ names }: { names: string[] }) {
  const router = useRouter();
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [msg, setMsg] = useState<Result | null>(null);
  const [pending, start] = useTransition();
  const ext = file ? (file.name.match(/\.(pdf|jpe?g|png)$/i)?.[0] || "").toLowerCase() : "";
  const full = name.trim() + ext;
  const replacing = names.includes(full);
  const save = () => start(async () => {
    if (!file) return;
    if (file.size > 3_200_000) { setMsg({ ok: false, msg: "File must be under 3 MB. Export a smaller PDF and try again." }); return; }
    const buf = new Uint8Array(await file.arrayBuffer());
    let bin = ""; for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode(...buf.subarray(i, i + 0x8000));
    const r = await uploadPamphlet(full, btoa(bin));
    setMsg(r.ok ? { ok: true, msg: replacing ? `Replaced ${name.trim()}` : `Added ${name.trim()}` } : r);
    if (r.ok) { setFile(null); setName(""); router.refresh(); }
  });
  return (
    <section className="card mt-5 space-y-2 p-4">
      <h2 className="text-[13px] font-semibold uppercase tracking-wide text-[var(--muted)]">Add or replace a pamphlet</h2>
      <input type="file" accept="application/pdf,image/jpeg,image/png" onChange={(e) => { const f = e.target.files?.[0] || null; setFile(f); setMsg(null); if (f && !name) setName(f.name.replace(/\.(pdf|jpe?g|png)$/i, "")); }} className="block w-full text-[14px]" />
      {file && (
        <>
          <label className="block text-sm text-[var(--muted)]">Name (what clients see as the file name)
            <input value={name} onChange={(e) => setName(e.target.value)} list="pamphlet-names" className="mt-1 w-full rounded-xl border border-[var(--line)] bg-[var(--bg)] px-3 py-2.5 text-[15px] text-[var(--ink)]" />
          </label>
          <datalist id="pamphlet-names">{names.map((n) => <option key={n} value={n.replace(/\.(pdf|jpe?g|png)$/i, "")} />)}</datalist>
          {replacing && <p className="text-[13px] text-[var(--amber)]">Same name as an existing pamphlet: saving replaces it.</p>}
          <button className="btn btn-primary w-full" disabled={pending || !ext || !name.trim()} onClick={save}>{pending ? "Saving…" : replacing ? "Replace" : "Add"}</button>
        </>
      )}
      <p className="text-[12px] text-[var(--muted)]">PDF, JPG or PNG, up to 3 MB. Kept private in the database.</p>
      {msg && <p role="status" className="text-[13px]" style={{ color: msg.ok ? "var(--green)" : "var(--red)" }}>{msg.ok ? "✓ " : ""}{msg.msg}</p>}
    </section>
  );
}
