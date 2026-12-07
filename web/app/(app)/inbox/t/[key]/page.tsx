// One conversation, read like an email thread (oldest first), with Reply / Eman's Drafts / Mark handled at the bottom.
import { Suspense } from "react";
import Link from "next/link";
import { notFound } from "next/navigation";
import { loadPamphlets } from "@/lib/data";
import { firstName, loadConvs } from "@/lib/inbox";
import { Skeleton } from "@/components/page-title";
import { ConvActions } from "./actions-bar";

async function Thread({ params }: { params: Promise<{ key: string }> }) {
  const { key } = await params;
  const [{ convs }, pamphlets] = await Promise.all([loadConvs(), loadPamphlets()]);
  const c = convs.find((x) => x.key === key);
  if (!c) notFound();
  const chips = [c.facts.service, ...c.facts.dates.map((d) => "📅 " + d), c.facts.time && "🕓 " + c.facts.time, c.facts.place && "📍 " + c.facts.place,
    c.facts.hours && "⏱ " + c.facts.hours, c.facts.guests && "👥 " + c.facts.guests, c.facts.video && "🎥 Photo + video"].filter(Boolean) as string[];
  return (
    <>
      <div className="flex items-center justify-between pt-3">
        <Link href={c.section === "needs" ? "/inbox" : `/inbox?tab=${c.section}`} className="text-sm font-medium text-[var(--accent)]">‹ Inbox</Link>
        {c.leadId && <Link href={`/leads/${c.leadId}?from=inbox`} className="text-sm font-medium text-[var(--accent)]">Profile ›</Link>}
      </div>
      <header className="mt-2">
        <h1 className="font-serif text-[24px] font-semibold leading-tight">{c.who}</h1>
        <p className="mt-0.5 text-[13.5px] text-[var(--muted)]">{[c.email, c.eventLine].filter(Boolean).join(" · ")}</p>
        {c.waitDays >= 1 && <p className="mt-0.5 text-[13px] font-semibold text-[var(--red)]">Waiting {c.waitDays} day{c.waitDays > 1 ? "s" : ""} for a reply</p>}
        {c.next && <p className="mt-1.5 text-[13.5px]">➜ {c.next}</p>}
        {chips.length > 0 && <div className="mt-2 flex flex-wrap gap-1.5">{chips.map((x) => <span key={x} className="chip">{x}</span>)}</div>}
      </header>

      <ol className="mt-4 space-y-3">
        {c.thread.length ? c.thread.map((m) => (
          <li key={m.id} className={"card p-4 " + (m.dir === "out" ? "ml-6 border-l-4" : m.dir === "note" ? "opacity-75" : "mr-6")} style={m.dir === "out" ? { borderLeftColor: "var(--accent)" } : undefined}>
            <div className="flex items-baseline justify-between gap-2 text-[13px]">
              <span className="font-semibold">{m.dir === "out" ? "Eman" : m.dir === "in" ? c.who : m.label}</span>
              <span className="shrink-0 text-[var(--muted)]">{m.when}</span>
            </div>
            {m.subject && m.dir !== "note" && <div className="text-[13px] text-[var(--muted)]">{m.subject}</div>}
            <p className="mt-1.5 whitespace-pre-wrap break-words text-[15px] leading-snug">{m.text || (m.dir === "out" ? "(sent from Eman's Mail; open Mail › Sent for the full text)" : "(no message written)")}</p>
          </li>
        )) : <li className="card p-4 text-[14px] text-[var(--muted)]">No emails on record yet.</li>}
      </ol>

      <ConvActions to={c.email || ""} subject={c.replySubject} first={firstName(c.who)} ids={c.ids} leadId={c.leadId} who={c.who}
                   pamphlets={pamphlets.map((p) => p.name)} canReply={!!c.email} isPerson={c.isPerson}
                   leadNote={[c.facts.service, ...c.facts.dates, c.facts.time, c.facts.place, c.facts.hours, c.facts.guests, c.facts.excerpt, c.email && `(${c.email})`].filter(Boolean).join(" · ")}
                   leadEvent={c.facts.iso[0] || ""} firstId={c.ids[0] || ""} />
    </>
  );
}

export default function ThreadPage(props: PageProps<"/inbox/t/[key]">) {
  return <Suspense fallback={<Skeleton />}><Thread params={props.params as Promise<{ key: string }>} /></Suspense>;
}
