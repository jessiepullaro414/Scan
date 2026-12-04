/** The scan control bar (Start / Pause / Resume / Stop / Rewind) and the post-scan call to action. */
import { CircleCheck, CircleExclamationPoint, Eye, FolderOpen, Pause, Play, Plus, Square, TriangleExclamationPoint, Undo2 } from "lucide-react";
import { JobProgress, MakeMeshButton, ProcessButton } from "../../components/ScanBits";
import { Button } from "../../components/ui/Button";
import { Spinner } from "../../components/ui/Feedback";
import { fmtDuration, fmtInt } from "../../lib/format";
import { lostCounts, lostFramesText } from "../../lib/lostFrames";
import { makeMeshEnded, meshKept } from "../../lib/making";
import { shouldRefocus } from "../../lib/focusAfter";
import { useEffect, useRef, type MouseEvent } from "react";
import { navigate, paths } from "../../lib/router";
import { scanMeshStage } from "../../lib/scanMesh";
import { isActive, useScanJob } from "../../store/jobs";
import { useLive } from "../../store/live";
import { processKey, useProcess } from "../../store/process";
import { useProjects } from "../../store/projects";
import { useSession } from "../../store/session";
import { PassChainCard } from "./PassPanel";

export function PostScanCard() {
  const last = useSession((s) => s.lastStopped);
  const clear = useSession((s) => s.clearLastStopped);
  const job = useScanJob(last?.scan.id);
  const fresh = useProjects((s) => (last ? s.details[last.projectId]?.scans.find((x) => x.id === last.scan.id) : undefined));
  const proc = useProcess((s) => (last ? s.entries[processKey(last.projectId, last.scan.id)]?.state : undefined));
  if (!last) return null;
  // the tracked mesh takes the live model's place as soon as this job has tracked the scan (LiveCanvas.tsx)
  const tracked = scanMeshStage(job, proc) === "tracked";
  const onScreen = tracked ? "The mesh so far stays on screen" : "The live preview stays on screen";
  const scan = fresh ?? last.scan;
  const active = isActive(job);
  // a cancelled job may leave the tracked mesh behind (status "processed"): still "cancelled" here
  const cancelled = !active && job?.state === "cancelled";
  const done = !active && !cancelled && job?.state !== "failed" && (scan.status === "processed" || job?.state === "done");
  const failed = !active && !done && !cancelled && (job?.state === "failed" || scan.status === "failed");
  // UX_PLAN R2: a Make mesh again that was cancelled or failed leaves the scan's earlier mesh as it was
  const kept = (cancelled || failed) && !!job && meshKept(job);
  const ended = kept ? makeMeshEnded(job) : null;
  const lost = lostFramesText(lostCounts(fresh, last.scan));
  const newScan = () => {
    clear();
    useLive.getState().resetScan();
  };

  return (
    <div className="glass w-[560px] max-w-[calc(100%-2rem)] animate-pop-in rounded-2xl border border-line-strong p-4 shadow-lg">
      <div className="flex items-start gap-3">
        <div
          className={`grid h-9 w-9 shrink-0 place-items-center rounded-full ${failed ? "bg-danger-soft text-danger" : cancelled ? "bg-surface-2 text-muted" : "bg-ok-soft text-ok"}`}
        >
          {failed || cancelled ? <CircleExclamationPoint size={18} aria-hidden /> : <CircleCheck size={18} aria-hidden />}
        </div>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-semibold text-fg">
            {done ? "Mesh ready" : failed ? "Making the mesh failed" : cancelled ? "Making the mesh was cancelled" : active ? "Making the mesh…" : "Scan saved"}
            <span className="font-normal text-muted"> · {scan.name}</span>
          </div>
          <div className="mt-0.5 text-xs text-muted">
            {ended
              ? ended.detail
              : failed
              ? `${job?.error || "Something went wrong."} ${onScreen} and the raw recording is kept: try again, or with preview quality.`
              : cancelled
                ? `${onScreen} and the raw recording is kept: make the mesh again any time.`
                : active
                  ? tracked
                    ? `${fmtInt(scan.n_frames)} frames · ${fmtDuration(scan.duration_s)}. The camera path is done and the mesh so far is on screen; the finished mesh takes its place here. You can leave this page: the job keeps running (see Jobs).`
                    : `${fmtInt(scan.n_frames)} frames · ${fmtDuration(scan.duration_s)}. Making the mesh. You can turn the model while you wait, or leave this page: the job keeps running (see Jobs).`
                  : done
                    ? `${fmtInt(scan.n_frames)} frames · ${fmtDuration(scan.duration_s)}. The finished mesh is on screen.`
                    : `${fmtInt(scan.n_frames)} frames · ${fmtDuration(scan.duration_s)} · raw recording saved. The live preview is rough; the mesh is made from the recording at full resolution.`}
          </div>
          {lost ? (
            // ENGINE_PLAN SR7: frames the recording lost; a warning only, the scan is kept as usual
            <div className="mt-1 flex items-start gap-1 text-xs text-warn" role="note">
              <TriangleExclamationPoint size={12} className="mt-0.5 shrink-0" aria-hidden /> <span>{lost}</span>
            </div>
          ) : null}
        </div>
      </div>
      {active && job ? <JobProgress job={job} className="mt-3.5" /> : null}
      <div className="mt-3.5 flex flex-wrap items-center gap-2">
        {done ? (
          <>
            <Button variant="primary" icon={Eye} onClick={() => navigate(paths.viewer(last.projectId, scan.id))}>
              Open result
            </Button>
            <ProcessButton projectId={last.projectId} scan={scan} size="md" label="Edit mesh…" />
          </>
        ) : !active ? (
          <MakeMeshButton projectId={last.projectId} scan={scan} variant="primary" size="md" label={failed ? "Try again" : "Make mesh"} />
        ) : null}
        <Button icon={FolderOpen} variant="ghost" onClick={() => navigate(paths.project(last.projectId))}>
          Open project
        </Button>
        <div className="flex-1" />
        <Button icon={Plus} onClick={newScan}>
          New scan
        </Button>
      </div>
    </div>
  );
}

