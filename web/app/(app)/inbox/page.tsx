import { Suspense } from "react";
import { loadAlerts, loadLeads, loadThreads, todayCT, type Alert, type Lead, type ThreadItem } from "@/lib/data";
import { extractFacts } from "@/lib/facts";
import { Empty } from "@/components/ui";
import { PageTitle, Skeleton } from "@/components/page-title";
import { AlertCard, type CardData, type TItem } from "./alert-card";
import { MacStatus, type Health, type OutRow } from "./mac-status";
import { oldGet } from "@/lib/bridge";
import Link from "next/link";

const KIND: Record<string, [string, string]> = {
  new_inquiry: ["Website form", "amber"], possible_inquiry: ["Possible inquiry", "amber"], unclear: ["Unclear message", "grey"],  // leak-check: allow: the app word "inquiry", not client data
  client_email: ["Client email", "blue"], payment: ["Zelle payment", "green"], contract_signed: ["Contract signed", "green"],
  reminder: ["Reminder", "red"], email: ["Email", "grey"], sent: ["Eman replied", "grey"],
};
const PERSON = ["new_inquiry", "possible_inquiry", "client_email", "unclear", "email"];
const MONEY = ["payment", "contract_signed"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

function when(at: string | null, today: string) {
  if (!at) return "";
  const dt = new Date(at);                                       // stored with its time zone; shown in Houston time
  const d = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago" }).format(dt);
  if (d === today) return dt.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/Chicago" });
  return dt.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "America/Chicago" });
}
const day = (iso: string) => `${MON[Number(iso.slice(5, 7)) - 1]} ${Number(iso.slice(8, 10))}`;
const dayOf = (at: string | null) => (at ? new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago" }).format(new Date(at)) : "");
const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);
const who = (title: string) => (title.includes(": ") ? title.split(": ").slice(1).join(": ") : title).replace(/ \(in Junk!\)/, "");

function eventLine(l: Lead | undefined) {
  if (!l) return null;
  const d = l.days.find((x) => x.day)?.day;
  const svc = l.service && l.service !== "unknown" ? l.service.replace(/_/g, " ") : "";
  return [d ? "📅 " + day(d) : l.eventText ? "📅 " + l.eventText : "", svc].filter(Boolean).join(" · ") || null;
}

function threadOf(items: (ThreadItem | Alert)[], today: string): TItem[] {
  return items.map((t) => ({
    id: t.id, when: when(t.at, today),
    dir: t.type === "sent" ? "out" : PERSON.includes(t.type) ? "in" : "note",
    label: t.type === "sent" ? t.title.replace(/^Eman replied: /, "") || "Email" : (KIND[t.type]?.[0] || t.type),
    text: t.type === "sent" ? t.detail.split(" — ").slice(1).join(" — ") || t.detail : PERSON.includes(t.type) ? t.detail.split("\n📞")[0].trim() : t.title,
  }));
}

