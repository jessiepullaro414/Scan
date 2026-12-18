/**
 * calkeep (2026-12-17): what a scan lacks when part of the calibration is missing (`CalibrationInfo.missing`, the
 * engine's words). Before Start the Scan page says it in a box that cannot be missed, with the Setup step that
 * calibrates it; scanning anyway stays possible. While scanning, a short chip keeps saying it.
 */
import type { CalibMissing, DeviceState } from "../api/types";

export type MissingView = {
  /** The box's title. */
  title: string;
  /** The engine's sentences, one per part. */
  lines: string[];
  /** One button per part, to its Setup step. */
  actions: { label: string; step: "lasers" | "imu" }[];
  /** That Start still works. */
  then: string;
  /** The chips while scanning. */
  chips: string[];
};

const ACTION: Record<CalibMissing["part"], string> = {
  lasers: "Calibrate the lasers (step 5)",
  imu: "Calibrate the motion sensor (step 6)",
};
const CHIP: Record<CalibMissing["part"], string> = {
  lasers: "No laser points: lasers not calibrated",
  imu: "Motion sensor not calibrated",
};

export function calibMissing(device: DeviceState | null | undefined): CalibMissing[] {
  if (!device?.connected || !device.calibration?.loaded) return [];
  return (device.calibration.missing ?? []).filter((m) => m && (m.part === "lasers" || m.part === "imu"));
}

export function missingView(missing: CalibMissing[]): MissingView | null {
  if (!missing.length) return null;
  const lasers = missing.find((m) => m.part === "lasers");
  const imu = missing.some((m) => m.part === "imu");
  // every laser missing: the engine's sentence starts "The lasers are"; else it names the missing ones
  const all = !!lasers && lasers.text.startsWith("The lasers are");
  const title = lasers
    ? imu
      ? all
        ? "The lasers and the motion sensor are not calibrated"
        : "Part of the laser calibration and the motion sensor calibration are missing"
      : all
        ? "The lasers are not calibrated"
        : "Part of the laser calibration is missing"
    : "The motion sensor is not calibrated";
  return {
    title,
    lines: missing.map((m) => m.text),
    actions: missing.map((m) => ({ label: ACTION[m.part], step: m.step })),
    then: "You can still scan: press Start to scan without it.",
    // with some lasers calibrated the scan still gets laser points from them
    chips: missing.map((m) => (m.part === "lasers" && !all ? "Some lasers not calibrated" : CHIP[m.part])),
  };
}
