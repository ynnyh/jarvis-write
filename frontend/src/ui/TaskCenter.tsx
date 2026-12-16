// 全局任务中心:轮询 /api/jobs 汇总当前用户所有后台任务,
// 顶栏角标常驻可感知,抽屉看进度;任意页面发起的长任务都在这里可见。
import {
  createContext, ReactNode, useCallback, useContext, useEffect, useRef, useState,
} from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { errMsg } from "../pollJob";
import { confirmDialog } from "./ConfirmDialog";
import { toast } from "./Toaster";

export interface BgJob {
  job_id: string;
  kind: string;
  status: "running" | "done" | "error";
  stage: string;
  error?: string | null;
  /** 服务端解析的归属(docs/20);旧任务为空 → 平铺回退 */
  project_id?: number | null;
  chapter_number?: number | null;
  /** 本次任务的 token 总账(Phase 4.2);无记录为空 */
  tokens?: { prompt: number; completion: number; calls: number } | null;
}

interface TaskCenterValue {
  jobs: BgJob[];
  running: BgJob[];
  /** 发起长任务后调用,立刻把任务塞进列表并加速轮询 */
  track: (job: Pick<BgJob, "job_id" | "kind">) => void;
  refresh: () => void;
  /** 「实时正文」窗当前盯着哪个任务(null = 自动跟最新在跑的那个) */
  liveJobId: string | null;
  focusLive: (jobId: string | null) => void;
}

const Ctx = createContext<TaskCenterValue>({
  jobs: [], running: [], track: () => {}, refresh: () => {},
  liveJobId: null, focusLive: () => {},
});

export const useTaskCenter = () => useContext(Ctx);

/** kind → 人话标签(chapter-3-5 → 「第 5 章生成」) */
export function jobLabel(kind: string): string {
  if (/^chapter-\d+-queue$/.test(kind)) return "连写队列";
  let m = kind.match(/^chapter-\d+-(\d+)$/);
  if (m) return `第 ${m[1]} 章生成`;
  m = kind.match(/^re-extract-\d+-(\d+)$/);
  if (m) return `第 ${m[1]} 章一致性同步`;
  m = kind.match(/^polish-\d+-(\d+)$/);
  if (m) return `第 ${m[1]} 章润色`;
  if (kind.startsWith("polish-segment")) return "选段润色";
  if (kind.startsWith("architecture-")) return "架构生成";
  if (kind.startsWith("blueprint-")) return "蓝图生成";
  m = kind.match(/^impact-\d+-(\d+)$/);
  if (m) return `第 ${m[1]} 章影响分析`;
  if (kind.startsWith("cascade-")) return "级联重生成";
  if (kind.startsWith("directive-")) return "指令改分析";
  if (kind.startsWith("synopsis-")) return "简介生成";
  m = kind.match(/^review-\d+-(\d+)$/);
  if (m) return `第 ${m[1]} 章主编评分`;
  m = kind.match(/^proofread-\d+-(\d+)$/);
  if (m) return `第 ${m[1]} 章校对`;
  if (kind.startsWith("inspire-refine")) return "概念改写";
  if (kind.startsWith("inspire")) return "灵感方案";
  // 短片三线(mood/play/free)共用 clips-* 任务 kind:生成三本子 / 单条重拍分镜
  if (kind.startsWith("clips-gen-")) return "短片·产出本子";
  if (kind.startsWith("clips-reexp-")) return "短片·重拍分镜";
  // 新开书链路与全工坊中文标签(消除英文 slug 裸露)
  if (kind.startsWith("sample-chain-")) return "开书·样稿试读链";
  if (kind.startsWith("full-chain-")) return "开书·全书铺链";
  if (kind.startsWith("arch-layer-")) return "架构·分层生成";
  if (kind.startsWith("skeleton-")) return "故事骨架生成";
  if (kind.startsWith("pave-")) return "分段蓝图铺章";
  if (kind.startsWith("revise-annotated-")) return "按批注定点改";
  if (kind.startsWith("marks-revise-")) return "全书批修";
  if (kind.startsWith("refresh-")) return "旧书批量翻新";
  if (kind.startsWith("setting-scan-") || kind.startsWith("setting-patch-")) return "设定级联更新";
  if (kind.startsWith("sequel-")) return "续集前作分析";
  if (kind.startsWith("promo-")) return "宣传片工坊";
  if (kind.startsWith("birthday-")) return "生日祝福工坊";
  if (kind.startsWith("anime-")) return "动画短剧工坊";
  if (kind.startsWith("series-")) return "系列短片工坊";
  if (kind.startsWith("drama-")) return "漫剧工坊";
  if (kind.startsWith("creative-")) return "参考方向分析";
  if (kind.startsWith("render:")) return "本站出片渲染";
  if (kind.startsWith("submission-")) return "投稿大纲生成";
  return kind;
}

