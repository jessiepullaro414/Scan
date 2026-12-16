/**
 * Import a scan made by another scanner (a PLY, OBJ or STL exported from its software) into the project: pick or drop
 * the file, say its unit (Auto takes millimetres when that gives a likely size, else the engine asks), and the engine adds it as a scan with a
 * mesh (`api.importScan`, `ohs/server/importing.py`). The words and the check before sending are in `lib/importScan.ts`.
 */
import { CircleExclamationPoint, FileBox, Upload } from "lucide-react";
import { useEffect, useRef, useState, type DragEvent } from "react";
import { api, ApiError, sentence } from "../api/http";
import type { ImportUnit, Scan } from "../api/types";
import { IMPORT_ACCEPT, IMPORT_UNITS, POINTS_NOTE, importFileProblem } from "../lib/importScan";
import { fmtBytes } from "../lib/format";
import { cn } from "../lib/util";
import { Button } from "./ui/Button";
import { Dialog } from "./ui/Dialog";
import { ProgressBar } from "./ui/Feedback";
import { Field, Segmented } from "./ui/Form";

type Problem = { detail: string; hint: string | null };

export function ImportScanDialog({ open, onClose, projectId, onDone }: { open: boolean; onClose: () => void; projectId: string; onDone: (scan: Scan) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [unit, setUnit] = useState<ImportUnit>("auto");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [drag, setDrag] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (!open) return;
    setFile(null);
    setUnit("auto");
    setProblem(null);
    setBusy(false);
  }, [open]);

  const choose = (f: File | undefined) => {
    if (!f) return;
    setFile(f);
    setProblem(importFileProblem(f));
  };

  const run = async () => {
    if (!file || busy) return;
    const p = importFileProblem(file);
    if (p) return setProblem(p);
    setBusy(true);
    setProblem(null);
    try {
      const scan = await api.importScan(projectId, file, file.name, unit);
      onDone(scan);
    } catch (e) {
      setProblem(e instanceof ApiError ? { detail: sentence(e.detail), hint: e.hint ? sentence(e.hint) : null } : { detail: "The file could not be imported.", hint: null });
    } finally {
      setBusy(false);
    }
  };

  const drop = {
    onDragOver: (e: DragEvent) => {
      if (busy || !e.dataTransfer.types.includes("Files")) return;
      e.preventDefault();
      setDrag(true);
    },
    onDragLeave: () => setDrag(false),
    onDrop: (e: DragEvent) => {
      e.preventDefault();
      setDrag(false);
      if (!busy) choose(e.dataTransfer.files?.[0]);
    },
  };

  return (
    <Dialog
      open={open}
      onClose={() => !busy && onClose()}
      dismissible={!busy}
      title="Import a scan"
      description="A mesh or point cloud from another 3D scanner, as PLY, OBJ or STL. It becomes a scan of this project you can view, measure, align, compare, edit and export."
      width={480}
      footer={
        <>
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="primary" icon={Upload} loading={busy} disabled={!file || !!importFileProblem(file)} onClick={() => void run()} data-autofocus>
            Import
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div
          {...drop}
          className={cn(
            "flex items-center gap-3 rounded-lg border border-dashed border-line-strong bg-surface-2/50 px-3 py-3 transition-colors",
            drag && "border-accent bg-accent-soft/40",
          )}
        >
          <FileBox size={18} className="shrink-0 text-muted" aria-hidden />
          <div className="min-w-0 flex-1 text-sm">
            {file ? (
              <>
                <div className="truncate font-medium text-fg">{file.name}</div>
                <div className="text-xs text-subtle tnum">{fmtBytes(file.size)}</div>
              </>
            ) : (
              <div className="text-muted">Drop the file here, or choose it.</div>
            )}
          </div>
          <input ref={fileRef} type="file" accept={IMPORT_ACCEPT} className="hidden" onChange={(e) => (choose(e.target.files?.[0]), (e.target.value = ""))} />
          <Button size="sm" onClick={() => fileRef.current?.click()} disabled={busy}>
            {file ? "Another file…" : "Choose file…"}
          </Button>
        </div>
        <Field label="Unit of the file" help="Most scanners save in millimetres. Auto takes that when the part's size is likely, and asks you when it is not.">
          <Segmented label="Unit of the file" value={unit} onChange={(u) => (setUnit(u), setProblem(file ? importFileProblem(file) : null))} disabled={busy} options={IMPORT_UNITS.map((u) => ({ value: u.value, label: u.label, title: u.title }))} />
        </Field>
        <p className="text-xs text-muted">{POINTS_NOTE}</p>
        {busy ? (
          <div className="space-y-1.5" role="status">
            <ProgressBar value={null} label="Importing" />
            <div className="text-xs text-muted">Reading the file and making the scan: a few seconds, up to a minute or two for a point cloud.</div>
          </div>
        ) : null}
        {problem ? (
          <div className="flex gap-2 rounded-lg border border-danger/30 bg-danger-soft px-3 py-2 text-xs" role="alert">
            <CircleExclamationPoint size={14} className="mt-px shrink-0 text-danger" aria-hidden />
            <div className="min-w-0">
              <div className="font-medium text-fg">{problem.detail}</div>
              {problem.hint ? <div className="mt-0.5 text-muted">{problem.hint}</div> : null}
            </div>
          </div>
        ) : null}
      </div>
    </Dialog>
  );
}
