/** Words for the assistant and the scan doctor (docs/AI_PLAN.md 3.1), kept apart from the components for tests. */
import type { AssistProvider, Doctor, DoctorFact, DoctorPoint } from "../api/assist.ts";

export const PROVIDER_SHORT: Record<AssistProvider, string> = {
  off: "Off",
  local: "Local model",
  claude: "Claude",
  openai: "ChatGPT",
};

/** The facts a point cites, in its order; an id the list does not hold is left out. */
export function factsOf(point: DoctorPoint, facts: readonly DoctorFact[]): DoctorFact[] {
  const by = new Map(facts.map((f) => [f.id, f]));
  return point.facts.map((id) => by.get(id)).filter((f): f is DoctorFact => !!f);
}

/** Who wrote the points, in one line under them. */
export function sourceLine(d: Doctor): string {
  if (d.source === "findings") {
    if (d.provider === "off") return "The app's own findings. Turn on an assistant in Settings for a plain explanation.";
    return "The app's own findings: the assistant's answer could not be used.";
  }
  const who = d.model ? `${PROVIDER_SHORT[d.provider]} (${d.model})` : PROVIDER_SHORT[d.provider];
  const dropped = d.dropped.length
    ? ` ${d.dropped.length} ${d.dropped.length === 1 ? "sentence was" : "sentences were"} left out because ${d.dropped.length === 1 ? "its" : "their"} numbers did not match the scan.`
    : "";
  return `Written by ${who}. Every number in it was checked against the scan's report.${dropped}`;
}

/** What the "Ask" button says. */
export function askLabel(provider: AssistProvider, has: boolean): string {
  if (provider === "off") return has ? "Read the findings again" : "Show the findings";
  return has ? "Ask again" : `Ask ${PROVIDER_SHORT[provider]}`;
}

/** Whether the chosen provider can answer: a key where one is needed, a model where none is set by default. */
export function readiness(
  provider: AssistProvider,
  key: "env" | "stored" | null,
  model: string,
  anthropicInstalled: boolean,
): string | null {
  if (provider === "off") return null;
  if (provider === "claude" && !anthropicInstalled)
    return "Claude needs the anthropic package in Studio's Python: run `pip install anthropic`, then restart Studio.";
  if ((provider === "claude" || provider === "openai") && !key) return "Enter an API key below.";
  if (!model.trim()) return provider === "local" ? "Enter the model's name (for Ollama, one from `ollama list`)." : "Enter a model name.";
  return null;
}