async function List() {
  const today = await todayCT();
  const [{ alerts, error }, { leads }] = await Promise.all([loadAlerts(), loadLeads()]);
  if (error) return <Empty>Couldn&apos;t load: {error}</Empty>;
  const byId = new Map(leads.map((l) => [l.id, l]));

  // one card per client: their lead, else their email address, else the message alone (payments)
  const groups = new Map<string, Alert[]>();
  for (const a of alerts) {
    const k = a.leadId ? "L:" + a.leadId : a.fromEmail && PERSON.includes(a.type) ? "E:" + a.fromEmail.toLowerCase() : "A:" + a.id;
    groups.set(k, [...(groups.get(k) || []), a]);
  }
  const openLeads = [...groups.keys()].filter((k) => k.startsWith("L:")).map((k) => k.slice(2));
  const waitingLeads = leads.filter((l) => l.status === "open" && !groups.has("L:" + l.id) && l.lastContact && daysBetween(l.lastContact, today) <= 45
    && !((d) => d.length > 0 && d.every((x) => x < today))(l.days.map((x) => x.day).filter((x): x is string => !!x)));
  const history = await loadThreads([...openLeads, ...waitingLeads.map((l) => l.id)]);
  const histOf = (id: string) => history.filter((h) => h.leadId === id);

  const cards = [...groups.values()].map((g) => {
    const first = g[0];                                           // newest (loadAlerts is newest first)
    const person = g.filter((a) => PERSON.includes(a.type));
    const main = person[0] || first;
    const [kind, tone] = KIND[main.type] || [main.type, "grey"];
    const lead = main.leadId ? byId.get(main.leadId) : undefined;
    const name = who(main.title);
    const oldestIn = person.length ? person[person.length - 1].at : null;
    const card: CardData = {
      id: main.id, ids: g.map((a) => a.id), kind: kind + (main.title.includes("(in Junk!)") ? " · found in Junk" : ""), tone,
      who: lead?.client || name, when: when(first.at, today), fromEmail: main.fromEmail, leadId: main.leadId, leadName: null,
      subject: main.detail.split(" — ")[0].split("\n")[0].slice(0, 120), facts: extractFacts(main.title, main.detail),
      count: g.reduce((n, a) => n + (PERSON.includes(a.type) ? a.count : 0), 0), isPerson: PERSON.includes(main.type), full: main.detail.split("\n📞")[0].trim(),
      waitDays: oldestIn ? Math.max(0, daysBetween(dayOf(oldestIn), today)) : 0, eventLine: eventLine(lead), next: lead?.next || null,
      thread: threadOf(main.leadId ? histOf(main.leadId) : g, today),
    };
    const section = person.length ? (main.leadId || main.type !== "unclear" ? "needs" : "other") : g.every((a) => MONEY.includes(a.type)) ? "money" : "needs";
    return { card, section, sort: first.at || "" };
  });
  const waiting: CardData[] = waitingLeads.sort((a, b) => (b.lastContact || "").localeCompare(a.lastContact || "")).map((l) => ({
    id: "", ids: [], kind: `You wrote last${l.lastContact ? " · " + day(l.lastContact) : ""}`, tone: "grey", who: l.client, when: "", fromEmail: null, leadId: l.id, leadName: null,
    subject: "", facts: extractFacts("", ""), count: 0, isPerson: false, full: "", waitDays: 0, eventLine: eventLine(l), next: l.next, thread: threadOf(histOf(l.id), today),
  }));

  const pick = (s: string) => cards.filter((c) => c.section === s).sort((a, b) => b.sort.localeCompare(a.sort)).map((c) => c.card);
  const needs = pick("needs").sort((a, b) => b.waitDays - a.waitDays), money = pick("money"), other = pick("other");
  return (
    <div className="mt-4 space-y-6">
      <Section title="Needs you" sub={needs.length ? `${needs.length} client${needs.length > 1 ? "s" : ""}, longest wait first` : ""}>
        {needs.length ? needs.map((c) => <AlertCard key={c.id} a={c} />) : <Empty>Nobody is waiting on you 🎉</Empty>}
      </Section>
      {money.length > 0 && <Section title="Money" sub="Payments and signed contracts to check">{money.map((c) => <AlertCard key={c.id} a={c} />)}</Section>}
      {waiting.length > 0 && (
        <Fold title={`Waiting on them (${waiting.length})`} sub="You replied last. They come back up top when they write.">
          {waiting.map((c) => <AlertCard key={c.leadId} a={c} />)}
        </Fold>
      )}
      {other.length > 0 && <Fold title={`Other (${other.length})`} sub="Unclear messages, probably not clients">{other.map((c) => <AlertCard key={c.id} a={c} />)}</Fold>}
    </div>
  );
}

function Section({ title, sub, children }: { title: string; sub?: string; children: React.ReactNode }) {
  return (
    <section>
      <h2 className="text-[13px] font-semibold uppercase tracking-wide text-[var(--muted)]">{title}{sub ? <span className="ml-2 font-normal normal-case tracking-normal">{sub}</span> : null}</h2>
      <div className="mt-2 space-y-3">{children}</div>
    </section>
  );
}
function Fold({ title, sub, children }: { title: string; sub: string; children: React.ReactNode }) {
  return (
    <details className="group">
      <summary className="cursor-pointer list-none text-[13px] font-semibold uppercase tracking-wide text-[var(--muted)]">
        <span className="group-open:hidden">▸</span><span className="hidden group-open:inline">▾</span> {title}
        <span className="ml-2 font-normal normal-case tracking-normal">{sub}</span>
      </summary>
      <div className="mt-2 space-y-3">{children}</div>
    </details>
  );
}

async function Status() {
  const [health, out] = await Promise.all([oldGet<Health>("/api/health"), oldGet<{ rows: OutRow[] }>("/api/outbox")]);
  return <MacStatus health={health} rows={out?.rows || []} />;
}

export default function Inbox() {
  return (
    <>
      <PageTitle title="Inbox" sub="One card per client · who needs you first" />
      <Suspense fallback={null}><Status /></Suspense>
      <Suspense fallback={<Skeleton />}><List /></Suspense>
      <p className="mt-6 text-center text-sm"><Link href="/inbox/handled" className="text-[var(--accent)]">Recently handled</Link></p>
    </>
  );
}
