import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ApiError, call, stream } from "./api";
import { Feedback, JobCards, ResumeCard, Rich, UsageLine } from "./Cards";
import type { Chat as ChatRow, Config, Message, StreamEvent, Usage } from "./types";

interface Page { messages: Message[]; more: boolean; usage: Usage | null }
const clock = (iso: string) => new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
const day = (iso: string) => new Date(iso).toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });

export default function Chat({ config, admin, onLeave }: { config: Config; admin: boolean; onLeave: () => void }) {
  const [chats, setChats] = useState<ChatRow[]>([]);
  const [moreChats, setMoreChats] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [more, setMore] = useState(false);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [draft, setDraft] = useState("");
  const [live, setLive] = useState<{ text: string; status: string } | null>(null);
  const [error, setError] = useState<{ text: string; retry: boolean } | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [showList, setShowList] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const current = useRef<string | null>(null);
  const running = useRef(0);

  // Newest 30 first. Older ones that were opened before stay in the list.
  const loadChats = (before = "") => call<ChatRow[]>("GET", `/api/conversations?before=${encodeURIComponent(before)}`).then((rows) => {
    const isNew = (c: ChatRow) => !rows.some((r) => r.id === c.id);
    setChats((old) => (before ? [...old.filter(isNew), ...rows] : [...rows, ...old.filter(isNew)]));
    setMoreChats((had) => (before || !chats.length ? rows.length === 30 : had));
  }, () => {});
  useEffect(() => { void loadChats(); }, []);
  useLayoutEffect(() => { bottom.current?.scrollIntoView({ block: "end" }); }, [messages.at(-1)?.id, live, error]);

  async function openChat(id: string) {
    current.current = id;
    setOpen(id); setMessages([]); setError(null); setLive(null); setShowList(false); setUsage(null);
    try {
      const page = await call<Page>("GET", `/api/conversations/${id}/messages`);
      if (current.current !== id) return;
      setMessages(page.messages); setMore(page.more); setUsage(page.usage);
      if (page.messages.some((m) => m.role === "user" && m.answered === false))
        setError({ text: "Your last message has no answer yet.", retry: true });
    } catch (e) { fail(e); }
  }

  async function older() {
    const page = await call<Page>("GET", `/api/conversations/${open}/messages?before=${messages[0].id}`);
    setMessages([...page.messages, ...messages]); setMore(page.more);
  }

  function newChat() {
    current.current = null;
    setOpen(null); setMessages([]); setUsage(null); setError(null); setLive(null); setShowList(false); setMore(false);
  }

  async function ensureChat(): Promise<string> {
    if (current.current) return current.current;
    const { id } = await call<{ id: string }>("POST", "/api/conversations");
    current.current = id;
    setOpen(id);
    return id;
  }

  function fail(e: unknown) {
    setError({ text: (e as Error).message, retry: false });
    if (e instanceof ApiError && e.status === 401) onLeave();
    if (e instanceof ApiError && e.reason === "human check") location.reload();
  }

  async function turn(path: (id: string) => string, body: unknown): Promise<boolean> {
    setError(null);
    running.current += 1;
    let accepted = false;
    try {
      const id = await ensureChat();
      const here = () => current.current === id;
      setLive((l) => l ?? { text: "", status: "typing…" });
      await stream(path(id), body, (e: StreamEvent) => {
        if (e.type === "saved") accepted = true;
        if (!here()) return;
        if (e.type === "saved" || e.type === "done") setMessages((m) => [...m, e.message]);
        if (e.type === "done" || e.type === "joined") setLive(null);
        if (e.type === "text") setLive((l) => ({ text: (l?.text ?? "") + e.text, status: "" }));
        if (e.type === "replace") setLive({ text: e.text, status: "" });
        if (e.type === "reset") setLive({ text: "", status: "typing…" });
        if (e.type === "status") setLive((l) => ({ text: l?.text ?? "", status: e.text }));
        if (e.type === "error") setError(e);
      });
      if (here()) {
        const page = await call<Page>("GET", `/api/conversations/${id}/messages`);
        if (here()) setUsage(page.usage);
      }
    } catch (e) { fail(e); }
    running.current -= 1;
    if (!running.current) setLive(null);
    void loadChats();
    return accepted;
  }

  async function send(text: string) {
    if (!text.trim()) return;
    setDraft("");
    const accepted = await turn((id) => `/api/conversations/${id}/messages`, { text });
    if (!accepted) setDraft((d) => d || text); // a blocked message is not lost
  }

  async function upload(chosen: File) {
    setFile(null); setError(null);
    setLive({ text: "", status: "reading your resume…" });
    try {
      const id = await ensureChat();
      const form = new FormData();
      form.append("file", chosen);
      form.append("made_up", "true");
      const { messages: added } = await call<{ messages: Message[] }>("POST", `/api/conversations/${id}/resume`, form);
      if (current.current === id) setMessages((m) => [...m, ...added]);
    } catch (e) { fail(e); }
    setLive(null);
    void loadChats();
  }

  async function remove(id: string) {
    if (!confirm("Delete this chat? This cannot be undone.")) return;
    await call("DELETE", `/api/conversations/${id}`);
    setChats((old) => old.filter((c) => c.id !== id));
    if (open === id) newChat();
    void loadChats();
  }

  const newestResume = messages.findLast((m) => m.payload?.resume)?.id;
  let lastDay = "";

  return (
    <div className={`app ${showList ? "list-open" : ""}`}>
      <aside>
        <header><strong>Chats</strong>
          <button className="icon" onClick={newChat} aria-label="New chat" title="New chat">＋</button></header>
        <nav>
          {chats.map((c) => <div key={c.id} className={`chat-row ${c.id === open ? "on" : ""}`}>
            <button onClick={() => openChat(c.id)}><strong>{c.title}</strong><span>{c.last.replace(/\*/g, "")}</span></button>
            <button className="icon" aria-label={`Delete ${c.title}`} title="Delete" onClick={() => remove(c.id)}>🗑</button>
          </div>)}
          {moreChats && <button className="secondary older" onClick={() => loadChats(chats.at(-1)!.at)}>Show older chats</button>}
          {!chats.length && <p className="muted pad">Your chats will be saved here.</p>}
        </nav>
        <footer>{admin && <a href="#dashboard">📊 Dashboard</a>}<button onClick={onLeave}>Log out</button></footer>
      </aside>

      <main className="chat">
        <header className="bar">
          <button className="icon menu" onClick={() => setShowList(true)} aria-label="Show chats">←</button>
          <img src="/icon.svg" alt="" width={40} />
          <div><strong>Alumnx AI Labs Assistant</strong><span aria-live="polite">{live ? live.status || "typing…" : "online"}</span></div>
          {usage && <UsageLine usage={usage} label="This chat" />}
        </header>

        <section className="messages">
          {more && <button className="secondary older" onClick={older}>Show older messages</button>}
          {!messages.length && !live && <div className="welcome">
            <p>👋 Ask me about Alumnx courses, or upload a resume with 📎 to find jobs.</p>
            <div className="chips">{config.questions.map((q) =>
              <button key={q} className="chip ask" onClick={() => send(q)}>{q}</button>)}
              <button className="chip ask" onClick={() => picker.current?.click()}>📎 Find jobs with my resume</button></div>
          </div>}

          {messages.map((m) => {
            const date = day(m.created_at);
            const divider = date !== lastDay && <div className="day">{date}</div>;
            lastDay = date;
            return <div key={m.id} className="item">{divider}
              <div className={`bubble ${m.role}`}>
                <Rich text={m.content} />
                {m.payload?.jobs && <JobCards data={m.payload.jobs} onWhatIf={(s) => send(`What if I learn ${s}?`)} />}
                {m.payload?.resume && <ResumeCard id={m.id} data={m.payload.resume} confirmed={!!m.payload.confirmed} removed={m.payload.removed ?? []}
                  active={m.id === newestResume} onDeleted={() => openChat(open!)} onConfirmed={(resume) => {
                    setMessages((all) => all.map((x) => (x.id === m.id ? { ...x, payload: { ...x.payload, resume, confirmed: true } } : x)));
                    void send("Find jobs that fit my resume");
                  }} />}
                <time>{clock(m.created_at)}{m.role === "user" && <span className="ticks"> ✓✓</span>}</time>
              </div>
              {m.role === "assistant" && <div className="under">
                <Feedback message={m} onRated={(rating) =>
                  setMessages((all) => all.map((x) => (x.id === m.id ? { ...x, rating } : x)))} />
                {m.usage && <UsageLine usage={m.usage} label="This reply" />}</div>}
            </div>;
          })}

          {live && <div className="bubble assistant">{live.text ? <Rich text={live.text} />
            : <span className="dots" aria-label={live.status}><i /><i /><i /></span>}</div>}
          {error && <div className="notice" role="alert">{error.text}
            {error.retry && <button onClick={() => turn((id) => `/api/conversations/${id}/retry`, {})}>Try again</button>}</div>}
          <div ref={bottom} />
        </section>

        <form className="composer" onSubmit={(e) => { e.preventDefault(); void send(draft); }}>
          <button type="button" className="icon" aria-label="Upload resume" title="Upload resume (PDF or Word)"
            onClick={() => picker.current?.click()}>📎</button>
          <input ref={picker} type="file" hidden accept=".pdf,.docx,.doc"
            onChange={(e) => { setFile(e.target.files?.[0] ?? null); e.target.value = ""; }} />
          <textarea rows={1} placeholder="Type a message" value={draft} maxLength={1500} aria-label="Message"
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void send(draft); } }} />
          <button className="send" aria-label="Send" disabled={!draft.trim()}>➤</button>
        </form>
      </main>

      {file && <UploadCheck file={file} madeUpOnly={config.made_up_resumes_only}
        onCancel={() => setFile(null)} onOk={() => upload(file)} />}
    </div>
  );
}

function UploadCheck({ file, madeUpOnly, onCancel, onOk }:
  { file: File; madeUpOnly: boolean; onCancel: () => void; onOk: () => void }) {
  const [ticked, setTicked] = useState(!madeUpOnly);
  return <div className="modal" role="dialog" aria-modal="true" aria-label="Upload resume"><div>
    <h2>Upload {file.name}?</h2>
    <p>The file is read once and never saved. Names, phone numbers and emails that are found are removed before the AI reads it.</p>
    {madeUpOnly && <label className="tick"><input type="checkbox" checked={ticked}
      onChange={(e) => setTicked(e.target.checked)} />This is a made-up resume. This demo runs on a free AI plan, so real
      resumes should not be used.</label>}
    <div className="row"><button className="secondary" onClick={onCancel}>Cancel</button>
      <button className="primary" disabled={!ticked} onClick={onOk}>Upload</button></div>
  </div></div>;
}
