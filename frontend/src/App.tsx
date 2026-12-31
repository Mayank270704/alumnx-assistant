import { lazy, Suspense, useEffect, useState } from "react";
import { call, loadConfig, login } from "./api";
import Chat from "./Chat";
import { HumanCheck, Login } from "./Login";
import type { Config } from "./types";

const Dashboard = lazy(() => import("./Dashboard"));

interface Me { admin: boolean; human: boolean }

export default function App() {
  const [config, setConfig] = useState<Config | null>(null);
  const [me, setMe] = useState<Me | null>(null);
  const [state, setState] = useState<"loading" | "waking" | "login" | "ready">("loading");
  const [page, setPage] = useState(location.hash === "#dashboard" ? "dashboard" : "chat");

  async function start() {
    // The free server may be asleep; it wakes in under a minute, so keep trying.
    const slow = setTimeout(() => setState("waking"), 2500);
    for (;;) {
      try { setConfig(await loadConfig()); break; }
      catch { await new Promise((r) => setTimeout(r, 3000)); }
    }
    clearTimeout(slow);
    await enter();
  }

  async function enter() {
    if (!(await login.signedIn())) return setState("login");
    try {
      setMe(await call<Me>("GET", "/api/me"));
      setState("ready");
    } catch {
      setState("login");
    }
  }

  useEffect(() => { void start(); }, []);
  useEffect(() => {
    const change = () => setPage(location.hash === "#dashboard" ? "dashboard" : "chat");
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);

  async function leave() {
    await login.out();
    setMe(null);
    location.hash = "";
    setState("login");
  }

  if (state === "loading" || state === "waking")
    return <div className="center"><div className="spinner" />
      {state === "waking" && <p>The free server is waking up. This can take up to a minute.</p>}</div>;
  if (state === "login" || !me) return <Login config={config!} onDone={enter} />;
  if (!me.human)
    return <HumanCheck siteKey={config!.turnstile_site_key} onDone={() => setMe({ ...me, human: true })} />;
  if (page === "dashboard" && me.admin)
    return <Suspense fallback={<div className="center"><div className="spinner" /></div>}><Dashboard /></Suspense>;
  return <Chat config={config!} admin={me.admin} onLeave={leave} />;
}
