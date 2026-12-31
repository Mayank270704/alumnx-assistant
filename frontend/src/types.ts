export type Rating = "happy" | "neutral" | "not_happy";

export interface Stage { stage: string; calls: number; input: number; output: number; cost: number }
export interface Usage { stages: Stage[]; input: number; output: number; cost: number }

export interface Profile {
  skills: string[]; experience_years: number; experience: string[]; qualifications: string[];
  target_roles: string[]; preferred_locations: string[]; work_mode: string;
}

export interface Match {
  score: number; score_if_learned?: number; learned_covers?: string[];
  parts: { skills: number; experience: number; preferences: number };
  have: string[]; missing: string[]; skills_listed?: boolean; max_years?: number;
  learn: { skill: string; course: string; week: string }[];
}
export interface Job { title: string; company: string; location: string; link: string; match?: Match }
export interface JobResult {
  jobs: Job[]; personal_score: boolean; found: number; unique: number;
  hidden?: { title: string; reason: string }[];
  what_if?: { skills: string[]; better_matches: number };
}

export interface Message {
  id: number; role: "user" | "assistant"; content: string; created_at: string;
  payload?: { jobs?: JobResult; resume?: Profile; removed?: string[]; confirmed?: boolean; sources?: string[]; saved?: boolean } | null;
  usage?: Usage | null; rating?: Rating | null; answered?: boolean;
}
export interface Chat { id: string; title: string; last: string; at: string }

export interface Config {
  supabase_url: string; supabase_key: string; turnstile_site_key: string;
  local_login: boolean; made_up_resumes_only: boolean; questions: string[];
}

export type StreamEvent =
  | { type: "saved" | "done"; message: Message }
  | { type: "text" | "replace" | "status"; text: string }
  | { type: "reset" | "joined" }
  | { type: "error"; text: string; retry: boolean };
