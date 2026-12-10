/**
 * The Section tool's "Lines and arcs" and "Row of sections" (FEATURE_PLAN.md X2b), in the Sections panel.
 *
 * Lines and arcs: a switch (off by default: the tool then sends exactly the requests it always did); on, the cut is also
 * asked as lines, arcs and circles once the plane settles (useSectionTool.ts), drawn over the profile
 * (SectionProfile.tsx), and here: the counts, the engine's sentence on the detail the fit may smooth over (the most
 * cautious one when the lines differ), and the tolerance (empty: automatic, the value used shown beside it).
 *
 * Row of sections: the plane on screen moved along its normal at a spacing, over the whole part or between two
 * distances; how many cuts that makes is said before anything is sent (from the mesh's box when a distance is left
 * empty, so "about"), with a warning above 100. The answer: the cuts, the planes that missed the part, the points,
 * with lines and arcs on their counts; and the row as one DXF. The words are lib/sectionFit.ts's.
 */
import { CircleHelp, Download, Rows3, TriangleExclamationPoint } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "../../api/http";
import type { SectionRowAnswer, SectionRowRequest } from "../../api/types";
import { Button } from "../../components/ui/Button";
import { Switch, TextInput } from "../../components/ui/Form";
import { Tooltip } from "../../components/ui/Popover";
import { downloadFile, useFetching } from "../../lib/download";
import { fmtInt } from "../../lib/format";
import { countsText, detailText, forCurrent, g, missingText, readMm, ROW_MANY_CUTS, ROW_MAX_CUTS, rowFields, rowPlan, rowPlanText, usedTolerance, withStop } from "../../lib/sectionFit";
import { cn } from "../../lib/util";
import type { SectionTool } from "./useSectionTool";

const HELP = {
  lines:
    "The cut redrawn as straight lines, arcs and circles that hold its points within the tolerance, for a CAD sketch. What is neither stays as the cut is: kept as measured. Small detail may be smoothed over (the sentence below says how small); the downloads always hold the measured cut too, on its own layer.",
  tolerance: "How far the cut's points may lie from a line or arc. Empty: automatic, from the scan's ± along each line. From 0.001 to 10 mm.",
  row: "The plane on screen moved along its normal: a cut every Spacing mm, from and to the distances given (from the plane on screen; empty: the whole part). The row is one DXF, each cut at its own height.",
} as const;
const TOL_MIN = 0.001,
  TOL_MAX = 10;

function Help({ text, label }: { text: string; label: string }) {
  return (
    <Tooltip side="top" content={<div className="max-w-[280px] text-muted">{text}</div>}>
      <button type="button" className="grid h-5 w-5 shrink-0 place-items-center rounded text-subtle hover:text-fg" aria-label={`${label}: ${text}`}>
        <CircleHelp size={13} aria-hidden />
      </button>
    </Tooltip>
  );
}

/** A mm field that may be left empty; the value goes on when it reads as a number (or is emptied). */
function OptMm({ value, onChange, label, placeholder, invalid, onCommit }: { value: string; onChange: (v: string) => void; label: string; placeholder?: string; invalid?: boolean; onCommit?: () => void }) {
  return (
    <div className="relative w-[84px] shrink-0">
      <TextInput
        mono
        inputMode="decimal"
        aria-label={label}
        value={value}
        placeholder={placeholder}
        invalid={invalid}
        onChange={(e) => onChange(e.target.value)}
        onBlur={onCommit}
        onKeyDown={(e) => {
          e.stopPropagation();
          if (e.key === "Enter") onCommit?.();
        }}
        className="pr-8 text-right"
      />
      <span className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 text-[11px] text-subtle">mm</span>
    </div>
  );
}


function Problem({ e }: { e: ApiError }) {
  return (
    <div className="rounded-lg border border-danger/40 bg-danger-soft/40 px-3 py-2 text-[11.5px] leading-4 text-fg" role="alert">
      <div className="flex items-start gap-1.5">
        <TriangleExclamationPoint size={12} className="mt-px shrink-0 text-danger" aria-hidden />
        <span>{withStop(e.detail)}</span>
      </div>
      {e.hint ? <div className="mt-1 pl-[18px] text-subtle">{withStop(e.hint)}</div> : null}
    </div>
  );
}

