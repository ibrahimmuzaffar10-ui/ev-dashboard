// Pricing pamphlets (12/6, Ibrahim): open any guide at will, add or replace one; attach them from any reply.
import { Suspense } from "react";
import Link from "next/link";
import { loadPamphlets } from "@/lib/data";
import { Empty } from "@/components/ui";
import { PageTitle, Skeleton } from "@/components/page-title";
import { AddPamphlet } from "./add";

async function List() {
  const list = await loadPamphlets();
  return (
    <>
      {list.length ? (
        <ul className="card mt-4 divide-y divide-[var(--line)]">
          {list.map((p) => (
            <li key={p.name}>
              <a href={`/pamphlets/${encodeURIComponent(p.name)}`} target="_blank" rel="noopener" className="flex items-center gap-3 px-4 py-3 active:bg-[var(--line)]">
                <span className="text-lg" aria-hidden>{/\.pdf$/i.test(p.name) ? "📄" : "🖼️"}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[15px] font-medium">{p.name.replace(/\.(pdf|jpe?g|png)$/i, "")}</span>
                  <span className="block text-[12px] text-[var(--muted)]">{(p.bytes / 1e6).toFixed(1)} MB{p.updated ? " · updated " + new Date(p.updated).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "America/Chicago" }) : ""}</span>
                </span>
                <span className="text-[var(--muted)]">›</span>
              </a>
            </li>
          ))}
        </ul>
      ) : <Empty>No pamphlets yet.</Empty>}
      <AddPamphlet names={list.map((p) => p.name)} />
    </>
  );
}

export default function Pamphlets() {
  return (
    <>
      <div className="pt-3"><Link href="/inbox" className="text-sm font-medium text-[var(--accent)]">‹ Inbox</Link></div>
      <PageTitle title="Pamphlets" sub="Pricing guides · tap to open · attach from any reply" />
      <Suspense fallback={<Skeleton rows={2} />}><List /></Suspense>
    </>
  );
}
