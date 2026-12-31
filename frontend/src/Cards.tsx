import { useState } from "react";
import { call } from "./api";
import type { Job, JobResult, Message, Profile, Rating, Usage } from "./types";

export const money = (usd: number) => (usd === 0 ? "$0" : usd < 0.01 ? `$${usd.toFixed(5)}` : `$${usd.toFixed(2)}`);
export const STAGES: Record<string, string> = {
  choose_tool: "Choose a tool", write_answer: "Write the answer", read_resume: "Read the resume",
  job_requirements: "Read job posts", summary: "Summarise old messages", insight: "Judge sentiment",
};

/** Small, safe formatting: *bold* and "- " lists. No HTML is ever inserted. */
export function Rich({ text }: { text: string }) {
  const bold = (line: string) => line.split(/(\*{1,2}[^*\n]+\*{1,2})/).map((part, i) =>
    /^\*.+\*$/.test(part) ? <strong key={i}>{part.replace(/\*/g, "")}</strong> : part);
  return <>{text.split("\n").map((line, i) => {
    const item = /^\s*[-•*]\s+(.*)/.exec(line);
    return item ? <div key={i} className="bullet">{bold(item[1])}</div>
      : line.trim() ? <div key={i}>{bold(line)}</div> : <div key={i} className="gap" />;
  })}</>;
}

export function JobCards({ data, onWhatIf }: { data: JobResult; onWhatIf: (skill: string) => void }) {
  return (
    <div className="jobs">
      {data.what_if && <p className="what-if">With <b>{data.what_if.skills.join(", ")}</b>,{" "}
        {data.what_if.better_matches === 1 ? "1 job fits" : `${data.what_if.better_matches || "no"} jobs fit`} you better.</p>}
      {data.jobs.map((job) => <JobCard key={job.link} job={job} onWhatIf={onWhatIf} />)}
      {!data.personal_score && <p className="muted">Upload a resume to see how well each job fits you.</p>}
      {!!data.hidden?.length && <details><summary>{data.hidden.length} hidden: a must-have is missing</summary>
        <ul>{data.hidden.map((h, i) => <li key={i}>{h.title}: {h.reason}</li>)}</ul></details>}
    </div>
  );
}

function JobCard({ job, onWhatIf }: { job: Job; onWhatIf: (skill: string) => void }) {
  const m = job.match;
  return (
    <article className="job">
      <header>
        <div><strong>{job.title}</strong>
          <span className="muted">{[job.company, job.location].filter(Boolean).join(" · ")}</span></div>
        {m && <span className="score" title="Match score out of 100">{m.score}
          {m.score_if_learned && m.score_if_learned > m.score ? <> → {m.score_if_learned}</> : null}<small>/100</small></span>}
      </header>
      {m && <>
        <div className="parts">
          <span>Skills {m.parts.skills}/60</span><span>Experience {m.parts.experience}/25</span>
          <span>Preferences {m.parts.preferences}/15</span>
        </div>
        <div className="chips">
          {m.have.slice(0, 8).map((s) => <span key={s} className="chip have">✓ {s}</span>)}
          {m.missing.slice(0, 6).map((s) => <button key={s} className="chip missing"
            title={`See your score if you learn ${s}`} onClick={() => onWhatIf(s)}>+ {s}</button>)}
        </div>
        {m.skills_listed === false &&
          <p className="muted">This listing does not show its skills here, so the score is less sure.</p>}
        {m.learn.map((l) => <p key={l.skill} className="learn">{l.course
          ? <><b>{l.skill}</b>: taught in {l.course}{l.week && `, ${l.week}`}</>
          : <span className="muted">{l.skill}: the Knowledge Base does not mention a course for this.</span>}</p>)}
      </>}
      <a href={job.link} target="_blank" rel="noopener noreferrer">View job ↗</a>
    </article>
  );
}

const LISTS: [keyof Profile, string][] = [
  ["skills", "Skills"], ["qualifications", "Qualifications"], ["experience", "Experience"],
  ["target_roles", "Roles you want"], ["preferred_locations", "Places you prefer"]];