export type ReasonAction = { label: string; busy?: boolean; onClick: () => void };

export function ControlBar({
  ready,
  reason,
  reasonAction = null,
  onStart,
}: {
  ready: boolean;
  reason: string | null;
  /** A way out of the reason, e.g. "Close it" for an open calibration result (U1). */
  reasonAction?: ReasonAction | null;
  onStart: () => void;
}) {
  const phase = useSession((s) => s.session?.state ?? "idle");
  const action = useSession((s) => s.action);
  const last = useSession((s) => s.lastStopped);
  const pause = useSession((s) => s.pause);
  const resume = useSession((s) => s.resume);
  const stop = useSession((s) => s.stop);
  const rewind = useSession((s) => s.rewind);
  // Pause / Resume: the button is disabled while the request runs (so it drops the focus to the page), then the other
  // takes its place; the focus goes back to the button now there (lib/focusAfter.ts)
  const toggleRef = useRef<HTMLButtonElement>(null);
  const refocus = useRef(false);
  useEffect(() => {
    if (action !== null || !refocus.current) return;
    const el = document.activeElement;
    if (shouldRefocus(true, !el || el === document.body ? "body" : "other")) toggleRef.current?.focus();
    refocus.current = false;
  }, [action, phase]);
  const toggle = (e: MouseEvent<HTMLButtonElement>, run: () => Promise<unknown>) => {
    refocus.current = document.activeElement === e.currentTarget;
    void run();
  };

  // a second pass (N2): its steps after Stop, in place of the "Make mesh" card
  if (phase === "idle" && last) return last.scan.continues ? <PassChainCard projectId={last.projectId} scan={last.scan} /> : <PostScanCard />;

  if (phase === "idle") {
    return (
      <div className="flex flex-col items-center gap-2">
        {!ready && reason ? (
          <div role="status" className="glass flex items-center gap-2 rounded-full border border-line-strong px-3 py-1 text-xs text-muted shadow-md">
            <span>{reason}</span>
            {reasonAction ? (
              <Button size="xs" variant="secondary" loading={reasonAction.busy} onClick={reasonAction.onClick}>
                {reasonAction.label}
              </Button>
            ) : null}
          </div>
        ) : null}
        <Button
          size="xl"
          variant="primary"
          icon={Play}
          kbd="Space"
          disabled={!ready}
          loading={action === "start"}
          onClick={onStart}
          className="min-w-[200px] shadow-lg"
        >
          Start scan
        </Button>
      </div>
    );
  }

  if (phase === "stopping" || action === "stop") {
    return (
      <div className="glass flex h-14 items-center gap-3 rounded-2xl border border-line-strong px-5 text-sm text-fg shadow-lg">
        <Spinner size={16} className="text-accent" /> Saving the recording…
      </div>
    );
  }

  const paused = phase === "paused";
  return (
    <div className="glass flex items-center gap-2 rounded-2xl border border-line-strong p-2 shadow-lg" role="toolbar" aria-label="Scan controls">
      <Button size="lg" icon={Undo2} kbd="R" loading={action === "rewind"} onClick={() => void rewind(2)} title="Cut the last 2 seconds from the model">
        Rewind 2&#8239;s
      </Button>
      {paused ? (
        <Button ref={toggleRef} size="lg" variant="primary" icon={Play} kbd="Space" loading={action === "resume"} onClick={(e) => toggle(e, resume)} className="min-w-[140px]">
          Resume
        </Button>
      ) : (
        <Button ref={toggleRef} size="lg" icon={Pause} kbd="Space" loading={action === "pause"} onClick={(e) => toggle(e, pause)} className="min-w-[140px]">
          Pause
        </Button>
      )}
      <Button size="lg" variant="danger" icon={Square} kbd="Esc Esc" onClick={() => void stop()} title="Stop and save the recording (or press Esc twice)">
        Stop
      </Button>
    </div>
  );
}