/** "Lines and arcs": the switch, the counts, the detail the fit may smooth over, the tolerance. */
export function LinesAndArcs({ tool }: { tool: SectionTool }) {
  const [draft, setDraft] = useState(tool.tolerance === null ? "" : String(tool.tolerance));
  const [bad, setBad] = useState(false);
  const fit = tool.fit;
  const detail = fit ? detailText(fit) : null;
  const used = fit ? usedTolerance(fit) : null;
  const commit = () => {
    const v = readMm(draft);
    if (v === null) {
      setBad(false);
      tool.setTolerance(null);
    } else if (Number.isFinite(v) && v >= TOL_MIN && v <= TOL_MAX) {
      setBad(false);
      tool.setTolerance(v);
    } else setBad(true);
  };
  return (
    <div className="space-y-1.5">
      <div className="flex items-start gap-1">
        <div className="min-w-0 flex-1">
          <Switch checked={tool.lines} onChange={tool.setLines} label="Lines and arcs" />
        </div>
        <Help text={HELP.lines} label="Lines and arcs" />
      </div>
      {tool.lines ? (
        <div className="space-y-1.5 rounded-lg border border-line bg-surface-2/60 px-2.5 py-2 text-[11.5px] leading-4">
          {fit ? (
            <div className="text-fg" aria-label="Lines and arcs found">
              {countsText(fit.counts)}
            </div>
          ) : tool.fitRefused ? null /* the refusal is shown above the Keep field; the plain cut stays drawn */ : tool.fitting ? (
            <div className="text-subtle">Fitting lines and arcs…</div>
          ) : !tool.answer ? (
            <div className="text-subtle">Lines and arcs follow once there is a cut.</div>
          ) : null}
          {detail ? (
            <div className="text-muted">
              {detail.differ ? "The lines differ; the one that may smooth the most has tolerance " : "Tolerance "}
              {detail.text}.
            </div>
          ) : null}
          <div className="flex items-center gap-1.5">
            <span className="shrink-0 text-xs text-muted">Tolerance</span>
            <Help text={HELP.tolerance} label="Tolerance" />
            <OptMm
              value={draft}
              onChange={(v) => {
                setDraft(v);
                setBad(false);
              }}
              onCommit={commit}
              label="Tolerance for lines and arcs (empty: automatic)"
              placeholder="auto"
              invalid={bad}
            />
            <span className="min-w-0 text-[11px] text-subtle">{bad ? `From ${TOL_MIN} to ${TOL_MAX} mm, or empty` : tool.tolerance === null ? `Automatic${used ? `: ${used} mm` : ""}` : "As given"}</span>
          </div>
        </div>
      ) : null}
    </div>
  );
}

