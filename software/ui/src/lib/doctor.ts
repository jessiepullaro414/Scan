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
  return `Written by ${who}. The numbers were checked against the scan's report; the explanation is the model's own and can be wrong.${dropped}`;
}

/** Who receives a question when the model is not on this PC; null when nothing leaves it. */
export function receiver(provider: AssistProvider, address: string): string | null {
  if (provider === "off") return null;
  if (provider === "claude") return "Anthropic";
  if (provider === "openai") return "OpenAI";
  try {
    const u = new URL(address);
    const here = u.hostname === "localhost" || u.hostname === "[::1]" || /^127(\.\d{1,3}){3}$/.test(u.hostname);
    return here ? null : `the model at ${u.host}`;
  } catch {
    return "the model at that address";
  }
}

/**
 * What leaves this PC when the button is pressed, and to whom: said in Settings and beside the button. A model on
 * another computer is often reached over plain http: then the line says that it is not encrypted, and that the key
 * goes along when there is one (`hasKey`).
 */
export function sendsLine(provider: AssistProvider, address: string, hasKey: boolean): string | null {
  if (provider === "off") return null;
  const to = receiver(provider, address);
  if (!to) return "The model runs on this PC: nothing is sent anywhere else.";
  const open = provider === "local" && !/^https:/i.test(address.trim());
  const plain = open ? ` The connection is not encrypted: others on the network could read what is sent${hasKey ? ", and your key, which goes along with it" : ""}.` : "";
  return `Sends the measurements and warnings in the scan's report to ${to}. A warning can contain a scan's name. No pictures, recordings or meshes.${plain}`;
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
  packaged = false,
): string | null {
  if (provider === "off") return null;
  if (provider === "claude" && !anthropicInstalled)
    return packaged
      ? "This version of Studio comes without the part Claude needs. Choose a local model or ChatGPT."
      : "Claude needs an extra part, the anthropic package, in Studio's Python. The AI plan in the documentation says how to add it.";
  if ((provider === "claude" || provider === "openai") && !key) return "Enter an API key below.";
  if (!model.trim()) return provider === "local" ? "Enter the model's name, as your model program shows it." : "Enter a model name.";
  return null;
}
