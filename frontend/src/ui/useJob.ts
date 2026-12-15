// useJob:面板内发起异步长任务的统一钩子。
// 发起 → 进全局任务中心(切走页面也可见)→ 本组件内轮询到完成拿结果。
// 组件卸载只中止"本地等待",任务本身继续在后台跑(任务中心可见)。
import { useCallback, useEffect, useRef } from "react";
import { pollJob } from "../pollJob";
import { useTaskCenter } from "./TaskCenter";

export function useJob() {
  const { track, refresh } = useTaskCenter();
  const abortRef = useRef<AbortController | null>(null);
  const activeCtrls = useRef<Set<AbortController>>(new Set());

  const abortAll = useCallback(() => {
    for (const c of activeCtrls.current) c.abort();
    activeCtrls.current.clear();
    abortRef.current = null;
  }, []);

  useEffect(() => () => abortAll(), [abortAll]);

  /** start: 调 -async 接口拿 job_id;返回任务结果,本地等待被中止时返回 null */
  const run = useCallback(
    async <T,>(
      start: () => Promise<{ job_id: string }>,
      opts?: { kind?: string; onStage?: (stage: string) => void },
    ): Promise<T | null> => {
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      activeCtrls.current.add(ctrl);
      try {
        const { job_id } = await start();
        if (ctrl.signal.aborted) return null;
        track({ job_id, kind: opts?.kind ?? "job" });
        const result = await pollJob<T>(job_id, {
          signal: ctrl.signal,
          onStage: opts?.onStage,
        });
        return ctrl.signal.aborted ? null : result;
      } finally {
        activeCtrls.current.delete(ctrl);
        if (abortRef.current === ctrl) abortRef.current = null;
        refresh();
      }
    },
    [track, refresh],
  );

  return { run, abortRef, abortAll };
}