/** "Row of sections": spacing, from, to; how many cuts; the row asked for, its numbers, its DXF. */
export function SectionRow({ pid, sid, tool, ready }: { pid: string; sid: string; tool: SectionTool; ready: boolean }) {
  const [spacing, setSpacing] = useState("5");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<{ req: SectionRowRequest; a: SectionRowAnswer } | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const fetching = useFetching();

  const fields = rowFields(spacing, from, to);
  const numbersOk = fields.ok;
  const sp = fields.spacing as number,
    first = fields.first,
    last = fields.last;
  const plan = numbersOk ? rowPlan(sp, first, last, tool.rowExtent) : null;
  const req = useMemo<SectionRowRequest | null>(() => {
    if (!tool.rowDef || !numbersOk) return null;
    return {
      ...tool.rowDef,
      spacing_mm: sp,
      ...(first !== null ? { first_mm: first } : {}),
      ...(last !== null ? { last_mm: last } : {}),
      ...(tool.lines ? { fitted: true, ...(tool.tolerance !== null ? { tolerance_mm: tool.tolerance } : {}) } : {}),
    };
  }, [tool.rowDef, numbersOk, sp, first, last, tool.lines, tool.tolerance]);
  const key = req ? JSON.stringify(req) : "";
  const keyNow = useRef(key); // the request the fields describe now: a row asked for another one is dropped when it comes
  keyNow.current = key;
  // anything changed (the plane, the spacing, lines and arcs): the row shown is no longer this one
  useEffect(() => {
    setAnswer((a) => (a && JSON.stringify(a.req) === key ? a : null));
    setError(null);
  }, [key]);

  const ask = async () => {
    if (!req) return;
    setBusy(true);
    setError(null);
    const asked = JSON.stringify(req);
    const out = await forCurrent(asked, () => keyNow.current, () => api.sectionRow(pid, sid, req));
    setBusy(false);
    if (!out) return; // the fields, the plane or the switch changed while it ran: not this row any more
    if ("value" in out) setAnswer({ req, a: out.value });
    else {
      setAnswer(null);
      setError(out.error instanceof ApiError ? out.error : new ApiError(0, String(out.error), null, "section-row"));
    }
  };

  const a = answer?.a ?? null;
  const fileUrl = answer ? api.sectionRowFileUrl(pid, sid, answer.req) : null;
  const fileName = a ? (a.fitted?.filenames.dxf ?? a.filenames.dxf) : "section-row.dxf";
  const whole = first === null && last === null;
  const planLine = !tool.rowDef
    ? "Choose a plane first: the row is cut along it."
    : !numbersOk
      ? [fields.problems.spacing, fields.problems.from, fields.problems.to].filter(Boolean).join(" ")
      : answer
        ? "" // the result below says it
        : plan
          ? rowPlanText(plan, sp, whole)
          : "";

  return (
    <div className="space-y-1.5">
      <div className="flex items-center gap-1">
        <span className="flex-1 text-[11px] font-semibold uppercase tracking-wider text-subtle">Row of sections</span>
        <Help text={HELP.row} label="Row of sections" />
      </div>
      <div className="flex items-center gap-1">
        <span className="w-[52px] shrink-0 text-xs text-muted">Spacing</span>
        <OptMm value={spacing} onChange={setSpacing} label="Spacing between the sections" invalid={!!fields.problems.spacing} />
      </div>
      <div className="flex items-center gap-1">
        <span className="w-[52px] shrink-0 text-xs text-muted">From</span>
        <OptMm value={from} onChange={setFrom} label="First distance along the normal (empty: the whole part)" placeholder="start" invalid={!!fields.problems.from} />
        <span className="shrink-0 px-0.5 text-xs text-muted">to</span>
        <OptMm value={to} onChange={setTo} label="Last distance along the normal (empty: the whole part)" placeholder="end" invalid={!!fields.problems.to} />
      </div>
      {planLine ? (
        <div className={cn("text-[11.5px] leading-4 tnum", numbersOk ? "text-subtle" : "text-warn")} aria-live="polite">
          {planLine}
        </div>
      ) : null}
      {plan && plan.count > ROW_MAX_CUTS ? (
        <div className="flex items-start gap-1.5 text-[11.5px] leading-4 text-warn">
          <TriangleExclamationPoint size={12} className="mt-px shrink-0" aria-hidden />
          <span>At most {ROW_MAX_CUTS} cuts in one row: choose a larger spacing or a shorter range.</span>
        </div>
      ) : plan && plan.count > ROW_MANY_CUTS ? (
        <div className="flex items-start gap-1.5 text-[11.5px] leading-4 text-warn">
          <TriangleExclamationPoint size={12} className="mt-px shrink-0" aria-hidden />
          <span>Over {ROW_MANY_CUTS} cuts: this can take a while{tool.lines ? ", longer with lines and arcs" : ""}.</span>
        </div>
      ) : null}
      <div className="flex items-center gap-2">
        <Button size="sm" icon={Rows3} loading={busy} disabled={!req || !ready || busy || (!!plan && plan.count === 0)} onClick={() => void ask()} title={tool.rowDef ? "Cut the row of sections along the plane on screen" : "Choose a plane first"}>
          Cut the row
        </Button>
        {busy ? <span className="text-[11.5px] text-subtle">Cutting the row…</span> : null}
      </div>
      {error ? <Problem e={error} /> : null}
      {a ? (
        <div className="space-y-1 rounded-lg border border-line bg-surface-2/60 px-2.5 py-2 text-[11.5px] leading-4 tnum" aria-label="The row of sections">
          <div className="text-fg">
            {a.n_cuts} {a.n_cuts === 1 ? "cut" : "cuts"}, {g(a.spacing_mm)}&#8239;mm apart, from {g(a.first_mm)} to {g(a.last_mm)}&#8239;mm.
          </div>
          {a.missing_mm.length ? <div className="text-warn">{missingText(a.missing_mm)}</div> : null}
          <div className="text-muted">{fmtInt(a.n_points)} points in all.</div>
          {a.fitted ? <div className="text-muted">{countsText(a.fitted.counts)}</div> : null}
          {a.warnings.map((w) => (
            <div key={w} className="flex items-start gap-1.5 text-warn">
              <TriangleExclamationPoint size={12} className="mt-px shrink-0" aria-hidden />
              <span>{withStop(w)}</span>
            </div>
          ))}
          <Button
            size="sm"
            className="w-full"
            icon={Download}
            loading={fetching(fileUrl)}
            onClick={() => fileUrl && void downloadFile(fileUrl, fileName, "small")}
            title={a.fitted ? "The row as one DXF at 1:1 in mm, each cut at its own height: lines, arcs and circles, with the measured cuts on their own layer (CUT)" : "The row as one DXF at 1:1 in mm, each cut at its own height"}
          >
            {a.fitted ? "Download DXF, lines and arcs" : "Download DXF"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
