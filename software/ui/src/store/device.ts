/** The scanner device: source, connection, calibration and emitters. */
import { create } from "zustand";
import { ApiError, api } from "../api/http";
import type { ConnectBody, ConnectSource, DeviceState, Emitters } from "../api/types";
import { storage } from "../lib/util";
import { setWorldTurned } from "../three/coords";
import { isActive, isDemoJob, useJobs } from "./jobs";
import { toast } from "./toasts";

const DEMO_KEY = "ohs.simDemoSeen";

type DeviceStore = {
  device: DeviceState | null;
  loading: boolean;
  error: ApiError | null;
  pending: "connect" | "disconnect" | null;
  pendingSource: ConnectSource | null;
  /** Job building the simulator demo after a 202 from connect. */
  simJobId: string | null;
  /**
   * The simulator has connected before on this engine, so its demo recording exists and the
   * next start is immediate. DeviceState has no flag for it (`sim_scene` is null unless the
   * simulator is connected), so the UI remembers it.
   */
  simSeen: boolean;
  fetch: () => Promise<void>;
  apply: (d: DeviceState) => void;
  connect: (body: ConnectBody) => Promise<boolean>;
  disconnect: () => Promise<boolean>;
  setEmitters: (e: Partial<Emitters>) => Promise<void>;
};

export const SOURCE_LABEL: Record<DeviceState["source"], string> = {
  none: "No device",
  camera: "Camera",
  replay: "Replay",
  sim: "Simulator",
};

export const useDevice = create<DeviceStore>((set, get) => ({
  device: null,
  loading: false,
  error: null,
  pending: null,
  pendingSource: null,
  simJobId: null,
  simSeen: storage.get<boolean>(DEMO_KEY, false),

  fetch: async () => {
    set({ loading: true });
    try {
      const device = await api.device();
      get().apply(device);
      set({ loading: false, error: null });
    } catch (e) {
      set({ loading: false, error: e instanceof ApiError ? e : null });
    }
  },

  apply: (device) => {
    if (device.source === "sim" && device.connected && !get().simSeen) {
      storage.set(DEMO_KEY, true);
      set({ simSeen: true });
    }
    set({ device });
  },

  connect: async (body) => {
    set({ pending: "connect", pendingSource: body.source });
    try {
      const cur = get().device;
      // Switching sources: release the current one first (emitters off, threads stopped).
      if (cur?.connected && cur.source !== body.source) {
        set({ device: await api.disconnect() });
      }
      const r = await api.connect(body);
      if (r.kind === "job") {
        useJobs.getState().upsert(r.job);
        set({ simJobId: r.job.id, pending: null, pendingSource: null });
        void get().fetch();
        return true;
      }
      get().apply(r.device);
      set({ pending: null, pendingSource: null });
      return true;
    } catch (e) {
      set({ pending: null, pendingSource: null });
      toast.error(body.source === "sim" ? "Couldn't start the simulator" : body.source === "replay" ? "Couldn't start the replay" : "Couldn't connect the camera", e);
      void get().fetch();
      return false;
    }
  },

  disconnect: async () => {
    set({ pending: "disconnect" });
    try {
      const device = await api.disconnect();
      set({ device, pending: null });
      return true;
    } catch (e) {
      set({ pending: null });
      toast.error("Couldn't disconnect", e);
      return false;
    }
  },

  setEmitters: async (e) => {
    const cur = get().device;
    if (cur?.pico) {
      // Optimistic: sliders stay where the user put them.
      set({ device: { ...cur, pico: { ...cur.pico, emitters: { ...cur.pico.emitters, ...e } } } });
    }
    try {
      const device = await api.setEmitters(e);
      set({ device });
    } catch (err) {
      toast.error("Couldn't set the lasers and dots", err);
      void get().fetch();
    }
  },
}));

/** Is the simulator demo recording known to exist (so the first-start note can go)? */
export function useSimDemoReady(): boolean {
  // The engine says so (DeviceState.sim_demo_ready, M2); older engines: what this window has seen.
  const known = useDevice((s) => s.device?.sim_demo_ready === true);
  const seen = useDevice((s) => s.simSeen || (s.device?.source === "sim" && s.device.connected));
  const jobDone = useJobs((s) => Object.values(s.jobs).some((j) => isDemoJob(j) && j.state === "done"));
  return known || seen || jobDone;
}

// When the simulator demo job finishes, the device connects itself: refresh and report.
useJobs.subscribe((s, prev) => {
  const jid = useDevice.getState().simJobId;
  if (!jid) return;
  const job = s.jobs[jid];
  const before = prev.jobs[jid];
  if (!job || job === before || isActive(job)) return;
  useDevice.setState({ simJobId: null });
  void useDevice.getState().fetch();
  if (job.state === "done") toast.success("The simulator is ready", "The simulator is connected.");
  else if (job.state === "failed")
    toast.error("Couldn't prepare the simulator", { detail: job.error || job.message || "The job failed.", hint: "Check the engine log, then try again." });
});

/** `[camera] upside_down` (lib/upsideDown.ts): the cameras are mounted upside down, so the app shows its pictures
 * turned, the two panes swapped and its 3D views turned. False until the engine says so. */
export const useUpsideDown = (): boolean => useDevice((s) => s.device?.upside_down === true);

// the 3D views' conversions (three/coords.ts) read it outside React
useDevice.subscribe((s) => setWorldTurned(s.device?.upside_down === true));
