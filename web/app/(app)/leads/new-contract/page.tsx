import Link from "next/link";
import { Suspense } from "react";
import { loadLeads } from "@/lib/data";
import { oldGet } from "@/lib/bridge";
import { SERVICE } from "@/components/ui";
import { PageTitle, Skeleton } from "@/components/page-title";
import { ContractForm } from "../[id]/contract/form";
import { PickClient } from "./pick";

// "+ New contract" (11/30, replaces the Google Form): Ibrahim types what Eman gathered; the client is added and the
// contract PDF made in one step. Rendering runs through the renderer service: allow up to 60 s (normally 2-5 s).
export const maxDuration = 60;

async function Load() {
  const [{ leads }, opts] = await Promise.all([loadLeads(), oldGet<{ privacy: string[] }>("/api/contract-options")]);
  const active = leads.filter((l) => ["unanswered", "open", "booked"].includes(l.status)).map((l) => ({ id: l.id, client: l.client }))
    .sort((a, b) => a.client.localeCompare(b.client));
  const init = { photographers: "1", addons: "None", travel_fee: "Included (Greater Houston)", retainer: "500" };
  return (
    <>
      <PickClient leads={active} />
      <ContractForm id="" client="" init={init} days0={[]} privacy={opts?.privacy?.length ? opts.privacy : ["Standard usage"]} services={SERVICE} />
    </>
  );
}

export default function NewContract() {
  return (
    <>
      <div className="pt-3"><Link href="/leads" className="text-sm font-medium text-[var(--accent)]">‹ Leads</Link></div>
      <PageTitle title="New contract" sub="Type what Eman gathered. Makes the client + the contract PDF." />
      <Suspense fallback={<Skeleton />}><Load /></Suspense>
    </>
  );
}
