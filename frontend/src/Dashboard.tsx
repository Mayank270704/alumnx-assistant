import { type ReactNode, useEffect, useState } from "react";
import { call } from "./api";
import { money, STAGES } from "./Cards";
import type { Rating, Stage, Usage } from "./types";

interface Count { label: string; n: number }
interface Overview {
  conversations: number; queries: number; cost_per_query: number; saved_answers: number; not_covered: number;
  facts_stopped: number; pending_insights: number;
  usage: { input: number; output: number; cost: number; paid: number; calls: number; retries: number };
  blocked: Count[]; skill_gaps: Count[]; categories: Count[];
  feedback: { source: "human" | "ai"; rating: Rating; n: number }[];
  chat_sentiment: { rating: Rating; n: number }[];
  stages: Stage[]; trend: { day: string; tokens: number; cost: number }[];
  unanswered: { question: string; at: string; conversation: string }[];
  quota: { used: number; limit: number; alert: boolean };
}
interface Row {
  id: string; title: string; sentiment: Rating | null; insight_state: string; at: string; queries: number;
  human: number; ai: number; human_rating: Rating | null; input: number; output: number; cost: number;
}
interface Detail {
  title: string; sentiment: Rating | null; sentiment_reason: string | null; usage: Usage;
  messages: { id: number; role: string; content: string; category: string | null; rating: Rating | null; source: string | null; not_covered: boolean; turn_id: string | null }[];
  calls: { turn_id: string | null; stage: string; model: string; input: number; output: number; cost: number; retries: number; ok: boolean; latency_ms: number }[];
}

const MOODS: [Rating, string, string][] = [
  ["happy", "😊", "Happy"], ["neutral", "😐", "Neutral"], ["not_happy", "🙁", "Not happy"]];
const mood = (r: Rating | null) => { const m = MOODS.find(([k]) => k === r); return m ? `${m[1]} ${m[2]}` : "Pending"; };
const short = (n: number) => n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1e4 ? `${(n / 1e3).toFixed(1)}K` : n.toLocaleString();
const percent = (n: number, all: number) => (all ? Math.round((100 * n) / all) : 0);
const sum = (list: { n: number }[]) => list.reduce((t, i) => t + i.n, 0);

