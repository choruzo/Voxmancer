import { useEffect, useRef } from "react";

/**
 * Run ``callback`` immediately and then at a fixed interval while enabled.
 * Ticks are skipped while the tab is hidden and never overlap.
 */
export function usePolling(
  callback: () => void | Promise<void>,
  intervalMs: number,
  enabled = true,
): void {
  const saved = useRef(callback);
  saved.current = callback;
  const busy = useRef(false);

  useEffect(() => {
    if (!enabled) return;
    let stopped = false;
    let timer: number | undefined;

    const tick = async () => {
      if (stopped || document.hidden || busy.current) return;
      busy.current = true;
      try {
        await saved.current();
      } finally {
        busy.current = false;
        if (!stopped) timer = window.setTimeout(tick, intervalMs);
      }
    };

    void tick();
    const onVisible = () => {
      if (!document.hidden) void tick();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      if (timer !== undefined) window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [intervalMs, enabled]);
}
