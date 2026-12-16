/** Checks the scan doctor's words (docs/AI_PLAN.md 3.1, `npm test`). */
import type { Doctor } from "../api/assist.ts";
import { askLabel, factsOf, readiness, receiver, sendsLine, sourceLine } from "./doctor.ts";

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
check(readiness("claude", "stored", "claude-opus-5-5", false)!.includes("documentation says how"), "Claude needs the package");
check(readiness("claude", "stored", "claude-opus-5-5", false, true)!.includes("Choose a local model"), "the packaged app: no dead end");
check(sourceLine(base).includes("can be wrong"), "only the numbers were checked");
check(receiver("local", "http://127.0.0.1:11434/v1") === null && receiver("local", "http://localhost:1234/v1") === null && receiver("local", "http://[::1]:1/v1") === null, "on this PC");
check(receiver("local", "http://192.168.1.9:8080/v1") === "the model at 192.168.1.9:8080", "another machine is named");
check(receiver("local", "http://127.0.0.1.example.com/v1") !== null && receiver("local", "nonsense") !== null, "never called local by mistake");
check(sendsLine("off", "", true) === null, "off sends nothing");
check(sendsLine("claude", "https://api.anthropic.com", true)!.includes("to Anthropic.") && sendsLine("openai", "", true)!.includes("to OpenAI."), "who receives it");
check(!/encrypted/.test(sendsLine("claude", "", true)! + sendsLine("openai", "", true)!), "Claude and ChatGPT: always https");
// a local model: this PC, another computer over http with and without a key, and https
check(sendsLine("local", "http://127.0.0.1:11434/v1", true) === "The model runs on this PC: nothing is sent anywhere else.", "this PC");
const withKey = sendsLine("local", "http://192.168.1.9:8080/v1", true)!;
const noKey = sendsLine("local", "http://192.168.1.9:8080/v1", false)!;
check(withKey.includes("not encrypted") && withKey.includes("your key, which goes along"), "http elsewhere with a key");
check(noKey.includes("not encrypted") && !noKey.includes("key"), "http elsewhere without a key");
check(!/encrypted|key/.test(sendsLine("local", "https://models.example.com/v1", true)!), "https elsewhere");
check(readiness("claude", null, "claude-opus-5-5", true) === "Enter an API key below.", "Claude needs a key");
check(readiness("local", null, " ", true)!.includes("model's name"), "local needs a model");
check(readiness("local", null, "qwen3:8b", true) === null, "local ready without a key");
check(readiness("openai", "env", "some-model", true) === null, "openai ready with a key from the environment");

console.log(`doctor.test: ${checks} checks passed`);
