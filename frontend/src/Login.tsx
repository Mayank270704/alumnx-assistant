import { type FormEvent, useEffect, useRef, useState } from "react";
import { call, login } from "./api";
import type { Config } from "./types";

export function Login({ config, onDone }: { config: Config; onDone: () => void }) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try { await action(); onDone(); }
    catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void run(() => (config.local_login ? login.local(email) : login.password(email, password)));
  }

  return (
    <main className="center login">
      <img src="/icon.svg" alt="" width={64} />
      <h1>Alumnx AI Labs Assistant</h1>
      <p>Ask about courses, or upload a resume and find jobs that fit.</p>
      {!config.local_login && <>
        <button className="primary" disabled={busy} onClick={() => run(login.google)}>Continue with Google</button>
        <div className="or">or use a test login</div>
        <p className="or">Evaluating this project? Please use the test login you were given, not Google. It opens the full view.</p>
      </>}
      <form onSubmit={submit}>
        <label>Email<input type="email" required value={email} autoComplete="username"
          onChange={(e) => setEmail(e.target.value)} /></label>
        {!config.local_login && <label>Password<input type="password" required value={password}
          autoComplete="current-password" onChange={(e) => setPassword(e.target.value)} /></label>}
        <button className="secondary" disabled={busy}>Log in</button>
      </form>
      {error && <p className="error" role="alert">{error}</p>}
      <p className="or">By logging in, you agree to the <a href="/privacy.html">privacy policy</a>.</p>
    </main>
  );
}

interface Turnstile { render(el: HTMLElement, o: { sitekey: string; callback: (t: string) => void }): void }

/** Cloudflare Turnstile. The server checks the result, so a bot cannot skip this page. */
export function HumanCheck({ siteKey, onDone }: { siteKey: string; onDone: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const script = document.createElement("script");
    script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    script.onload = () => (window as unknown as { turnstile: Turnstile }).turnstile.render(box.current!, {
      sitekey: siteKey,
      callback: (token) => call("POST", "/api/human", { token }).then(onDone, (e: Error) => setError(e.message)),
    });
    document.head.append(script);
    return () => script.remove();
  }, []);
  return <main className="center"><h1>One quick check</h1>
    <p>This keeps bots away from the assistant.</p><div ref={box} />
    {error && <p className="error" role="alert">{error}</p>}</main>;
}
