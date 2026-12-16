/**
 * Settings, "Assistant" (docs/AI_PLAN.md section 2): off, a local model, Claude or ChatGPT; the address and model;
 * the API key (kept by the engine with Windows' data protection and never shown again); and a test.
 */
import { BotMessageSquare, KeyRound, PlugZap } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { assistApi, type AssistProvider, type AssistState, type AssistTest } from "../api/assist";
import { describeError } from "../api/http";
import { readiness, sendsLine } from "../lib/doctor";
import { Button } from "./ui/Button";
import { Skeleton } from "./ui/Feedback";
import { Field, Select, TextInput } from "./ui/Form";
import { Callout, Section } from "./ui/Layout";

type Err = { detail: string; hint: string | null };

export function AssistSection() {
  const ids = { provider: useId(), url: useId(), model: useId(), wait: useId(), key: useId() };
  const [state, setState] = useState<AssistState | null>(null);
  const [form, setForm] = useState({ provider: "off" as AssistProvider, base_url: "", model: "", timeout_s: 300 });
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState<"save" | "key" | "test" | null>(null);
  const [error, setError] = useState<Err | null>(null);
  const [test, setTest] = useState<AssistTest | null>(null);

  const take = (s: AssistState) => {
    setState(s);
    const v = s.settings;
    setForm({ provider: v.provider, base_url: v.base_url, model: v.model, timeout_s: v.timeout_s });
  };

  useEffect(() => {
    assistApi.state().then(take, (e) => setError(describeError(e)));
  }, []);

  const run = async (what: "save" | "key" | "test", fn: () => Promise<void>) => {
    setBusy(what);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError(describeError(e));
    } finally {
      setBusy(null);
    }
  };

  if (!state) {
    return (
      <Section title="Assistant" icon={BotMessageSquare}>
        {error ? <Callout tone="danger" title={error.detail}>{error.hint}</Callout> : <Skeleton className="h-16 w-full" />}
      </Section>
    );
  }

  const p = form.provider;
  const def = state.providers.find((x) => x.id === p);
  const saved = state.settings;
  const changed = p !== saved.provider || form.base_url !== saved.base_url || form.model !== saved.model || form.timeout_s !== saved.timeout_s;
  const keyFor = p === "claude" || p === "openai" ? p : null;
  const keySource = keyFor ? state.keys[keyFor] : null;
  const notReady = readiness(saved.provider, saved.provider === "claude" || saved.provider === "openai" ? state.keys[saved.provider] : null, saved.model_used, state.anthropic_installed, state.packaged);
  const sends = sendsLine(p, p === "local" ? form.base_url || def?.base_url || "" : "", p !== "off" && !!state.keys[p]);

  return (
    <Section
      title="Assistant"
      icon={BotMessageSquare}
      description="Explains a scan's report in plain words. It never changes a measurement."
    >
      <div className="space-y-3">
        <Field label="Assistant" htmlFor={ids.provider}>
          <Select id={ids.provider} value={p} onChange={(e) => {
              // one assistant's address and model are never carried over to another
              const to = e.target.value as AssistProvider;
              const back = to === saved.provider;
              setForm({ ...form, provider: to, base_url: back ? saved.base_url : "", model: back ? saved.model : "" });
              setKey("");
            }}
          >
            {state.providers.map((x) => (
              <option key={x.id} value={x.id}>
                {x.label}
              </option>
            ))}
          </Select>
        </Field>

        {p !== "off" ? (
          <>
            {p === "local" ? (
              <Field label="Address" htmlFor={ids.url} help="Empty uses Ollama on this PC. LM Studio's is usually http://127.0.0.1:1234/v1. A model on another computer: that computer's address, ending in /v1.">
                <TextInput id={ids.url} mono value={form.base_url} placeholder={def?.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
              </Field>
            ) : null}
            <Field
              label="Model"
              htmlFor={ids.model}
              help={p === "local" ? "The name your model program shows, such as qwen3:8b." : p === "openai" ? "A model name from OpenAI's model list." : "Empty uses Claude Opus 5.5."}
            >
              <TextInput id={ids.model} mono value={form.model} placeholder={def?.model || "model name"} onChange={(e) => setForm({ ...form, model: e.target.value })} />
            </Field>
            <Field label="Longest wait, in seconds" htmlFor={ids.wait} help="From 5 to 600. A large local model can take a minute or two for one answer.">
              <TextInput
                id={ids.wait}
                type="number"
                min={5}
                max={600}
                value={form.timeout_s || ""}
                onChange={(e) => setForm({ ...form, timeout_s: Number(e.target.value) })}
              />
            </Field>
          </>
        ) : null}

        <div className="flex flex-wrap items-center gap-2">
          <Button size="sm" variant="primary" disabled={!changed} loading={busy === "save"} onClick={() => void run("save", async () => take(await assistApi.save(form)))}>
            Save
          </Button>
          {saved.provider !== "off" && !changed ? (
            <Button
              size="sm"
              icon={PlugZap}
              loading={busy === "test"}
              onClick={() =>
                void run("test", async () => {
                  setTest(null);
                  setTest(await assistApi.test());
                })
              }
            >
              Test
            </Button>
          ) : null}
          {test && !changed ? (
            <span className="text-xs text-ok">
              {test.model} answered in {(test.ms / 1000).toFixed(1)} s.
            </span>
          ) : null}
        </div>

        {keyFor && !changed ? (
          <Field
            label={`${keyFor === "claude" ? "Anthropic" : "OpenAI"} API key`}
            htmlFor={ids.key}
            help={
              keySource === "env"
                ? `Taken from the ${state.key_env[keyFor]} environment variable.`
                : keySource === "stored"
                  ? "A key is stored on this computer, protected by Windows. It is never shown again."
                  : state.can_store_keys
                    ? "Kept on this computer, protected by Windows, and sent only to " + (keyFor === "claude" ? "Anthropic." : "OpenAI.")
                    : `This computer can't keep a key safely: set the ${state.key_env[keyFor]} environment variable instead.`
            }
          >
            {keySource !== "env" && state.can_store_keys ? (
              <div className="flex gap-2">
                <TextInput
                  id={ids.key}
                  type="password"
                  autoComplete="off"
                  mono
                  className="flex-1"
                  value={key}
                  placeholder={keySource === "stored" ? "Enter a new key to replace it" : "Paste the key"}
                  onChange={(e) => setKey(e.target.value)}
                />
                <Button
                  size="md"
                  icon={KeyRound}
                  disabled={!key.trim()}
                  loading={busy === "key"}
                  onClick={() =>
                    void run("key", async () => {
                      take(await assistApi.setKey(keyFor, key));
                      setKey("");
                    })
                  }
                >
                  Keep
                </Button>
                {keySource === "stored" ? (
                  <Button size="md" variant="danger-ghost" loading={busy === "key"} onClick={() => void run("key", async () => take(await assistApi.clearKey(keyFor)))}>
                    Remove
                  </Button>
                ) : null}
              </div>
            ) : null}
          </Field>
        ) : null}

        {notReady && !changed ? <Callout tone="warn" title={notReady} /> : null}
        {error ? (
          <Callout tone="danger" title={error.detail}>
            {error.hint}
          </Callout>
        ) : null}

        <p className="text-[11.5px] leading-4 text-subtle">
          {sends ?? "Nothing is sent while the assistant is off."}
          {p === "claude" || p === "openai" ? " Paid per use, with your own key." : ""}
        </p>
      </div>
    </Section>
  );
}
