/**
 * The "Stress" shading's legend (FEATURE_PLAN X5b): which map is shown (the stress, the safety factor or the movement,
 * chosen here), its scale (from none to the largest value of the map; the safety factor in three bands at the target),
 * and that it is an estimate. While the map is read, or when there is none to show, it says so.
 */
import { Spinner } from "../../components/ui/Feedback";
import { Segmented } from "../../components/ui/Form";
import { fmtMoveMm, fmtMpa, QUANTITY_LABEL, QUANTITY_TITLE, rampCss, SAFETY_COLORS } from "../../lib/stress";
import { cn } from "../../lib/util";
import type { StressQuantity } from "../../api/types";
import type { StressTool } from "./useStressTool";
import { useTheme } from "./ViewerCanvas";

const SUBTITLE: Record<StressQuantity, string> = { von_mises: "von Mises, MPa", safety: "yield strength over stress", displacement: "under the load, mm" };

export function StressLegend({ tool, className }: { tool: StressTool; className?: string }) {
  const theme = useTheme();
  const q = tool.quantity;
  const paint = tool.paint;
  const target = tool.light.target_safety;
  const s = SAFETY_COLORS[theme];
  return (
    <div className={cn("w-[260px] text-[11px] leading-4 text-muted", className)} role="group" aria-label="Stress map legend">
      <div className="mb-1.5 flex items-baseline justify-between gap-2">
        <span className="font-semibold text-fg">{QUANTITY_LABEL[q]}</span>
        <span className="text-subtle">{SUBTITLE[q]}</span>
      </div>
      <Segmented<StressQuantity>
        label="Map to show"
        size="sm"
        value={q}
        onChange={tool.setQuantity}
        options={(["von_mises", "safety", "displacement"] as const).map((v) => ({ value: v, label: QUANTITY_LABEL[v], title: QUANTITY_TITLE[v] }))}
      />
      <div className="mt-2">
        {!tool.check ? (
          <div className="text-fg">No stress check yet: run one in the For 3D printing panel.</div>
        ) : tool.map.phase === "loading" ? (
          <div className="flex items-center gap-2 text-fg" role="status">
            <Spinner size={13} />
            Reading the map…
          </div>
        ) : tool.map.phase === "unavailable" ? (
          <div className="text-fg" role="status">
            {tool.map.message}. Showing the plain surface.
          </div>
        ) : paint && q !== "safety" ? (
          <>
            <div className="h-2.5 rounded-full" style={{ background: rampCss(q, theme) }} aria-hidden />
            <div className="mt-1 flex justify-between font-mono text-[10.5px] text-subtle tnum" aria-hidden>
              <span>0</span>
              <span>{q === "von_mises" ? fmtMpa(paint.max) : fmtMoveMm(paint.max)}</span>
            </div>
            <div className="flex justify-between text-subtle" aria-hidden>
              <span>none</span>
              <span>the largest</span>
            </div>
            <span className="sr-only">
              Grey: none. Darker and redder: more, up to {q === "von_mises" ? fmtMpa(paint.max) : fmtMoveMm(paint.max)}.
            </span>
          </>
        ) : paint ? (
          <ul className="space-y-1">
            {[
              { c: s.low, t: "Under 1: it bends for good" },
              { c: s.mid, t: `1 to ${target}: holds, under the target` },
              { c: s.ok, t: `${target} and over: holds with room to spare` },
            ].map((r) => (
              <li key={r.t} className="flex items-center gap-1.5 text-fg">
                <span className="h-2.5 w-5 shrink-0 rounded-sm ring-1 ring-line" style={{ background: r.c }} aria-hidden />
                {r.t}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
      {tool.check ? <div className="mt-1.5 text-subtle">An estimate, to the size of the check's cubes. The edge of a held face reads high: look a little away from it.</div> : null}
    </div>
  );
}
