// src/continuationApi.ts — 续写修复线(docs/38)API 客户端。
// 对齐 backend/app/api/projects/continuation.py:三道拍板门(方向/大纲/样张)、
// 快速体检档、完整梳理档(预估/启动/进度/续跑)、未来大纲+坑回收覆盖、门禁连写。
import { req } from "./http";

const LLM_TIMEOUT = 900_000; // 与章节生成对齐:长任务一步可到分钟级

export interface Diagnosis {
  split?: {
    chapters?: number;
    total_chars?: number;
    median_words?: number;
    fallback_ratio?: number;
    short_ratio?: number;
    suspicious?: boolean;
  };
  median_words?: number;
  stop_point?: {
    last_chapter?: number;
    tail_chapters?: number[];
    tail_dialogue_ratio?: number;
    median_dialogue_ratio?: number;
    tail_excerpt?: string;
  };
  cast?: { name: string; note: string }[];
  pits_preview?: { desc: string; chapter_hint: number | null }[];
  ending_sense?: string;
  digest_chars?: number;
  at?: string;
}

export interface ScanState {
  status?: "running" | "paused" | "done" | "failed";
  job_id?: string;
  budget_cap?: number | null;
  paused_reason?: string | null;
  started_at?: string;
  finished_at?: string;
  spent?: { tokens: number; cost_cny: number; cost_known: boolean };
}

export interface ScanBatches {
  by_kind?: Record<string, { total: number; done: number; failed: number; pending: number }>;
  failed?: { kind: string; idx: number; error: string }[];
  failed_total?: number;
  spent?: { tokens: number; cost_cny: number; cost_known: boolean };
}

export interface Coverage {
  open_pits: number;
  covered: number;
  missing: { id: number; desc: string; importance: string }[];
  future_chapters: number;
  checked_at?: string;
}

export interface ContinuationState {
  last_chapter: number;
  target_chapters: number;
  direction: { card?: { title: string; desc: string }; pit_priority?: string; target_chapters?: number } | null;
  direction_confirmed: boolean;
  outline_confirmed: boolean;
  sample_confirmed: boolean;
  sample_chapter: number | null;
  diagnosis: Diagnosis | null;
  scan: ScanState | null;
  scan_batches: ScanBatches | null;
  coverage: Coverage;
  busy: { kind: string; stage: string | null }[];
}

export interface Estimate {
  far_windows: number;
  near_chapters: number;
  pit_batches: number;
  total_calls: number;
  prompt_tokens: number;
  completion_tokens: number;
  est_cost_cny: number | null;
  cost_known: boolean;
  suggestion: string;
  per_stage: { stage: string; task: string; calls: number; prompt_tokens: number; completion_tokens: number }[];
}

export interface DirectionCard {
  title: string;
  desc: string;
}

export const continuationApi = {
  state: (pid: number) =>
    req<ContinuationState>("GET", `/api/projects/${pid}/continuation/state`),

  diagnose: (pid: number) =>
    req<{ job_id: string }>("POST", `/api/projects/${pid}/continuation/diagnose-async`, undefined, LLM_TIMEOUT),

  directionCards: (pid: number, avoid: string[]) =>
    req<{ job_id: string }>("POST", `/api/projects/${pid}/continuation/direction-cards-async`, { avoid }, LLM_TIMEOUT),

  saveDirection: (
    pid: number,
    body: { card: { title: string; desc: string } | null; pit_priority: string; target_chapters: number },
  ) =>
    req<{ ok: boolean; resets: boolean }>("PUT", `/api/projects/${pid}/continuation/direction`, body),

  confirmDirection: (pid: number) =>
    req<{ ok: boolean }>("POST", `/api/projects/${pid}/continuation/direction/confirm`, undefined, LLM_TIMEOUT),

  scanEstimate: (pid: number, includeFar: boolean) =>
    req<Estimate>("POST", `/api/projects/${pid}/continuation/scan/estimate`, { include_far: includeFar }),

  scanStart: (pid: number, includeFar: boolean, maxCostCny: number | null) =>
    req<{ job_id: string }>(
      "POST",
      `/api/projects/${pid}/continuation/scan/start-async`,
      { include_far: includeFar, max_cost_cny: maxCostCny },
      LLM_TIMEOUT,
    ),

  scanResume: (pid: number, includeFar: boolean, maxCostCny: number | null) =>
    req<{ job_id: string }>(
      "POST",
      `/api/projects/${pid}/continuation/scan/resume-async`,
      { include_far: includeFar, max_cost_cny: maxCostCny },
      LLM_TIMEOUT,
    ),

  scanCancel: (pid: number) =>
    req<{ ok: boolean }>("POST", `/api/projects/${pid}/continuation/scan/cancel`, undefined, LLM_TIMEOUT),

  outlinePlan: (pid: number) =>
    req<{ job_id: string }>("POST", `/api/projects/${pid}/continuation/outline/plan-async`, undefined, LLM_TIMEOUT),

  outlineConfirm: (pid: number) =>
    req<{ ok: boolean; target_chapters: number }>(
      "POST",
      `/api/projects/${pid}/continuation/outline/confirm`,
      undefined,
      LLM_TIMEOUT,
    ),

  sample: (pid: number) =>
    req<{ job_id: string; chapter_number: number }>(
      "POST",
      `/api/projects/${pid}/continuation/sample-async`,
      undefined,
      LLM_TIMEOUT,
    ),

  sampleConfirm: (pid: number) =>
    req<{ ok: boolean }>("POST", `/api/projects/${pid}/continuation/sample/confirm`, undefined, LLM_TIMEOUT),

  writeQueue: (pid: number, count: number) =>
    req<{ job_id: string; chapter_numbers: number[] }>(
      "POST",
      `/api/projects/${pid}/continuation/write-queue-async`,
      { count },
      LLM_TIMEOUT,
    ),
};
