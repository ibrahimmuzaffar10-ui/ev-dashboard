// Mail-style Inbox (12/6): one conversation per client, built the same way for the list and the conversation screen.
import "server-only";
import { loadAlerts, loadLeads, loadThreads, todayCT, type Alert, type Lead, type ThreadItem } from "@/lib/data";
import { extractFacts, type Facts } from "@/lib/facts";

export const KIND: Record<string, [string, string]> = {
  new_inquiry: ["Website form", "amber"], possible_inquiry: ["Possible inquiry", "amber"], unclear: ["Unclear message", "grey"],  // leak-check: allow: the app word "inquiry", not client data
  client_email: ["Email", "blue"], payment: ["Zelle payment", "green"], contract_signed: ["Contract signed", "green"],
  reminder: ["Reminder", "red"], email: ["Email", "grey"], sent: ["Eman", "grey"], intake: ["Contract details", "amber"],
};
export const PERSON = ["new_inquiry", "possible_inquiry", "client_email", "unclear", "email"];
const MONEY = ["payment", "contract_signed"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export type Msg = { id: string; at: string | null; when: string; dir: "in" | "out" | "note"; label: string; subject: string; text: string };
export type Conv = {
  key: string; section: "needs" | "money" | "waiting" | "other"; who: string; email: string | null; leadId: string | null; ids: string[];
  kind: string; tone: string; when: string; sort: string; subject: string; snippet: string; waitDays: number; unread: boolean;
  eventLine: string | null; next: string | null; facts: Facts; isPerson: boolean; replySubject: string; thread: Msg[];
};

export function when(at: string | null, today: string) {
  if (!at) return "";
  const dt = new Date(at);                                       // stored with its time zone; shown in Houston time
  const d = new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago" }).format(dt);
  if (d === today) return dt.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit", timeZone: "America/Chicago" });
  return dt.toLocaleDateString("en-US", { month: "short", day: "numeric", timeZone: "America/Chicago" });
}
const day = (iso: string) => `${MON[Number(iso.slice(5, 7)) - 1]} ${Number(iso.slice(8, 10))}`;
const dayOf = (at: string | null) => (at ? new Intl.DateTimeFormat("en-CA", { timeZone: "America/Chicago" }).format(new Date(at)) : "");
const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);
export const who = (title: string) => (title.includes(": ") ? title.split(": ").slice(1).join(": ") : title).replace(/ \(in Junk!\)/, "");

function eventLine(l: Lead | undefined) {
  if (!l) return null;
  const d = l.days.find((x) => x.day)?.day;
  const svc = l.service && l.service !== "unknown" ? l.service.replace(/_/g, " ") : "";
  return [d ? "📅 " + day(d) : l.eventText ? "📅 " + l.eventText : "", svc].filter(Boolean).join(" · ") || null;
}

// "subject — body" (client emails, Eman's sent mail) or a website-form summary
function split(t: ThreadItem | Alert): { subject: string; text: string } {
  const det = t.detail.split("\n📞")[0].trim();
  if (t.type === "sent" || t.type === "client_email") {
    const [s, ...rest] = det.split(" — ");
    return { subject: t.type === "sent" ? (s || t.title.replace(/^Eman replied: /, "")) : s, text: rest.join(" — ").trim() };
  }
  if (PERSON.includes(t.type)) return { subject: KIND[t.type]?.[0] || "Message", text: det };
  return { subject: t.title, text: det };
}

function msgsOf(items: (ThreadItem | Alert)[], today: string): Msg[] {
  return items.map((t) => {
    const { subject, text } = split(t);
    return { id: t.id, at: t.at, when: when(t.at, today), dir: t.type === "sent" ? "out" : PERSON.includes(t.type) ? "in" : "note",
      label: KIND[t.type]?.[0] || t.type, subject, text } satisfies Msg;
  }).sort((a, b) => (a.at || "").localeCompare(b.at || ""));       // oldest first, like a mail thread
}

export async function loadConvs(): Promise<{ convs: Conv[]; today: string; error?: string }> {
  const today = await todayCT();
  const [{ alerts, error }, { leads }] = await Promise.all([loadAlerts(), loadLeads()]);
  if (error) return { convs: [], today, error };
  const byId = new Map(leads.map((l) => [l.id, l]));

  // one conversation per client: their lead, else their email address, else the message alone (payments)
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

  const convs: Conv[] = [...groups.values()].map((g) => {
    const first = g[0];                                           // newest (loadAlerts is newest first)
    const person = g.filter((a) => PERSON.includes(a.type));
    const main = person[0] || first;
    const [kind, tone] = KIND[main.type] || [main.type, "grey"];
    const lead = main.leadId ? byId.get(main.leadId) : undefined;
    const oldestIn = person.length ? person[person.length - 1].at : null;
    const thread = msgsOf(main.leadId ? histOf(main.leadId) : g, today);
    const lastClient = [...thread].reverse().find((m) => m.dir === "in");
    const s = split(main);
    const refEmail = [...thread].reverse().find((m) => m.dir === "out" || (m.dir === "in" && m.label === "Email"));
    const section: Conv["section"] = person.length ? (main.leadId || main.type !== "unclear" ? "needs" : "other") : g.every((a) => MONEY.includes(a.type)) ? "money" : "needs";
    return {
      key: lead ? lead.id : main.id, section, who: lead?.client || who(main.title), email: main.fromEmail || lead?.email || null, leadId: main.leadId, ids: g.map((a) => a.id),
      kind: kind + (main.title.includes("(in Junk!)") ? " · found in Junk" : ""), tone, when: when(first.at, today), sort: first.at || "",
      subject: s.subject.slice(0, 140), snippet: (lastClient?.text || s.text).replace(/\s+/g, " ").slice(0, 160),
      waitDays: oldestIn ? Math.max(0, daysBetween(dayOf(oldestIn), today)) : 0, unread: g.some((a) => a.unread),
      eventLine: eventLine(lead), next: lead?.next || null, facts: extractFacts(main.title, main.detail), isPerson: PERSON.includes(main.type),
      replySubject: replySubject(refEmail?.subject, lead?.service || null), thread,
    };
  });
  for (const l of waitingLeads) {
    const thread = msgsOf(histOf(l.id), today);
    const last = thread[thread.length - 1];
    const refEmail = [...thread].reverse().find((m) => m.dir === "out" || (m.dir === "in" && m.label === "Email"));
    convs.push({
      key: l.id, section: "waiting", who: l.client, email: l.email, leadId: l.id, ids: [], kind: "You wrote last", tone: "grey",
      when: last ? last.when : l.lastContact ? day(l.lastContact) : "", sort: last?.at || l.lastContact || "",
      subject: last?.subject || "", snippet: (last?.text || l.next || "").replace(/\s+/g, " ").slice(0, 160), waitDays: 0, unread: false,
      eventLine: eventLine(l), next: l.next, facts: extractFacts("", ""), isPerson: false, replySubject: replySubject(refEmail?.subject, l.service), thread,
    });
  }
  return { convs, today };
}

function replySubject(last: string | undefined, service: string | null) {
  if (last && last.trim() && !/^(Website form|Email|Message)$/.test(last)) return /^re:/i.test(last) ? last : "Re: " + last;
  const svc = service && service !== "unknown" ? service.replace(/_/g, " ") + " " : "";
  return `Your ${svc}inquiry | Emanant Visuals`;  // leak-check: allow: the app word "inquiry", not client data
}

export const firstName = (name: string) => (/^[A-Za-z][A-Za-z'-]+$/.test(name.split(" ")[0]) ? name.split(" ")[0] : "there");