const IDLE_MS = 15000;   // 无任务时慢轮询
const ACTIVE_MS = 3000;  // 有任务在跑时快轮询

export function TaskCenterProvider({ children, enabled }: { children: ReactNode; enabled: boolean }) {
  const [jobs, setJobs] = useState<BgJob[]>([]);
  const [liveJobId, setLiveJobId] = useState<string | null>(null);
  const timerRef = useRef<ReturnType<typeof setTimeout>>();
  const stoppedRef = useRef(false);
  const jobsRef = useRef<BgJob[]>([]);
  // 记下上一轮已知的运行态任务:状态跃迁到 error 时全局弹 toast,切走页面也不再静默失败
  const prevStatusRef = useRef<Map<string, BgJob["status"]>>(new Map());
  useEffect(() => { jobsRef.current = jobs; }, [jobs]);

  const poll = useCallback(async () => {
    try {
      const r = await api.myJobs(true);
      const next = r.jobs as BgJob[];
      const prev = prevStatusRef.current;
      for (const j of next) {
        const old = prev.get(j.job_id);
        if (old === "running" && j.status === "error") {
          toast.err(`${jobLabel(j.kind)}失败`, j.error || "请打开任务中心查看原因");
        }
      }
      prevStatusRef.current = new Map(next.map((j) => [j.job_id, j.status]));
      setJobs(next);
    } catch {
      // 轮询失败静默,下轮再试(未登录/网络抖动都会走到这)
    }
  }, []);

  const scheduleNext = useCallback((delayMs: number) => {
    clearTimeout(timerRef.current);
    if (stoppedRef.current) return;
    const arm = (ms: number) => {
      clearTimeout(timerRef.current);
      if (stoppedRef.current) return;
      timerRef.current = setTimeout(async () => {
        if (stoppedRef.current) return;
        await poll();
        if (stoppedRef.current) return;
        const anyRunning = jobsRef.current.some((j) => j.status === "running");
        arm(anyRunning ? ACTIVE_MS : IDLE_MS);
      }, ms);
    };
    arm(delayMs);
  }, [poll]);

  useEffect(() => {
    if (!enabled) {
      stoppedRef.current = true;
      clearTimeout(timerRef.current);
      prevStatusRef.current.clear();
      setJobs([]);
      return;
    }
    stoppedRef.current = false;
    void (async () => {
      await poll();
      if (stoppedRef.current) return;
      const anyRunning = jobsRef.current.some((j) => j.status === "running");
      scheduleNext(anyRunning ? ACTIVE_MS : IDLE_MS);
    })();
    return () => { stoppedRef.current = true; clearTimeout(timerRef.current); };
  }, [enabled, poll, scheduleNext]);

  const track = useCallback((job: Pick<BgJob, "job_id" | "kind">) => {
    prevStatusRef.current.set(job.job_id, "running");
    setJobs((js) =>
      js.some((j) => j.job_id === job.job_id)
        ? js
        : [...js, { ...job, status: "running", stage: "排队中" }],
    );
    setLiveJobId(job.job_id);  // 实时正文窗跟上刚发起的这个任务
    // 复用统一调度器加速下一轮(消除并发重复 setTimeout 泄漏)
    scheduleNext(500);
  }, [scheduleNext]);

  const running = jobs.filter((j) => j.status === "running");
  return (
    <Ctx.Provider
      value={{ jobs, running, track, refresh: poll, liveJobId, focusLive: setLiveJobId }}
    >
      {children}
    </Ctx.Provider>
  );
}

