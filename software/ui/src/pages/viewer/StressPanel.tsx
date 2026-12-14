/**
 * The viewer's "For 3D printing" panels (FEATURE_PLAN X5b; shown only with the setting "Stress check and lighter parts"
 * on): "Stress check" (the material and its values, the held and the pushed faces picked on the part, each pushed face
 * with its force and direction, Run as a job with its progress and Cancel, then the answer: the largest stress away from
 * the held faces, the lowest safety factor, the largest movement, the mass, the engine's sentence on what the estimate
 * leaves out and its warnings) and "Make it lighter" (skin, cell, wall and target safety factor, a second job, then the
 * mass before and after, what is saved, the lowest safety factor in the lattice and in the solid, cavities, and the STL
 * file). The state is useStressTool.ts's, the marks on the model StressMarks.tsx's, the colour map's legend
 * StressLegend.tsx's.
 */
import { Activity, CircleHelp, Download, Grid3x3, MousePointerClick, Play, RotateCcw, Trash, TriangleExclamationPoint, X } from "lucide-react";
import type { ReactNode } from "react";
import { api, sentence } from "../../api/http";
import { JobProgress } from "../../components/ScanBits";
import { Button, IconButton } from "../../components/ui/Button";
import { Kbd, Spinner } from "../../components/ui/Feedback";
import { Segmented, Select, TextInput } from "../../components/ui/Form";
import { Tooltip } from "../../components/ui/Popover";
import { downloadFile, useFetching } from "../../lib/download";
import { fmtBytes } from "../../lib/format";
import { DIRECTIONS, lightRows, MATERIAL_FIELDS, MAX_FORCE_N, LIGHTEN_MAX, summaryRows, type PickRole, type PushDirection, type SafetyBand, type SummaryRow } from "../../lib/stress";
import { cn } from "../../lib/util";
import { NumberField } from "../process/bits";
import { HELD_COLOR, PUSHED_COLOR } from "./StressMarks";
import type { Said, StressTool } from "./useStressTool";

export const STRESS_ICON = Activity;
export const LIGHTER_ICON = Grid3x3;

const HELP = {
  faces:
    "Click the part where it is held (bolted, clamped, resting on something) and where it is pushed. Each click grows to the face it lies on, as in CAD: a flat face, or a curved one (a bore, a fillet). “Within” keeps only the part of the face that close to the click.",
  direction: "Into the face presses straight into it. +X, −X and the others push along the scan's own axes, the ones its size is given in.",
  estimate:
    "The part is cut into small cubes and solved as a linear elastic solid: small movements, the material's values along the print's layers. Fine details smaller than the cubes are not seen.",
  lighter:
    "A solid skin all round, a gyroid lattice inside it, and solid wherever the stress needs it for the target safety factor. The lighter part is a new STL file: the scan stays as it is.",
} as const;

function Help({ text, label }: { text: string; label: string }) {
  return (
    <Tooltip side="top" content={<div className="max-w-[280px] text-muted">{text}</div>}>
      <button type="button" className="grid h-5 w-5 shrink-0 place-items-center rounded text-subtle hover:text-fg" aria-label={`${label}: ${text}`}>
        <CircleHelp size={13} aria-hidden />
      </button>
    </Tooltip>
  );
}

/** The engine's words for what went wrong: its detail, then its hint. */
function SaidBox({ said }: { said: Said }) {
  return (
    <div className="rounded-lg border border-danger/40 bg-danger-soft/40 px-3 py-2 text-[11.5px] leading-4 text-fg" role="alert">
      <div className="flex items-start gap-1.5">
        <TriangleExclamationPoint size={12} className="mt-px shrink-0 text-danger" aria-hidden />
        <span>{sentence(said.detail)}</span>
      </div>
      {said.hint ? <div className="mt-1 pl-[18px] text-subtle">{sentence(said.hint)}</div> : null}
    </div>
  );
}

const BAND_TEXT: Record<SafetyBand, string> = { low: "text-danger", mid: "text-warn", ok: "text-ok" };

