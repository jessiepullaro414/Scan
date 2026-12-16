/** Checks the scan doctor's words (docs/AI_PLAN.md 3.1, `npm test`). */
import type { Doctor } from "../api/assist.ts";
import { askLabel, factsOf, readiness, sourceLine } from "./doctor.ts";

let checks = 0;
function check(ok: boolean, what: string): void {
  checks++;
  if (!ok) throw new Error(`doctor.test: ${what}`);
}

const facts = [
  { id: "a", label: "A", value: "1 mm" },
  { id: "b", label: "B", value: "2 mm" },
];
check(factsOf({ text: "t", facts: ["b", "x", "a"] }, facts).map((f) => f.id).join() === "b,a", "cited facts in order, unknown left out");

const base: Doctor = {
  version: 1, source: "model", provider: "claude", model: "claude-opus-5-5", facts, points: [], next_time: null,
  dropped: [], error: null, ms: 10, made: "",
};
check(sourceLine(base).startsWith("Written by Claude (claude-opus-5-5)."), "who wrote it");
check(sourceLine({ ...base, dropped: [{ text: "x", why: null }] }).includes("1 sentence was left out"), "one dropped");
check(sourceLine({ ...base, dropped: [{ text: "x", why: null }, { text: "y", why: null }] }).includes("2 sentences were"), "two dropped");
check(sourceLine({ ...base, source: "findings", provider: "off" }).includes("Turn on an assistant"), "off: the findings");
check(sourceLine({ ...base, source: "findings" }).includes("could not be used"), "the model failed: the findings");

check(askLabel("off", false) === "Show the findings" && askLabel("local", false) === "Ask Local model", "ask labels");
check(askLabel("claude", true) === "Ask again", "ask again");

check(readiness("off", null, "", false) === null, "off is ready");
check(readiness("claude", "stored", "claude-opus-5-5", false)!.includes("pip install anthropic"), "Claude needs the package");
check(readiness("claude", null, "claude-opus-5-5", true) === "Enter an API key below.", "Claude needs a key");
check(readiness("local", null, " ", true)!.includes("ollama list"), "local needs a model");
check(readiness("local", null, "qwen3:8b", true) === null, "local ready without a key");
check(readiness("openai", "env", "some-model", true) === null, "openai ready with a key from the environment");

console.log(`doctor.test: ${checks} checks passed`);