/** 顶栏角标 + 下拉任务抽屉 */
export function TaskCenterBadge() {
  const { jobs, running, focusLive, refresh } = useTaskCenter();
  const nav = useNavigate();
  const [open, setOpen] = useState(false);
  const recent = [...jobs].reverse().slice(0, 12);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);
  if (!jobs.length) return null;

  function targetPathOf(j: BgJob): string | null {
    if (j.project_id) {
      if (j.chapter_number) return `/project/${j.project_id}/write?ch=${j.chapter_number}`;
      if (j.kind.startsWith("drama-")) return `/project/${j.project_id}/book?tab=drama`;
      if (j.kind.startsWith("refresh-")) return `/project/${j.project_id}/book?tab=refresh`;
      return `/project/${j.project_id}`;
    }
    return null;
  }

  async function stopJob(jobId: string) {
    const ok = await confirmDialog({
      title: "终止这个任务?",
      body: "进行中的模型调用会立刻掐断;已消耗的 token 不退,半成品不会保存。连写队列会整条停止。",
      confirmText: "终止",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.cancelJob(jobId);
      toast.ok("已请求终止", "任务正在停止");
      await refresh();
    } catch (e) {
      toast.err("终止失败", errMsg(e));
    }
  }

  return (
    <div className="tc-wrap">
      <button
        className={"tc-badge" + (running.length ? " busy" : "")}
        onClick={() => setOpen(!open)}
        title="后台任务"
      >
        {running.length ? <span className="spin" /> : "✓"}
        <span>{running.length ? `${running.length} 个任务` : "任务"}</span>
      </button>
      {open && (
        <>
          {/* 点空白处或 Esc 关闭(移除 onMouseLeave 秒关,鼠标悬停看完整报错不弹回) */}
          <div className="tc-backdrop" onClick={() => setOpen(false)} />
          <div className="tc-drawer">
            {recent.map((j) => {
              const stageText = j.status === "error" ? (j.error || "失败") : j.stage;
              const goPath = targetPathOf(j);
              // 连写队列进度:stage 形如「[3/13] 第 5 章:…」→ 抽出分子分母画进度条
              const qm = j.kind.endsWith("-queue")
                ? (j.stage || "").match(/^\[(\d+)\/(\d+)\]/)
                : null;
              return (
                <div key={j.job_id} className={"tc-item " + j.status}>
                  {goPath ? (
                    <button
                      type="button"
                      className="linkish tc-label"
                      title="跳转到该任务所属页面"
                      onClick={() => { nav(goPath); setOpen(false); }}
                    >
                      {jobLabel(j.kind)}{j.project_id ? ` · 书#${j.project_id}` : ""}
                    </button>
                  ) : (
                    <span className="tc-label">{jobLabel(j.kind)}</span>
                  )}
                  {/* 桌面单行省略,完整文本悬浮可见;移动端 CSS 放行折行 */}
                  <span className="tc-stage" title={stageText}>
                    {j.status === "running" && <span className="spin" />}
                    {stageText}
                  </span>
                  {qm && (
                    <span className="tc-progress" title={`队列进度 ${qm[1]}/${qm[2]}`}>
                      <span style={{ width: `${(Number(qm[1]) / Number(qm[2])) * 100}%` }} />
                    </span>
                  )}
                  {/* 成本透明(Phase 4.2):完结任务显示本次 token 总账 */}
                  {j.status !== "running" && j.tokens && (
                    <span className="tc-tokens" title={`${j.tokens.calls} 次调用 · 上行 ${j.tokens.prompt} / 下行 ${j.tokens.completion} tokens`}>
                      {((j.tokens.prompt + j.tokens.completion) / 1000).toFixed(1)}k tok
                    </span>
                  )}
                  {/* 在跑的任务可以直接盯着看模型写字(实时正文窗),或就地终止 */}
                  {j.status === "running" && (
                    <>
                      <button
                        className="tc-live-btn"
                        title="看模型正在写什么"
                        onClick={() => { focusLive(j.job_id); setOpen(false); }}
                      >
                        看正文
                      </button>
                      <button
                        className="tc-live-btn"
                        title="终止这个任务(立刻掐断模型调用)"
                        onClick={() => stopJob(j.job_id)}
                      >
                        终止
                      </button>
                    </>
                  )}
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