function Rows({ rows }: { rows: SummaryRow[] }) {
  return (
    <div className="space-y-1">
      {rows.map((r) => (
        <div key={r.label} className="text-xs">
          <div className="flex items-baseline gap-2">
            <span className="min-w-0 flex-1 text-muted">{r.label}</span>
            <span className={cn("font-mono font-semibold tnum", r.band ? BAND_TEXT[r.band] : "text-fg")}>{r.value}</span>
          </div>
          {r.note ? <div className="text-right text-[11px] text-subtle">{r.note}</div> : null}
        </div>
      ))}
    </div>
  );
}

function Warnings({ estimate, warnings }: { estimate: string; warnings: string[] }) {
  return (
    <>
      {warnings.length ? (
        <ul className="space-y-1">
          {warnings.map((w) => (
            <li key={w} className="flex items-start gap-1.5 text-[11px] leading-4 text-warn">
              <TriangleExclamationPoint size={12} className="mt-px shrink-0" aria-hidden />
              <span>{w}</span>
            </li>
          ))}
        </ul>
      ) : null}
      <p className="text-[11px] leading-4 text-subtle">{estimate}</p>
    </>
  );
}

function Dot({ role }: { role: PickRole }) {
  return <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: role === "hold" ? HELD_COLOR : PUSHED_COLOR }} aria-hidden />;
}

/** A field of numbers with its label above. */
function Labelled({ label, children, help }: { label: string; children: ReactNode; help?: { text: string; label: string } }) {
  return (
    <div className="min-w-0">
      <div className="mb-0.5 flex items-center gap-1 text-[11px] text-muted">
        <span className="flex-1">{label}</span>
        {help ? <Help {...help} /> : null}
      </div>
      {children}
    </div>
  );
}

