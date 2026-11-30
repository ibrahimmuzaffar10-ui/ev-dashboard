"use client";
import { useRouter } from "next/navigation";

// Client already in HQ (came in by email or the website, or a re-issue)? Their own contract form keeps their details and history.
export function PickClient({ leads }: { leads: { id: string; client: string }[] }) {
  const router = useRouter();
  if (!leads.length) return null;
  return (
    <div className="card mt-4 p-4">
      <label className="block text-sm text-[var(--muted)]">Client already in HQ? Pick them instead
        <select defaultValue="" onChange={(e) => e.target.value && router.push(`/leads/${e.target.value}/contract`)}
          className="mt-1 w-full rounded-xl border border-[var(--line)] bg-[var(--bg)] px-3 py-2.5 text-[15px] text-[var(--ink)]">
          <option value="">New client (fill in below)</option>
          {leads.map((l) => <option key={l.id} value={l.id}>{l.client}</option>)}
        </select>
      </label>
    </div>
  );
}