export default function Dashboard() {
  const [days, setDays] = useState(7);
  const [data, setData] = useState<Overview | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function load() {
    try {
      const [o, r] = await Promise.all([call<Overview>("GET", `/api/admin/overview?days=${days}`),
        call<Row[]>("GET", `/api/admin/conversations?days=${days}`)]);
      setData(o); setRows(r); setError("");
    } catch (e) { setError((e as Error).message); }
  }
  useEffect(() => { void load(); }, [days]);

  async function more() {
    setRows([...rows, ...await call<Row[]>("GET", `/api/admin/conversations?days=${days}&offset=${rows.length}`)]);
  }
  async function judgeNow() {
    setBusy(true);
    try { await call("POST", "/api/admin/insights"); } catch (e) { setError((e as Error).message); }
    await load();
    setBusy(false);
  }

  if (!data) return <div className="center">{error ? <p className="error">{error}</p> : <div className="spinner" />}</div>;
  const human = data.feedback.filter((f) => f.source === "human");
  const ai = data.feedback.filter((f) => f.source === "ai");
  const happy = sum(human.filter((f) => f.rating === "happy"));

  return (
    <div className="dash">
      <header className="dash-top">
        <img src="/icon.svg" alt="" width={36} />
        <div><h1>Agent analytics</h1><a href="#">← Back to chat</a></div>
        <select aria-label="Date range" value={days} onChange={(e) => setDays(Number(e.target.value))}>
          <option value={1}>Today</option><option value={7}>Last 7 days</option><option value={30}>Last 30 days</option></select>
      </header>
      {error && <p className="error">{error}</p>}
      {data.quota.alert && <p className="notice">⚠ {data.quota.used} of {data.quota.limit} AI calls used today.</p>}

      <section className="tiles">
        <Tile label="Conversations" value={short(data.conversations)} />
        <Tile label="Questions" value={short(data.queries)} note={`${data.saved_answers} answered with 0 tokens`} />
        <Tile label="Users who rated Happy" value={sum(human) ? `${percent(happy, sum(human))}%` : "–"} note={`Human ratings: ${sum(human)}`} />
        <Tile label="Tokens" value={short(data.usage.input + data.usage.output)}
          note={`${short(data.usage.input)} in · ${short(data.usage.output)} out`} />
        <Tile label="Estimated cost" value={money(data.usage.cost)} note={`Really paid: ${money(data.usage.paid)}`} />
        <Tile label="Cost per question" value={money(data.cost_per_query)}
          note={`AI calls today: ${data.quota.used} of ${data.quota.limit}`} />
      </section>

      <div className="grid">
        <Panel title="What people ask about" note={data.pending_insights
          ? <>{data.pending_insights} chats pending <button className="secondary small" disabled={busy} onClick={judgeNow}>
            {busy ? "Working…" : "Analyse now"}</button></> : "All chats analysed"}>
          <Bars items={data.categories} empty="Question types appear after a chat has been quiet for 10 minutes." />
        </Panel>

        <Panel title="How users feel about replies" note="Two sources, always kept apart">
          <MoodBar name="👤 Human Provided" items={human} />
          <MoodBar name="🤖 AI Evaluated" items={ai} />
          <MoodBar name="🤖 Whole chats (AI Evaluated)" items={data.chat_sentiment} />
          <div className="legend">{MOODS.map(([k, face, label]) => <span key={k}><i className={k} />{face} {label}</span>)}</div>
        </Panel>

        <Panel title="Tokens each day"><Columns days={data.trend} pick={(d) => d.tokens} show={short} /></Panel>
        <Panel title="Estimated cost each day"><Columns days={data.trend} pick={(d) => d.cost} show={money} /></Panel>

        <Panel title="Cost by stage" note={`${data.usage.calls} AI calls, ${data.usage.retries} retries`}>
          <StageTable stages={data.stages} /></Panel>

        <Panel title="Questions we could not answer" note={`${data.not_covered} in total. Add these to the Knowledge Base.`}>
          {data.unanswered.length ? <ul className="plain">{data.unanswered.map((u, i) =>
            <li key={i}><button className="link" onClick={() => setOpen(u.conversation)}>{u.question}</button></li>)}</ul>
            : <p className="muted">None in this period.</p>}</Panel>

        <Panel title="Skills users are missing" note="Ideas for new course topics">
          <Bars items={data.skill_gaps} empty="Appears after users match a resume with jobs." /></Panel>
        <Panel title="Stopped by the traffic shield" note={`0 tokens used. Wrong facts stopped: ${data.facts_stopped}`}>
          <Bars items={data.blocked} empty="Nothing was blocked." /></Panel>
      </div>

      <Panel title="Conversations" wide>
        <div className="scroll"><table><thead><tr><th>Chat</th><th>Questions</th><th>User rating</th><th>AI sentiment</th>
          <th>Ratings by</th><th>Tokens in / out</th><th>Cost</th></tr></thead>
          <tbody>{rows.map((r) => <tr key={r.id}>
            <td><button className="link" onClick={() => setOpen(r.id)}>{r.title}</button></td><td>{r.queries}</td>
            <td>{r.human_rating ? mood(r.human_rating) : <span className="muted">Not rated</span>}</td>
            <td>{r.insight_state === "failed" ? "Will retry" : mood(r.sentiment)}</td>
            <td>{[r.human && `👤 ${r.human}`, r.ai && `🤖 ${r.ai}`].filter(Boolean).join("  ") || "–"}</td>
            <td>{r.input.toLocaleString()} / {r.output.toLocaleString()}</td><td>{money(r.cost)}</td></tr>)}</tbody></table></div>
        {rows.length > 0 && rows.length % 20 === 0 && <button className="secondary" onClick={more}>Show more</button>}
      </Panel>
      {open && <ChatDetail id={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

const Tile = ({ label, value, note }: { label: string; value: string; note?: string }) =>
  <div className="tile"><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</div>;

const Panel = ({ title, note, wide, children }: { title: string; note?: ReactNode; wide?: boolean; children: ReactNode }) =>
  <section className={`panel ${wide ? "wide" : ""}`}><header><h2>{title}</h2>{note && <span className="muted">{note}</span>}</header>{children}</section>;

function Bars({ items, empty }: { items: Count[]; empty: string }) {
  if (!items.length) return <p className="muted">{empty}</p>;
  const top = Math.max(...items.map((i) => i.n)), all = sum(items);
  return <div className="bars">{items.map((i) => <div key={i.label} title={`${i.label}: ${i.n} (${percent(i.n, all)}%)`}>
    <span>{i.label}</span><div><i style={{ width: `${(100 * i.n) / top}%` }} /></div><b>{i.n}</b></div>)}</div>;
}

function MoodBar({ name, items }: { name: string; items: { rating: Rating; n: number }[] }) {
  const all = sum(items);
  const of = (r: Rating) => sum(items.filter((i) => i.rating === r));
  return <div className="mood"><div className="mood-name"><span>{name}</span><span className="muted">{all}</span></div>
    {all ? <div className="mood-bar" role="img" aria-label={MOODS.map(([k, , l]) => `${l} ${of(k)}`).join(", ")}>
      {MOODS.filter(([k]) => of(k)).map(([k, , label]) => <i key={k} className={k} style={{ flexGrow: of(k) }}
        title={`${label}: ${of(k)} (${percent(of(k), all)}%)`}>{percent(of(k), all) >= 12 && `${percent(of(k), all)}%`}</i>)}</div>
      : <div className="mood-bar empty" />}</div>;
}

function Columns({ days, pick, show }: { days: Overview["trend"]; pick: (d: Overview["trend"][0]) => number; show: (n: number) => string }) {
  const [at, setAt] = useState<number | null>(null);
  const top = Math.max(...days.map(pick));
  const label = (d: string) => new Date(`${d}T00:00`).toLocaleDateString([], { day: "numeric", month: "short" });
  const peak = days.findIndex((d) => pick(d) === top);
  const shown = at ?? (top ? peak : null);
  return <>
    <p className="readout">{shown === null ? "No AI use in this period" : `${label(days[shown].day)}: ${show(pick(days[shown]))}${at === null ? " (highest)" : ""}`}</p>
    <div className="columns" onMouseLeave={() => setAt(null)}>{days.map((d, i) =>
      <div key={d.day} tabIndex={0} aria-label={`${label(d.day)}: ${show(pick(d))}`} onMouseEnter={() => setAt(i)}
        onFocus={() => setAt(i)} onBlur={() => setAt(null)}>
        <i style={{ height: top ? `${(100 * pick(d)) / top}%` : 0 }} className={i === shown ? "on" : ""} /></div>)}</div>
    <div className="axis"><span>{label(days[0].day)}</span>{days.length > 1 && <span>{label(days.at(-1)!.day)}</span>}</div>
  </>;
}

const StageTable = ({ stages }: { stages: Stage[] }) =>
  <div className="scroll"><table><thead><tr><th>Stage</th><th>Calls</th><th>In</th><th>Out</th><th>Cost</th></tr></thead>
    <tbody>{stages.map((s) => <tr key={s.stage}><td>{STAGES[s.stage] ?? s.stage}</td><td>{s.calls}</td>
      <td>{s.input.toLocaleString()}</td><td>{s.output.toLocaleString()}</td><td>{money(s.cost)}</td></tr>)}</tbody></table></div>;

/** Tokens and cost of one question: every AI call made while answering it. */
function TurnCost({ calls }: { calls: Detail["calls"] }) {
  const tokens = calls.reduce((t, c) => t + c.input + c.output, 0);
  return <span className="chip">{tokens.toLocaleString()} tokens · {money(calls.reduce((t, c) => t + c.cost, 0))}</span>;
}

function ChatDetail({ id, onClose }: { id: string; onClose: () => void }) {
  const [d, setD] = useState<Detail | null>(null);
  useEffect(() => { void call<Detail>("GET", `/api/admin/conversations/${id}`).then(setD, onClose); }, [id]);
  return <div className="modal" role="dialog" aria-modal="true" aria-label="Conversation" onClick={onClose}>
    <div className="detail" onClick={(e) => e.stopPropagation()}>
      <button className="icon close" aria-label="Close" onClick={onClose}>✕</button>
      {!d ? <div className="spinner" /> : <>
        <h2>{d.title}</h2>
        <p>Whole chat, AI Evaluated: <b>{mood(d.sentiment)}</b>{d.sentiment_reason && `. ${d.sentiment_reason}`}</p>
        <h3>Tokens and cost: {(d.usage.input + d.usage.output).toLocaleString()} tokens, {money(d.usage.cost)}</h3>
        <StageTable stages={d.usage.stages} />
        <h3>Messages</h3>
        {d.messages.map((m) => <div key={m.id} className={`line ${m.role}`}><b>{m.role === "user" ? "User" : "Assistant"}</b>
          {m.category && <span className="chip">{m.category}</span>}
          {m.rating && <span className="chip">{mood(m.rating)} · {m.source === "human" ? "👤 Human Provided" : "🤖 AI Evaluated"}</span>}
          {m.not_covered && <span className="chip missing">Not covered</span>}{m.role === "assistant" && <TurnCost calls={d.calls.filter((c) => c.turn_id && c.turn_id === m.turn_id)} />}<p>{m.content}</p></div>)}
        <details><summary>Every AI call ({d.calls.length})</summary><div className="scroll"><table>
          <thead><tr><th>Stage</th><th>Model</th><th>In</th><th>Out</th><th>Cost</th><th>Retries</th><th>Time</th></tr></thead>
          <tbody>{d.calls.map((c, i) => <tr key={i}><td>{STAGES[c.stage] ?? c.stage}{!c.ok && " (failed)"}</td><td>{c.model}</td>
            <td>{c.input}</td><td>{c.output}</td><td>{money(c.cost)}</td><td>{c.retries}</td><td>{(c.latency_ms / 1000).toFixed(1)}s</td></tr>)}</tbody>
        </table></div></details></>}
    </div></div>;
}
