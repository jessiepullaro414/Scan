/**
 * "What happened in this scan?" (docs/AI_PLAN.md 3.1): the scan doctor's points, each with the numbers it came from,
 * and the calibration step to redo where a point names one. The assistant only rewords: a point whose numbers are not
 * the scan's own is left out by the engine (`ohs/assist/doctor.py`), and with the assistant off the app's own findings
 * are shown.
 */
import { ChevronDown, MessageCircleQuestionMark, RefreshCw } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { assistApi, type Doctor, type DoctorPoint, type AssistProvider } from "../api/assist";
import { describeError } from "../api/http";
import { STEP_BUTTON } from "../lib/calibHealth";
import { askLabel, factsOf, sendsLine, sourceLine } from "../lib/doctor";
import { navigate, paths } from "../lib/router";
import { cn } from "../lib/util";
import { Panel } from "../pages/process/bits";
import { Button } from "./ui/Button";
import { Callout } from "./ui/Layout";

function Point({ p, doctor, n }: { p: DoctorPoint; doctor: Doctor; n: number | null }) {
  const [open, setOpen] = useState(false);
  const facts = factsOf(p, doctor.facts);
  return (
    <li className="space-y-1.5">
      <div className="flex gap-2 text-sm leading-5 text-fg">
        {n !== null ? <span className="font-mono text-xs leading-5 text-subtle tnum">{n}.</span> : null}
        <span className="min-w-0 flex-1">{p.text}</span>
      </div>
      <div className={cn("flex flex-wrap items-center gap-2", n !== null && "pl-5")}>
        {facts.length ? (
          <button
            type="button"
            className="inline-flex items-center gap-1 text-[11.5px] text-subtle hover:text-fg"
            aria-expanded={open}
            onClick={() => setOpen((o) => !o)}
          >
            <ChevronDown size={12} className={cn("transition-transform", open && "rotate-180")} aria-hidden />
            {open ? "Hide the numbers" : "From the scan's numbers"}
          </button>
        ) : null}
        {p.action ? (
          <Button size="xs" variant="secondary" title={p.action.text ?? undefined} onClick={() => navigate(paths.setup(p.action!.step))}>
            {STEP_BUTTON[p.action.step] ?? "Open Setup"}
          </Button>
        ) : null}
      </div>
      {open ? (
        <dl className={cn("space-y-1 rounded-md border border-line bg-surface-2/60 px-2.5 py-2", n !== null && "ml-5")}>
          {facts.map((f) => (
            <div key={f.id}>
              <dt className="text-[11px] text-subtle">{f.label}</dt>
              <dd className="font-mono text-[11.5px] leading-4 text-fg">{f.value}</dd>
            </div>
          ))}
        </dl>
      ) : null}
    </li>
  );
}

export function ScanDoctorPanel({ pid, sid, ready }: { pid: string; sid: string; ready: boolean }) {
  const [doctor, setDoctor] = useState<Doctor | null>(null);
  const [provider, setProvider] = useState<AssistProvider>("off");
  const [address, setAddress] = useState("");
  const [hasKey, setHasKey] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ detail: string; hint: string | null } | null>(null);

  // an answer can take minutes: one that arrives after another scan was opened is not shown on that scan
  const shown = useRef("");

  useEffect(() => {
    let live = true;
    shown.current = `${pid}/${sid}`;
    setDoctor(null);
    setError(null);
    setBusy(false);
    if (!ready) return;
    assistApi
      .doctor(pid, sid)
      .then((r) => {
        if (!live) return;
        setDoctor(r.doctor);
        setProvider(r.assistant);
        setAddress(r.address);
        setHasKey(r.has_key);
      })
      .catch(() => undefined); // nothing saved yet, or no mesh: the button below says what to do
    return () => {
      live = false;
      shown.current = "";
    };
  }, [pid, sid, ready]);

  const ask = async () => {
    const asked = `${pid}/${sid}`;
    setBusy(true);
    setError(null);
    try {
      const r = await assistApi.askDoctor(pid, sid);
      if (shown.current !== asked) return;
      setDoctor(r.doctor);
      setProvider(r.assistant);
      setAddress(r.address);
      setHasKey(r.has_key);
    } catch (e) {
      if (shown.current === asked) setError(describeError(e));
    } finally {
      if (shown.current === asked) setBusy(false);
    }
  };

  if (!ready) return null;
  const many = (doctor?.points.length ?? 0) > 1;
  const sends = sendsLine(provider, address, hasKey);
  return (
    <Panel
      title="What happened in this scan?"
      icon={MessageCircleQuestionMark}
      aside={
        doctor ? (
          <Button size="xs" variant="ghost" icon={RefreshCw} loading={busy} onClick={() => void ask()}>
            {askLabel(provider, true)}
          </Button>
        ) : null
      }
    >
      {!doctor ? (
        <div className="space-y-2">
          <p className="text-xs leading-5 text-muted">
            {provider === "off"
              ? "The app's own findings about this scan: tracking, the calibration, the lasers and the mesh."
              : "The assistant explains this scan's report in plain words and says what to do next time. Its numbers are checked against the report."}
          </p>
          <Button size="sm" icon={MessageCircleQuestionMark} loading={busy} onClick={() => void ask()}>
            {askLabel(provider, false)}
          </Button>
        </div>
      ) : (
        <div className="space-y-3">
          {doctor.error ? (
            <Callout tone="warn" title={doctor.error.detail}>
              {doctor.error.hint}
            </Callout>
          ) : null}
          {doctor.points.length ? (
            <ol className="space-y-3">
              {doctor.points.map((p, i) => (
                <Point key={i} p={p} doctor={doctor} n={many ? i + 1 : null} />
              ))}
            </ol>
          ) : (
            <p className="text-sm text-fg">Nothing in this scan's report looks wrong.</p>
          )}
          {doctor.also?.length ? (
            <div>
              <div className="text-[11px] font-semibold uppercase tracking-wider text-muted">Also found by the app</div>
              <ul className="mt-1 space-y-3">
                {doctor.also.map((p, i) => (
                  <Point key={i} p={p} doctor={doctor} n={null} />
                ))}
              </ul>
            </div>
          ) : null}
          {doctor.next_time ? (
            <div className="rounded-md border border-accent-line/60 bg-accent-soft px-3 py-2">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-accent">Next time</div>
              <ul className="mt-1">
                <Point p={doctor.next_time} doctor={doctor} n={null} />
              </ul>
            </div>
          ) : null}
          <p className="text-[11px] leading-4 text-subtle">{sourceLine(doctor)}</p>
        </div>
      )}
      {sends ? <p className="mt-2 text-[11px] leading-4 text-subtle">{sends}</p> : null}
      {busy && provider !== "off" ? (
        <p className="mt-2 text-xs leading-5 text-muted" role="status">
          {provider === "local"
            ? "Reading the report… a local model can take a minute or two."
            : "Reading the report…"}
        </p>
      ) : null}
      {error ? (
        <Callout tone="danger" className="mt-3" title={error.detail}>
          {error.hint}
        </Callout>
      ) : null}
    </Panel>
  );
}
