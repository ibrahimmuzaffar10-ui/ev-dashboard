// Mail-style Inbox (12/6, Ibrahim): tabs + one row per client; tap a row to open the conversation and reply from there.
import { Suspense } from "react";
import Link from "next/link";
import { loadSent, todayCT } from "@/lib/data";
import { loadConvs, when, type Conv } from "@/lib/inbox";
import { Empty } from "@/components/ui";
import { PageTitle, Skeleton } from "@/components/page-title";
import { MacStatus, type Health, type OutRow } from "./mac-status";
import { oldGet } from "@/lib/bridge";

const TABS = [["needs", "Needs you"], ["waiting", "Waiting"], ["money", "Money"], ["sent", "Sent"], ["other", "Other"]] as const;
type Tab = (typeof TABS)[number][0];

function Row({ c }: { c: Conv }) {
  return (
    <li>
      <Link href={`/inbox/t/${c.key}`} className="flex gap-3 px-4 py-3 active:bg-[var(--line)]">
        <span className="mt-2 h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: c.unread || c.waitDays >= 1 ? "var(--accent)" : "transparent" }} aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline justify-between gap-2">
            <span className={"truncate text-[16px] " + (c.unread || c.waitDays >= 1 ? "font-semibold" : "font-medium")}>{c.who}</span>
            {c.waitDays >= 1
              ? <span className="shrink-0 text-xs font-semibold text-[var(--red)]">{c.waitDays}d waiting</span>
              : <span className="shrink-0 text-xs text-[var(--muted)]">{c.when}</span>}
          </span>
          <span className="block truncate text-[14px]">{[c.eventLine, c.subject && c.subject !== c.kind ? c.subject : c.kind].filter(Boolean).join(" · ")}</span>
          <span className="line-clamp-2 text-[13.5px] leading-snug text-[var(--muted)]">{c.snippet || c.next || "(no message)"}</span>
        </span>
        <span className="self-center text-[var(--muted)]" aria-hidden>›</span>
      </Link>
    </li>
  );
}

async function List({ tab }: { tab: Promise<Tab> }) {
  const t = await tab;
  if (t === "sent") return <SentList />;
  const { convs, error } = await loadConvs();
  if (error) return <Empty>Couldn&apos;t load: {error}</Empty>;
  const count = (s: Tab) => convs.filter((c) => c.section === s).length;
  let rows = convs.filter((c) => c.section === t).sort((a, b) => b.sort.localeCompare(a.sort));
  if (t === "needs") rows = rows.sort((a, b) => b.waitDays - a.waitDays);
  return (
    <>
      <Tabs active={t} counts={{ needs: count("needs"), waiting: count("waiting"), money: count("money"), other: count("other") }} />
      {rows.length ? <ul className="card mt-3 divide-y divide-[var(--line)]">{rows.map((c) => <Row key={c.key} c={c} />)}</ul>
        : <Empty>{t === "needs" ? "Nobody is waiting on you 🎉" : "Nothing here."}</Empty>}
      {t === "waiting" && <p className="mt-2 text-center text-[12.5px] text-[var(--muted)]">You wrote last. They move to Needs you when they write back.</p>}
    </>
  );
}

async function SentList() {
  const [{ alerts, error }, today] = await Promise.all([loadSent(), todayCT()]);
  return (
    <>
      <Tabs active="sent" counts={{}} />
      {error ? <Empty>Couldn&apos;t load: {error}</Empty> : !alerts.length ? <Empty>Nothing sent yet.</Empty> : (
        <ul className="card mt-3 divide-y divide-[var(--line)]">
          {alerts.map((a) => {
            const [subject, ...rest] = a.detail.split(" — ");
            const inner = (
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline justify-between gap-2"><span className="truncate text-[15px] font-medium">{subject || a.title}</span><span className="shrink-0 text-xs text-[var(--muted)]">{when(a.at, today)}</span></span>
                <span className="line-clamp-2 text-[13.5px] leading-snug text-[var(--muted)]">{rest.join(" — ") || "(sent from Eman's Mail)"}</span>
              </span>
            );
            return <li key={a.id}>{a.leadId ? <Link href={`/inbox/t/${a.leadId}`} className="flex gap-3 px-4 py-3 active:bg-[var(--line)]">{inner}<span className="self-center text-[var(--muted)]">›</span></Link> : <div className="flex gap-3 px-4 py-3">{inner}</div>}</li>;
          })}
        </ul>
      )}
      <p className="mt-2 text-center text-[12.5px] text-[var(--muted)]">What Eman sent, as seen in her Mail Sent folder (checked every 2 hours, or with Check email now).</p>
    </>
  );
}

function Tabs({ active, counts }: { active: Tab; counts: Partial<Record<Tab, number>> }) {
  return (
    <nav className="-mx-4 mt-3 flex gap-2 overflow-x-auto px-4 pb-1">
      {TABS.map(([k, label]) => (
        <Link key={k} href={k === "needs" ? "/inbox" : `/inbox?tab=${k}`} replace
              className="shrink-0 rounded-full border px-3.5 py-1.5 text-[14px] font-medium"
              style={k === active ? { background: "var(--accent)", color: "white", borderColor: "var(--accent)" } : { borderColor: "var(--line)" }}>
          {label}{counts[k] ? ` ${counts[k]}` : ""}
        </Link>
      ))}
      <Link href="/inbox/handled" className="shrink-0 rounded-full border border-[var(--line)] px-3.5 py-1.5 text-[14px] font-medium">Done</Link>
    </nav>
  );
}

async function Status() {
  const [health, out] = await Promise.all([oldGet<Health>("/api/health"), oldGet<{ rows: OutRow[] }>("/api/outbox")]);
  return <MacStatus health={health} rows={out?.rows || []} />;
}

export default function Inbox(props: PageProps<"/inbox">) {
  const tab = (props.searchParams as Promise<{ tab?: string }>).then((s) => (TABS.some(([k]) => k === s?.tab) ? s.tab : "needs") as Tab);
  return (
    <>
      <PageTitle title="Inbox" right={
        <div className="flex gap-2">
          <Link href="/inbox/pamphlets" className="btn !min-h-9 !px-3 text-[14px]">📎 Pamphlets</Link>
          <Link href="/inbox/new" className="btn btn-primary !min-h-9 !px-3 text-[14px]" aria-label="New email">✏️ New</Link>
        </div>
      } />
      <Suspense fallback={null}><Status /></Suspense>
      <Suspense fallback={<Skeleton />}><List tab={tab} /></Suspense>
    </>
  );
}
