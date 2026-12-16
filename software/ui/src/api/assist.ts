/**
 * The assistant (docs/AI_PLAN.md; `ohs/server/assisting.py`): its settings, its keys (never read back), a test, and
 * the scan doctor.
 */
import { request } from "./http";

export type AssistProvider = "off" | "local" | "claude" | "openai";

export type AssistSettings = {
  provider: AssistProvider;
  base_url: string;
  model: string;
  timeout_s: number;
  /** what is used when `base_url` / `model` are empty */
  url_used: string;
  model_used: string;
};

export type AssistState = {
  settings: AssistSettings;
  providers: Array<{ id: AssistProvider; label: string; base_url: string; model: string }>;
  /** where each key comes from: an environment variable, the stored file, or none */
  keys: Record<"claude" | "openai" | "local", "env" | "stored" | null>;
  key_env: Record<"claude" | "openai" | "local", string>;
  can_store_keys: boolean;
  /** whether the part Claude needs is there; in the packaged program it cannot be added */
  anthropic_installed: boolean;
  packaged: boolean;
};

export type DoctorFact = { id: string; label: string; value: string; action?: DoctorAction };
export type DoctorAction = { step: "check" | "stereo" | "lasers" | "imu"; text: string | null };
export type DoctorPoint = { text: string; facts: string[]; action?: DoctorAction };

export type Doctor = {
  version: number;
  /** "model": the assistant's words, each point checked against the facts; "findings": the app's own words */
  source: "model" | "findings";
  provider: AssistProvider;
  model: string | null;
  facts: DoctorFact[];
  points: DoctorPoint[];
  next_time: DoctorPoint | null;
  /** the app's own findings that the assistant did not mention (missing in an answer saved before 2026-12-15) */
  also?: DoctorPoint[];
  dropped: Array<{ text: string; why: string | null }>;
  error: { detail: string; hint: string | null } | null;
  ms: number | null;
  made: string;
};

export type DoctorReply = {
  doctor: Doctor | null;
  assistant: AssistProvider;
  /** where a question goes; "" when the assistant is off */
  address: string;
  /** Whether a key goes with it (never the key itself). */
  has_key: boolean;
};

export type AssistTest = { ok: true; provider: AssistProvider; model: string; ms: number; reply: string };

const enc = encodeURIComponent;
const doctorPath = (pid: string, sid: string) => `/api/projects/${enc(pid)}/scans/${enc(sid)}/doctor`;

export const assistApi = {
  state: () => request.get<AssistState>("/api/assist"),
  save: (body: { provider: AssistProvider; base_url: string; model: string; timeout_s: number }) =>
    request.post<AssistState>("/api/assist", body),
  setKey: (provider: "claude" | "openai" | "local", key: string) => request.post<AssistState>("/api/assist/key", { provider, key }),
  clearKey: (provider: "claude" | "openai" | "local") => request.delJson<AssistState>(`/api/assist/key/${enc(provider)}`),
  test: () => request.post<AssistTest>("/api/assist/test"),
  doctor: (pid: string, sid: string) => request.get<DoctorReply>(doctorPath(pid, sid)),
  askDoctor: (pid: string, sid: string) => request.post<DoctorReply>(doctorPath(pid, sid)),
};
