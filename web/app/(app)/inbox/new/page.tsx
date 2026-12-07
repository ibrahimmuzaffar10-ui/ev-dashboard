// ✏️ New email (12/6): write to anyone from Eman's address, or put it in her Drafts.
import { Suspense } from "react";
import Link from "next/link";
import { loadPamphlets } from "@/lib/data";
import { PageTitle, Skeleton } from "@/components/page-title";
import { Compose } from "../compose";

async function Form() {
  const pamphlets = await loadPamphlets();
  return <Compose to="" subject="" first="there" ids={[]} leadId={null} pamphlets={pamphlets.map((p) => p.name)} />;
}

export default function NewMail() {
  return (
    <>
      <div className="pt-3"><Link href="/inbox" className="text-sm font-medium text-[var(--accent)]">‹ Inbox</Link></div>
      <PageTitle title="New email" sub="From Eman's email · send now or save to her Drafts" />
      <Suspense fallback={<Skeleton rows={2} />}><Form /></Suspense>
    </>
  );
}
