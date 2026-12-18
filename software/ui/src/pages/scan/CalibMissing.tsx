/**
 * calkeep (2026-12-17): the Scan page says plainly what a scan lacks when the lasers or the motion sensor are not
 * calibrated (`lib/calibMissing.ts`, the engine's words): before Start a box that cannot be missed, with the Setup
 * step for each part (a warning, not a block: Start still works); while scanning, a chip per part.
 */
import { Crosshair, TriangleExclamationPoint } from "lucide-react";
import { Button } from "../../components/ui/Button";
import { calibMissing, missingView } from "../../lib/calibMissing";
import { navigate, paths } from "../../lib/router";
import { useDevice } from "../../store/device";

export function CalibMissingCallout() {
  const v = missingView(calibMissing(useDevice((s) => s.device)));
  if (!v) return null;
  return (
    <div role="alert" className="glass flex animate-pop-in items-start gap-2.5 rounded-xl border border-warn/60 px-3.5 py-2.5 shadow-lg">
      <TriangleExclamationPoint size={18} className="mt-0.5 shrink-0 text-warn" aria-hidden />
      <div className="min-w-0 flex-1 text-sm">
        <b className="font-semibold text-fg">{v.title}.</b>
        {v.lines.map((l, i) => (
          <div key={i} className="mt-0.5 text-muted">
            {l}
          </div>
        ))}
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {v.actions.map((a) => (
            <Button key={a.step} size="xs" variant="primary" icon={Crosshair} onClick={() => navigate(paths.setup(a.step))}>
              {a.label}
            </Button>
          ))}
          <span className="text-xs text-muted">{v.then}</span>
        </div>
      </div>
    </div>
  );
}

export function CalibMissingChips() {
  const v = missingView(calibMissing(useDevice((s) => s.device)));
  if (!v) return null;
  return (
    <>
      {v.chips.map((c) => (
        <div key={c} role="status" className="glass flex h-8 items-center gap-2 rounded-full border border-warn/45 px-3 text-xs font-medium text-warn shadow-md">
          <TriangleExclamationPoint size={14} aria-hidden />
          <span>{c}</span>
        </div>
      ))}
    </>
  );
}
