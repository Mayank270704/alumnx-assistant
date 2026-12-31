import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import type { Config, StreamEvent } from "./types";

const BASE = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");
let supabase: SupabaseClient | null = null;
let localToken = sessionStorage.getItem("local_token") ?? "";

export class ApiError extends Error {
  constructor(message: string, public status: number, public reason = "") { super(message); }
}

export async function loadConfig(): Promise<Config> {
  const config: Config = await (await fetch(`${BASE}/api/config`)).json();
  if (config.supabase_url) supabase = createClient(config.supabase_url, config.supabase_key);
  return config;
}

async function token(): Promise<string> {
  if (localToken) return localToken;
  return (await supabase?.auth.getSession())?.data.session?.access_token ?? "";
}

async function request(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Bearer ${await token()}`);
  if (typeof init.body === "string") headers.set("Content-Type", "application/json");
  let reply: Response;
  try {
    reply = await fetch(BASE + path, { ...init, headers });
  } catch {
    throw new ApiError("I cannot reach the server. Please check your internet and try again.", 0);
  }
  if (!reply.ok) {
    const body = await reply.json().catch(() => ({}));
    const detail = typeof body.detail === "string" ? body.detail : "Something went wrong. Please try again.";
    throw new ApiError(detail, reply.status, body.reason);
  }
  return reply;
}

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) init.body = JSON.stringify(body);
  return (await request(path, init)).json();
}

/** Send a message and read the reply while it is being written. */
export async function stream(path: string, body: unknown, on: (e: StreamEvent) => void): Promise<void> {
  const reply = await request(path, { method: "POST", body: JSON.stringify(body) });
  const reader = reply.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return;
    buffer += value;
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop()!;
    for (const block of blocks) if (block.startsWith("data: ")) on(JSON.parse(block.slice(6)));
  }
}

export const login = {
  async signedIn(): Promise<boolean> { return Boolean(await token()); },
  async google() {
    const { error } = await supabase!.auth.signInWithOAuth({
      provider: "google", options: { redirectTo: location.origin },
    });
    if (error) throw new Error(error.message);
  },
  async password(email: string, password: string) {
    const { error } = await supabase!.auth.signInWithPassword({ email, password });
    if (error) throw new Error("The email or password is not right.");
  },
  async local(email: string) {
    localToken = (await call<{ token: string }>("POST", "/api/local-login", { email })).token;
    sessionStorage.setItem("local_token", localToken);
  },
  async out() {
    localToken = "";
    sessionStorage.removeItem("local_token");
    await supabase?.auth.signOut();
  },
};