export function StressPanel({
  tool,
  on,
  onToggle,
  ready,
  shadingOn,
  onShading,
}: {
  tool: StressTool;
  /** The tool is on (clicks add faces). */
  on: boolean;
  onToggle: (on: boolean) => void;
  ready: boolean;
  /** The "Stress" shading is shown. */
  shadingOn: boolean;
  onShading: (on: boolean) => void;
}) {
  const m = tool.material;
  const running = !!tool.job;
  const check = tool.check;
  return (
    <div className="space-y-3">
      {!on ? (
        <>
          <p className="text-sm text-muted">Where the part is stressed under its load, and whether it holds, before you print it. An estimate.</p>
          <Button size="sm" icon={STRESS_ICON} disabled={!ready} onClick={() => onToggle(true)} title="Pick where the part is held and pushed, then run the check">
            {tool.picks.length ? "Go on with the stress check" : "Start a stress check"}
          </Button>
        </>
      ) : (
        <div className="space-y-3">
          {/* the material */}
          <div className="space-y-1.5">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-subtle">Material</div>
            {tool.materialsError ? <SaidBox said={tool.materialsError} /> : null}
            {tool.materials ? (
              <Select aria-label="Material" value={m?.key ?? ""} disabled={running} onChange={(e) => tool.setMaterial(e.target.value)}>
                {(["plastic", "metal"] as const).map((proc) => (
                  <optgroup key={proc} label={proc === "plastic" ? "Printed plastic" : "Printed metal"}>
                    {tool.materials!
                      .filter((x) => x.process === proc)
                      .map((x) => (
                        <option key={x.key} value={x.key}>
                          {x.name}
                        </option>
                      ))}
                  </optgroup>
                ))}
              </Select>
            ) : !tool.materialsError ? (
              <div className="flex items-center gap-2 text-xs text-muted">
                <Spinner size={13} /> Reading the materials…
              </div>
            ) : null}
            {m ? (
              <>
                {m.note ? <p className="text-[11px] leading-4 text-subtle">{m.note} Typical values: change them to your material's.</p> : null}
                <div className="grid grid-cols-2 gap-2">
                  {MATERIAL_FIELDS.map((f) => {
                    const v = tool.edits[f.key] ?? m[f.key];
                    const changed = tool.edits[f.key] !== undefined && tool.edits[f.key] !== m[f.key];
                    return (
                      <Labelled key={f.key} label={`${f.label}${f.unit ? `, ${f.unit}` : ""}${changed ? " (changed)" : ""}`} help={{ text: f.title, label: f.label }}>
                        <NumberField
                          label={f.label}
                          value={v}
                          disabled={running}
                          onChange={(x) => tool.setEdit(f.key, x === m[f.key] ? undefined : x)}
                          min={f.key === "poisson" ? 0 : 1e-6}
                          max={f.key === "poisson" ? 0.4999 : 1e7}
                          step={0.01}
                        />
                      </Labelled>
                    );
                  })}
                </div>
                {Object.values(tool.edits).some((x) => x !== undefined) ? (
                  <Button size="xs" variant="ghost" icon={RotateCcw} disabled={running} onClick={() => tool.setMaterial(m.key)} title="The material's own typical values">
                    Back to the typical values
                  </Button>
                ) : null}
              </>
            ) : null}
          </div>

          {/* the faces */}
          <div className="space-y-1.5">
            <div className="flex items-center gap-1">
              <span className="flex-1 text-[11px] font-semibold uppercase tracking-wider text-subtle">Held and pushed faces</span>
              {tool.picks.length ? (
                <Button size="xs" variant="ghost" icon={Trash} disabled={running} onClick={tool.clearPicks} title="Remove every face picked">
                  Clear
                </Button>
              ) : null}
              <Help text={HELP.faces} label="How to pick the faces" />
            </div>
            <div className="flex items-center gap-2 rounded-lg border border-line bg-surface-2/60 px-3 py-2 text-xs text-muted">
              <MousePointerClick size={14} className="shrink-0 text-accent" aria-hidden />
              <span className="flex-1">{tool.role === "hold" ? "Click a face where the part is held" : "Click a face where the part is pushed"}</span>
            </div>
            <Segmented<PickRole>
              label="The next click adds"
              size="sm"
              value={tool.role}
              onChange={tool.setRole}
              options={[
                { value: "hold", label: "Held face", title: "Where the part is bolted, clamped or rests: it does not move there" },
                { value: "load", label: "Pushed face", title: "Where a force pushes on the part" },
              ]}
            />
            {tool.picks.length ? (
              <ul className="space-y-1.5">
                {tool.picks.map((p) => {
                  const f = tool.face(p.id);
                  const name = tool.name(p);
                  return (
                    <li key={p.id} className="group space-y-1.5 rounded-lg border border-line bg-surface-2/60 px-2.5 py-2">
                      <div className="flex items-center gap-1.5">
                        <Dot role={p.role} />
                        <span className="text-xs font-semibold text-fg">{name}</span>
                        <span className="min-w-0 flex-1 truncate text-right font-mono text-[11px] text-subtle tnum">
                          {f?.busy ? "finding the face…" : f?.area !== null && f?.area !== undefined ? `${f.area.toFixed(f.area < 10 ? 1 : 0)} mm²` : ""}
                        </span>
                        <IconButton icon={X} size="xs" label={`Remove ${name}`} disabled={running} className="opacity-60 group-hover:opacity-100" onClick={() => tool.removePick(p.id)} />
                      </div>
                      {f?.error ? <SaidBox said={f.error} /> : null}
                      <div className="flex items-center gap-1.5">
                        <Segmented<"flat" | "smooth">
                          label={`${name}: kind of face`}
                          size="sm"
                          value={p.kind}
                          onChange={(k) => tool.updatePick(p.id, { kind: k })}
                          options={[
                            { value: "flat", label: "Flat", title: "A flat face" },
                            { value: "smooth", label: "Curved", title: "A face that curves: a bore, a boss, a fillet" },
                          ]}
                        />
                        <RadiusField value={p.radius_mm} disabled={running} name={name} onChange={(r) => tool.updatePick(p.id, { radius_mm: r })} />
                      </div>
                      {p.role === "load" ? (
                        <div className="grid grid-cols-[5.5rem_1fr] gap-1.5">
                          <Labelled label="Force, N">
                            <NumberField label={`${name}: force in newtons`} value={p.force_n} disabled={running} min={0.001} max={MAX_FORCE_N} step={0.1} onChange={(n) => tool.updatePick(p.id, { force_n: n })} />
                          </Labelled>
                          <Labelled label="Direction" help={{ text: HELP.direction, label: "Direction" }}>
                            <Select aria-label={`${name}: direction`} value={p.direction} disabled={running} onChange={(e) => tool.updatePick(p.id, { direction: e.target.value as PushDirection })}>
                              {DIRECTIONS.map((d) => (
                                <option key={d.value} value={d.value} title={d.title}>
                                  {d.label}
                                </option>
                              ))}
                            </Select>
                          </Labelled>
                        </div>
                      ) : null}
                    </li>
                  );
                })}
              </ul>
            ) : (
              <div className="text-[11.5px] text-subtle">None yet: click the part.</div>
            )}
          </div>

          {/* run */}
          {running && tool.job ? (
            <JobProgress job={tool.job} label="Stress check" cancelTitle="Stop the check. The scan stays as it is." icon={STRESS_ICON} />
          ) : (
            <div className="space-y-1">
              <Button size="sm" variant="primary" className="w-full" icon={Play} loading={tool.starting} disabled={!!tool.problem || !ready} onClick={tool.run} title="Run the stress check on the current mesh">
                {check ? "Run the check again" : "Run the check"}
              </Button>
              {tool.problem && tool.picks.length ? <p className="text-[11px] leading-4 text-subtle">{tool.problem}</p> : null}
            </div>
          )}
          {tool.runError ? <SaidBox said={tool.runError} /> : null}
          {tool.runNote ? <p className="text-xs text-muted">{tool.runNote}</p> : null}
          <div className="text-[11px] text-subtle">
            <Kbd>Esc</Kbd> leaves the tool; the faces stay for next time.
          </div>
        </div>
      )}

      {check ? (
        <div className={cn("space-y-2 border-t border-line pt-3", running && "opacity-60")} aria-label="Stress check answer">
          <div className="flex items-center gap-1">
            <span className="flex-1 text-[11px] font-semibold uppercase tracking-wider text-subtle">The answer</span>
            <Help text={HELP.estimate} label="How the check works" />
          </div>
          {check.stale ? (
            <p className="flex items-start gap-1.5 text-[11.5px] leading-4 text-warn">
              <TriangleExclamationPoint size={12} className="mt-px shrink-0" aria-hidden />
              The mesh has changed since this check. Run it again.
            </p>
          ) : tool.changed ? (
            <p className="flex items-start gap-1.5 text-[11.5px] leading-4 text-warn">
              <TriangleExclamationPoint size={12} className="mt-px shrink-0" aria-hidden />
              The faces or the material changed since this check. Run it again to see their answer.
            </p>
          ) : null}
          <Rows rows={summaryRows(check.summary, tool.light.target_safety)} />
          {!check.stale ? (
            <Button size="xs" variant={shadingOn ? "secondary" : "ghost"} icon={STRESS_ICON} onClick={() => onShading(!shadingOn)} aria-pressed={shadingOn} title="Colour the part by its stress, safety factor or movement">
              {shadingOn ? "Hide the colour map" : "Show the colour map"}
            </Button>
          ) : null}
          <Warnings estimate={check.summary.estimate} warnings={check.summary.warnings} />
        </div>
      ) : null}
    </div>
  );
}

/** "Within … mm" of the click: empty for the whole face. */
function RadiusField({ value, onChange, disabled, name }: { value: number | null; onChange: (r: number | null) => void; disabled: boolean; name: string }) {
  return (
    <label className="flex min-w-0 flex-1 items-center gap-1 text-[11px] text-muted" title="Only the part of the face this close to the click. Empty: the whole face.">
      within
      <TextInput
        className="h-7 min-w-0 flex-1 px-1.5 text-xs"
        inputMode="decimal"
        placeholder="whole face"
        aria-label={`${name}: only within this many mm of the click`}
        defaultValue={value === null ? "" : String(value)}
        key={value === null ? "none" : String(value)}
        disabled={disabled}
        onKeyDown={(e) => {
          e.stopPropagation();
          if (e.key === "Enter") (e.target as HTMLInputElement).blur();
        }}
        onBlur={(e) => {
          const t = e.target.value.trim().replace(",", ".");
          const r = t === "" ? null : Number(t);
          if (r === null || (Number.isFinite(r) && r > 0)) {
            if (r !== value) onChange(r);
          } else e.target.value = value === null ? "" : String(value);
        }}
      />
      mm
    </label>
  );
}

export function LighterPanel({ pid, sid, tool, stem, meshVersion }: { pid: string; sid: string; tool: StressTool; stem: string; meshVersion: number | null }) {
  const fetching = useFetching();
  const l = tool.lighter;
  const running = !!tool.lightJob;
  const url = api.lighterUrl(pid, sid);
  const fields: { key: keyof typeof tool.light; label: string; unit: string; min: number; step: number }[] = [
    { key: "skin_mm", label: "Skin", unit: "mm", min: 0.1, step: 0.1 },
    { key: "cell_mm", label: "Cell size", unit: "mm", min: 0.5, step: 0.5 },
    { key: "wall_mm", label: "Lattice wall", unit: "mm", min: 0.1, step: 0.1 },
    { key: "target_safety", label: "Target safety factor", unit: "", min: 0.1, step: 0.1 },
  ];
  return (
    <div className="space-y-3">
      <div className="flex items-start gap-1">
        <p className="flex-1 text-sm text-muted">A lighter part to print: a solid skin, a lattice inside, solid where the stress needs it. A new STL file.</p>
        <Help text={HELP.lighter} label="How the lighter part is made" />
      </div>
      <div className="grid grid-cols-2 gap-2">
        {fields.map((f) => (
          <Labelled key={f.key} label={`${f.label}${f.unit ? `, ${f.unit}` : ""}`}>
            <NumberField label={f.label} value={tool.light[f.key]} disabled={running} min={f.min} max={LIGHTEN_MAX[f.key]} step={f.step} onChange={(v) => tool.setLight(f.key, v)} />
          </Labelled>
        ))}
      </div>
      <p className="text-[11px] leading-4 text-subtle">The target also sets where the safety factor map turns green.</p>
      {running && tool.lightJob ? (
        <JobProgress job={tool.lightJob} label="Make it lighter" cancelTitle="Stop. No new file is written." icon={LIGHTER_ICON} />
      ) : (
        <div className="space-y-1">
          <Button size="sm" variant="primary" className="w-full" icon={LIGHTER_ICON} loading={tool.lightStarting} disabled={!!tool.lightProblem} onClick={tool.runLight} title="Make the lighter part from the last stress check">
            Make it lighter
          </Button>
          {tool.lightProblem ? <p className="text-[11px] leading-4 text-subtle">{tool.lightProblem}</p> : null}
        </div>
      )}
      {tool.lightError ? <SaidBox said={tool.lightError} /> : null}
      {tool.lightNote ? <p className="text-xs text-muted">{tool.lightNote}</p> : null}
      {l ? (
        <div className={cn("space-y-2 border-t border-line pt-3", running && "opacity-60")} aria-label="Lighter part">
          {meshVersion !== null && l.version !== meshVersion ? (
            <p className="flex items-start gap-1.5 text-[11.5px] leading-4 text-warn">
              <TriangleExclamationPoint size={12} className="mt-px shrink-0" aria-hidden />
              Made from an earlier mesh. Run the check and make it again.
            </p>
          ) : null}
          <div className="text-[11px] text-subtle">
            Skin {l.options.skin_mm}&#8239;mm, cells {l.options.cell_mm}&#8239;mm, walls {l.summary.wall_mm}&#8239;mm, target {l.options.target_safety}
          </div>
          <Rows rows={lightRows(l.summary)} />
          <Button
            size="sm"
            className="w-full"
            icon={Download}
            loading={fetching(url)}
            onClick={() => void downloadFile(url, `${stem}-lighter.stl`)}
            title="The lighter part as a binary STL file, in mm"
          >
            Lighter part (STL, {fmtBytes(l.bytes)})
          </Button>
          <Warnings estimate={l.summary.estimate} warnings={l.summary.warnings} />
        </div>
      ) : null}
    </div>
  );
}
