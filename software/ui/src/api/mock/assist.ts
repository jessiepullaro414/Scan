/**
 * The demo's assistant (docs/AI_PLAN.md; `ohs/server/assisting.py`): settings and keys kept in memory, a test that
 * answers at once, and a scan doctor with sample words. Off by default, as in the engine; off, the doctor shows the
 * app's own findings.
 */
import type { AssistProvider, AssistState, Doctor, DoctorFact } from "../assist";
import { HttpError, json, nowIso } from "./host";

const PROVIDERS: AssistState["providers"] = [
  { id: "off", label: "Off", base_url: "", model: "" },
  { id: "local", label: "A local model (Ollama, LM Studio)", base_url: "http://127.0.0.1:11434/v1", model: "" },
  { id: "claude", label: "Claude (Anthropic)", base_url: "https://api.anthropic.com", model: "claude-opus-5-5" },
  { id: "openai", label: "ChatGPT (OpenAI)", base_url: "https://api.openai.com/v1", model: "" },
];

const FACTS: DoctorFact[] = [
  { id: "length", label: "Scan length", value: "62 s (3720 frame pairs recorded at 60 per second)" },
  { id: "path_jump", label: "Largest jump in the camera path", value: "11 mm within 0.8 s near frame 2210 (a hand moves at most 4 mm in that time)" },
  { id: "laser_points_horizontal", label: "Laser line horizontal: points", value: "40211 used, 3120 thrown out by the depth check" },
  { id: "surface_noise", label: "Estimated noise of the finished surface", value: "median 0.21 mm, 95 % of it under 0.62 mm; 71.4 % of the surface within 0.3 mm" },
  { id: "straighten", label: "Straighten (closing loops)", value: "3 loops closed of 9 candidates; the path was corrected by up to 0.8 mm" },
];

export class MockAssist {
  private s = { provider: "off" as AssistProvider, base_url: "", model: "", timeout_s: 300 };
  private keys: AssistState["keys"] = { claude: null, openai: null, local: null };
  private saved = new Map<string, Doctor>();

  state(): AssistState {
    const def = PROVIDERS.find((p) => p.id === this.s.provider)!;
    const own = this.s.provider === "local" ? this.s.base_url : ""; // the others' addresses are fixed
    return {
      settings: { ...this.s, url_used: this.s.provider === "off" ? "" : own || def.base_url, model_used: this.s.model || def.model },
      providers: PROVIDERS,
      keys: { ...this.keys },
      key_env: { claude: "OHS_CLAUDE_KEY", openai: "OHS_OPENAI_KEY", local: "OHS_LOCAL_KEY" },
      can_store_keys: true,
      anthropic_installed: true,
      packaged: false,
    };
  }

  /** `/api/assist...`; null when the path is not the assistant's. */
  route(method: string, seg: string[], body: Record<string, unknown>): Response | null {
    if (seg[0] !== "assist") return null;
    if (method === "GET" && seg.length === 1) return json(200, this.state());
    if (method === "POST" && seg.length === 1) {
      const p = String(body.provider ?? "off");
      if (!PROVIDERS.some((x) => x.id === p)) throw new HttpError(422, "There is no such assistant.", "Choose one from the list.");
      this.s = { provider: p as AssistProvider, base_url: String(body.base_url ?? ""), model: String(body.model ?? ""), timeout_s: Math.min(600, Math.max(5, Number(body.timeout_s ?? 300))) };
      return json(200, this.state());
    }
    if (seg[1] === "key") {
      const p = (method === "DELETE" ? seg[2] : String(body.provider)) as "claude" | "openai" | "local";
      if (!(p in this.keys)) throw new HttpError(422, "No key is kept for that");
      this.keys[p] = method === "DELETE" ? null : "stored";
      return json(200, this.state());
    }
    if (seg[1] === "test" && method === "POST") {
      if (this.s.provider === "off") throw new HttpError(409, "The assistant is off", "Choose one in Settings, under Assistant");
      return json(200, { ok: true, provider: this.s.provider, model: this.state().settings.model_used || "demo", ms: 640, reply: "ready" });
    }
    return null;
  }

  doctor(method: string, key: string): Response {
    if (method === "GET") {
      const d = this.saved.get(key);
      return json(200, { doctor: d && d.provider === this.s.provider ? d : null, assistant: this.s.provider, address: this.state().settings.url_used, has_key: this.s.provider !== "off" && !!this.keys[this.s.provider] });
    }
    const on = this.s.provider !== "off";
    const d: Doctor = {
      version: 1,
      source: on ? "model" : "findings",
      provider: this.s.provider,
      model: on ? this.state().settings.model_used || "demo" : null,
      facts: FACTS,
      points: on
        ? [
            { text: "Tracking slipped once: the camera path jumped 11 mm near frame 2210, so that part of the model may be doubled.", facts: ["path_jump"] },
            { text: "The surface came out clean, with a median noise of 0.21 mm.", facts: ["surface_noise"] },
          ]
        : [{ text: `${FACTS[1].label}: ${FACTS[1].value}`, facts: ["path_jump"] }],
      next_time: on ? { text: "Move more slowly where the part turns a corner, and keep it in view.", facts: ["path_jump"] } : null,
      also: [],
      dropped: [],
      error: null,
      ms: on ? 2400 : null,
      made: nowIso(),
    };
    this.saved.set(key, d);
    return json(200, { doctor: d, assistant: this.s.provider, address: this.state().settings.url_used, has_key: this.s.provider !== "off" && !!this.keys[this.s.provider] });
  }
}
