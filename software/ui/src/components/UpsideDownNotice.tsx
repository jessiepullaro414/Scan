import { RotateCw, X } from "lucide-react";
import { useState } from "react";
import { api } from "../api/http";
import { OFFER_DISMISSED_KEY, upsideDownOffer } from "../lib/upsideDown";
import { storage } from "../lib/util";
import { useDevice } from "../store/device";
import { toast } from "../store/toasts";
import { Button, IconButton } from "./ui/Button";

/**
 * The offer to show the pictures upright (`[camera] upside_down`), when the motion sensor says the cameras are
 * mounted upside down and the setting is off (the device state's `upside_down_hint`). Shown once: dismissed, it is
 * not shown again on this computer. It never switches the setting by itself.
 */
export function UpsideDownNotice() {
  const hint = useDevice((s) => s.device?.upside_down_hint ?? null);
  const on = useDevice((s) => s.device?.upside_down === true);
  const [dismissed, setDismissed] = useState(() => storage.get<boolean>(OFFER_DISMISSED_KEY, false));
  const [saving, setSaving] = useState(false);
  const offer = upsideDownOffer(hint, on, dismissed);
  if (!offer) return null;
  const dismiss = () => {
    storage.set(OFFER_DISMISSED_KEY, true);
    setDismissed(true);
  };
  const switchOn = async () => {
    setSaving(true);
    try {
      await api.setCamera({ upside_down: true });
      void useDevice.getState().fetch();
    } catch (e) {
      toast.error("Couldn't change the setting", e);
    } finally {
      setSaving(false);
    }
  };
  return (
    <div role="status" className="flex shrink-0 items-start gap-3 border-b border-accent/30 bg-accent-soft px-4 py-2 text-sm text-fg">
      <RotateCw size={15} className="mt-0.5 shrink-0 text-accent" aria-hidden />
      <div className="min-w-0 flex-1">
        <span className="font-medium">{offer.title}.</span> <span className="text-muted">{offer.text}</span>
      </div>
      <Button size="xs" variant="primary" loading={saving} onClick={() => void switchOn()}>
        {offer.action}
      </Button>
      <IconButton icon={X} label="Dismiss: do not offer it again" size="sm" onClick={dismiss} />
    </div>
  );
}