export function ResumeCard({ data, removed, active, onConfirmed }:
  { data: Profile; removed: string[]; active: boolean; onConfirmed: () => void }) {
  const [lists, setLists] = useState(() => Object.fromEntries(LISTS.map(([k]) => [k,
    (data[k] as string[]).join(k === "experience" ? "\n" : ", ")])));
  const [years, setYears] = useState(String(data.experience_years));
  const [mode, setMode] = useState(data.work_mode);
  const [state, setState] = useState<"edit" | "saving" | "done">("edit");
  const [error, setError] = useState("");

  async function confirm() {
    setState("saving");
    const split = (k: string) => lists[k].split(k === "experience" ? "\n" : /[,\n]/).map((s) => s.trim()).filter(Boolean);
    try {
      await call("PUT", "/api/profile", {
        ...Object.fromEntries(LISTS.map(([k]) => [k, split(k)])),
        experience_years: Math.min(60, Math.max(0, Number(years) || 0)), work_mode: mode,
      });
      setState("done");
      onConfirmed();
    } catch (e) { setError((e as Error).message); setState("edit"); }
  }

  const locked = !active || state !== "edit";
  return (
    <div className="resume">
      {!!removed.length && <p className="muted">🔒 Removed before the AI read it: {removed.join(", ")}</p>}
      {LISTS.map(([k, label]) => <label key={k}>{label}
        <textarea rows={k === "skills" || k === "experience" ? 3 : 1} disabled={locked} value={lists[k]}
          onChange={(e) => setLists({ ...lists, [k]: e.target.value })} /></label>)}
      <div className="row">
        <label>Years of experience<input type="number" min={0} max={60} step={0.5} disabled={locked} value={years}
          onChange={(e) => setYears(e.target.value)} /></label>
        <label>Work mode<select disabled={locked} value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="">Any</option><option value="remote">Remote</option>
          <option value="hybrid">Hybrid</option><option value="onsite">On-site</option></select></label>
      </div>
      {error && <p className="error">{error}</p>}
      {active && <button className="primary" disabled={locked} onClick={confirm}>
        {state === "done" ? "✓ Confirmed" : "These details are correct. Find jobs"}</button>}
    </div>
  );
}

const FACES: [Rating, string, string][] = [
  ["happy", "😊", "Happy"], ["neutral", "😐", "Neutral"], ["not_happy", "🙁", "Not happy"]];

export function Feedback({ message, onRated }: { message: Message; onRated: (r: Rating) => void }) {
  async function rate(rating: Rating) {
    const before = message.rating;
    onRated(rating);
    try { await call("POST", `/api/messages/${message.id}/rating`, { rating }); }
    catch { if (before) onRated(before); }
  }
  return <div className="rate" role="group" aria-label="Rate this reply">
    {FACES.map(([value, face, label]) => <button key={value} aria-pressed={message.rating === value}
      onClick={() => rate(value)}>{face} {label}</button>)}</div>;
}

export function UsageLine({ usage, label }: { usage: Usage; label: string }) {
  if (!usage.stages.length) return <span className="usage">{label}: 0 tokens · $0</span>;
  return (
    <details className="usage">
      <summary>{label}: {(usage.input + usage.output).toLocaleString()} tokens · {money(usage.cost)}</summary>
      <table><thead><tr><th>Stage</th><th>In</th><th>Out</th><th>Cost</th></tr></thead>
        <tbody>{usage.stages.map((s) => <tr key={s.stage}><td>{STAGES[s.stage] ?? s.stage}{s.calls > 1 && ` ×${s.calls}`}</td>
          <td>{s.input.toLocaleString()}</td><td>{s.output.toLocaleString()}</td><td>{money(s.cost)}</td></tr>)}
          <tr><td>Total</td><td>{usage.input.toLocaleString()}</td><td>{usage.output.toLocaleString()}</td><td>{money(usage.cost)}</td></tr>
        </tbody></table>
      <p className="muted">Estimated at the paid price. The free plan costs $0.</p>
    </details>
  );
}
