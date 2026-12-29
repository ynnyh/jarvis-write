// 续写修复线(docs/38):烂尾书逆向梳理、大纲补全与门禁续写。
// 六步流程卡:①快速体检(诊断卡) → ②续写方向(拍板①) → ③完整梳理(喂表,预估先行)
// → ④未来大纲(坑回收覆盖硬门,拍板②) → ⑤样张过目(拍板③) → ⑥门禁连写。
// 防翻车纪律(docs/38 §4.1):梳理预估先行/断点续跑/硬预算暂停;三拍板齐全才放连写。
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  continuationApi,
  ContinuationState,
  DirectionCard,
  Estimate,
} from "../continuationApi";
import { errMsg } from "../pollJob";
import { useJob } from "../ui/useJob";
import { toast } from "../ui/Toaster";
import { ConfirmGate } from "../ui/confirmKit";
import { confirmDialog } from "../ui/ConfirmDialog";

interface Props { pid: number }

export default function ContinuationPanel({ pid }: Props) {
  const { run: runJob } = useJob();
  const [state, setState] = useState<ContinuationState | null>(null);
  const [busy, setBusy] = useState("");
  const [stage, setStage] = useState("");
  const [err, setErr] = useState("");

  // 方向编辑态
  const [cards, setCards] = useState<DirectionCard[] | null>(null);
  const [picked, setPicked] = useState<DirectionCard | null>(null);
  const [targetChapters, setTargetChapters] = useState(30);
  const [pitPriority, setPitPriority] = useState("");
  // 梳理配置态
  const [est, setEst] = useState<Estimate | null>(null);
  const [maxCost, setMaxCost] = useState("");
  const [queueCount, setQueueCount] = useState(5);

  const loadState = useCallback(() => {
    continuationApi.state(pid)
      .then((s) => {
        setState(s);
        if (s.direction) {
          setPicked(s.direction.card ?? null);
          setTargetChapters(s.direction.target_chapters ?? 30);
          setPitPriority(s.direction.pit_priority ?? "");
        }
      })
      .catch((e) => setErr(errMsg(e)));
  }, [pid]);
  useEffect(() => { loadState(); }, [loadState]);

  function withBusy(label: string, fn: () => Promise<void>) {
    return async () => {
      setBusy(label); setErr(""); setStage("");
      try { await fn(); } finally { setBusy(""); setStage(""); }
    };
  }

  // ---- ① 快速体检 ----
  const runDiagnose = withBusy("快速体检中", async () => {
    await runJob(() => continuationApi.diagnose(pid), { kind: "续写体检", onStage: setStage });
    toast.ok("诊断完成", "已生成前情提要与文风画像,看一眼再决定要不要梳理全书");
    loadState();
  });

  // ---- ② 方向卡 ----
  const runCards = withBusy("AI 出结局方向中", async () => {
    const res = await runJob<{ cards: DirectionCard[] }>(
      () => continuationApi.directionCards(pid, (cards ?? []).map((c) => c.title)),
      { kind: "结局方向卡", onStage: setStage },
    );
    if (res?.cards?.length) { setCards(res.cards); setPicked(res.cards[0]); }
  });

  async function saveDirection(confirm: boolean) {
    if (!picked) return;
    try {
      const r = await continuationApi.saveDirection(pid, {
        card: picked,
        pit_priority: pitPriority,
        target_chapters: targetChapters,
      });
      if (r.resets) toast.ok("方向已保存", "下游拍板已重新上锁,确认后继续");
      if (confirm) {
        await continuationApi.confirmDirection(pid);
        toast.ok("拍板①续写方向", "下一步:先完整梳理全书,再生成未来大纲");
      }
      loadState();
    } catch (e) { setErr(errMsg(e)); }
  }

  // ---- ③ 完整梳理 ----
  async function runEstimate() {
    try { setEst(await continuationApi.scanEstimate(pid, true)); } catch (e) { setErr(errMsg(e)); }
  }

  const runScan = (resume: boolean) => withBusy(resume ? "续跑梳理中" : "梳理中", async () => {
    const cap = maxCost.trim() === "" ? null : Number(maxCost);
    const res = await runJob<{ paused: boolean; reason?: string; ledger_pits?: number }>(
      () => resume
        ? continuationApi.scanResume(pid, true, Number.isFinite(cap) ? cap : null)
        : continuationApi.scanStart(pid, true, Number.isFinite(cap) ? cap : null),
      { kind: "续写梳理", onStage: setStage },
    );
    if (!res) return;
    if (res.paused) {
      toast.err("梳理暂停(预算)", res.reason ?? "已达预算上限,加预算后可从断点继续");
    } else {
      toast.ok("梳理完成", `坑台账新增 ${res.ledger_pits ?? 0} 条;前情/圣经/契约已就位`);
    }
    loadState();
  });

  const cancelScan = withBusy("终止中", async () => {
    const ok = await confirmDialog({
      title: "终止梳理?",
      body: "已完成的批次都保留,之后可从断点续跑。",
    });
    if (!ok) return;
    await continuationApi.scanCancel(pid);
    loadState();
  });

  // ---- ④ 未来大纲 ----
  const runOutlinePlan = withBusy("生成未来大纲中", async () => {
    await runJob(() => continuationApi.outlinePlan(pid), { kind: "续写大纲", onStage: setStage });
    toast.ok("未来大纲已生成", "检查坑回收覆盖,补齐缺失的回收位后拍板");
    loadState();
  });

  const confirmOutline = withBusy("拍板大纲中", async () => {
    const ok = await confirmDialog({
      title: "拍板未来大纲?",
      body: "拍板后写作目标章数将顺延,样张与连写都按这份大纲跑;坑回收计划不全时会被拒绝。",
    });
    if (!ok) return;
    try {
      const r = await continuationApi.outlineConfirm(pid);
      toast.ok("拍板②未来大纲", `全书目标章数已顺延到 ${r.target_chapters}`);
      loadState();
    } catch (e) { setErr(errMsg(e)); }
  });

  // ---- ⑤ 样张 ----
  const runSample = withBusy("写样张中", async () => {
    const r = await runJob<{ chapter_number: number; word_count?: number }>(
      () => continuationApi.sample(pid),
      { kind: "续写样张", onStage: setStage },
    );
    if (r) toast.ok(`样张(第 ${r.chapter_number} 章)已生成`, "去写作页读一遍,像不像由你说了算");
    loadState();
  });

  const confirmSample = withBusy("确认样张中", async () => {
    const ok = await confirmDialog({
      title: "确认样张可以代表后续水准?",
      body: "拍板③后连写队列解锁,批量生成的章节将按样张的路线跑;门禁(一致性/字数)仍然全程生效。",
    });
    if (!ok) return;
    try {
      await continuationApi.sampleConfirm(pid);
      toast.ok("拍板③样张", "连写已解锁");
      loadState();
    } catch (e) { setErr(errMsg(e)); }
  });

  // ---- ⑥ 门禁连写 ----
  const runQueue = withBusy("连写排队中", async () => {
    const r = await runJob<{ completed: unknown[]; total: number }>(
      () => continuationApi.writeQueue(pid, queueCount),
      { kind: "续写连写", onStage: setStage },
    );
    if (r) toast.ok(`连写完成 ${r.completed?.length ?? 0}/${r.total} 章`, "被门禁拦下的章会在写作页等处理");
    loadState();
  });

  if (!state) {
    return <div className="card mb-3"><div className="card-desc">{err || "加载中…"}</div></div>;
  }

  const scan = state.scan;
  const scanDone = scan?.status === "done";
  const scanPaused = scan?.status === "paused";
  const scanRunning = state.busy.some((b) => b.kind.startsWith("continuation-scan"));
  const diag = state.diagnosis;
  const coveredAll = (state.coverage?.missing?.length ?? 0) === 0;

  return (
    <div className="refresh-panel">
      <div className="card mb-3">
        <div className="row-between">
          <b>续写修复</b>
          <span className="muted">当前第 {state.last_chapter} 章 · 目标 {state.target_chapters} 章</span>
        </div>
        <div className="card-desc mt-1">
          逆向梳理(前情/圣经/契约/坑台账)→ 拍板方向与大纲 → 样张过目 → 门禁连写。
          三处拍板:方向、大纲、样张;其余自动、门禁兜底。
        </div>
      </div>

      {/* ① 快速体检 */}
      <div className="card mb-3">
        <div className="row-between">
          <b>① 快速体检 {diag ? <span className="muted">· 已诊断</span> : ""}</b>
          <button className="btn-sm" disabled={!!busy} onClick={runDiagnose}>
            {diag ? "重新诊断" : "开始诊断"}
          </button>
        </div>
        <div className="card-desc mt-1">
          分层采样全书,近零成本出:前情提要、人物名册、坑粗筛、文风画像。先看后买单。
        </div>
        {diag && (
          <div className="mt-2">
            {diag.split?.suspicious && (
              <div className="hint">
                ⚠ 切分质量存疑:这本书 {(diag.split.fallback_ratio ?? 0) > 0.95 ? "几乎没有原生章标题" : "超短章偏多"},
                章界是程序切的。不影响梳理,但「章」的边界未必是原书结构。
              </div>
            )}
            {diag.ending_sense && <div className="mt-1">停点判断:{diag.ending_sense}</div>}
            {diag.stop_point?.tail_excerpt && (
              <details className="mt-1">
                <summary className="muted">查看停点正文(最后一章结尾)</summary>
                <pre className="memo-pre">{diag.stop_point.tail_excerpt}</pre>
              </details>
            )}
            {!!diag.pits_preview?.length && (
              <div className="mt-1 muted">坑粗筛 {diag.pits_preview.length} 条(完整梳理后为准)</div>
            )}
          </div>
        )}
      </div>

      {/* ② 续写方向(拍板①) */}
      <div className="card mb-3">
        <div className="row-between">
          <b>② 续写方向</b>
          <ConfirmGate
            confirmed={state.direction_confirmed}
            onConfirm={withBusy("拍板方向中", async () => { await saveDirection(true); })}
            onUnconfirm={async () => {
              await continuationApi.saveDirection(pid, {
                card: picked, pit_priority: pitPriority, target_chapters: targetChapters,
              });
              loadState();
            }}
            confirmTitle="这一版方向我认了"
          />
        </div>
        <div className="card-desc mt-1">AI 出 3 个结局方向兜底,可改可手写;方向一改,大纲/样张拍板自动作废。</div>
        <div className="refresh-actions mt-2">
          <button className="btn-sm" disabled={!!busy || !diag} onClick={runCards}>
            {cards ? "重摇方向卡" : "AI 出方向卡"}
          </button>
          {!diag && <span className="muted">先做①快速体检,方向卡才有的放矢</span>}
        </div>
        {cards && (
          <div className="chapter-pick mt-2">
            {cards.map((c) => (
              <button
                key={c.title}
                className={"pick-chip" + (picked?.title === c.title ? " on" : "")}
                onClick={() => setPicked(c)}
                title={c.desc}
              >
                {c.title}
              </button>
            ))}
            {picked && <div className="hint mt-1">{picked.desc}</div>}
          </div>
        )}
        <div className="mt-2 row-between">
          <label className="muted">续写章数
            <input className="ml-1" type="number" min={1} max={2000} style={{ width: 80 }}
              value={targetChapters} disabled={state.direction_confirmed}
              onChange={(e) => setTargetChapters(Number(e.target.value) || 1)} />
          </label>
          <button className="btn-sm" disabled={!!busy || !picked} onClick={withBusy("保存方向中", async () => { await saveDirection(false); })}>
            保存方向
          </button>
        </div>
        <textarea className="mt-2" rows={2} maxLength={200} placeholder="坑回收优先级(可选):如「灰塔之秘必须收,剑穗可留白」"
          value={pitPriority} disabled={state.direction_confirmed}
          onChange={(e) => setPitPriority(e.target.value)} />
      </div>

      {/* ③ 完整梳理 */}
      <div className="card mb-3">
        <div className="row-between">
          <b>③ 完整梳理 {scanDone ? <span className="muted">· 已完成</span> : scanPaused ? <span className="muted">· 已暂停</span> : ""}</b>
          {scanRunning
            ? <button className="btn-sm" onClick={cancelScan}>终止</button>
            : (
              <button className="btn-sm" disabled={!!busy || !diag} onClick={scan ? runScan(true) : runEstimate}>
                {scanDone ? "重新梳理" : scanPaused ? "断点续跑" : est ? "开始梳理" : "预估成本"}
              </button>
            )}
        </div>
        <div className="card-desc mt-1">
          把旧书反向喂进五张表(前情摘要/章末契约/圣经/伏笔台账/章脉络)——梳理不做,续写会静默缺上下文。
          每批存档,断点续跑;硬预算上限,超了自动停。
        </div>
        {est && !scanDone && (
          <div className="hint mt-2">
            预估:近段 {est.near_chapters} 章 · 远期 {est.far_windows} 窗 · 坑扫描 {est.pit_batches} 批,
            共约 {est.total_calls} 次调用 / {(est.prompt_tokens / 10000).toFixed(1)} 万入 token
            {est.est_cost_cny != null ? ` / 约 ¥${est.est_cost_cny}` : "(模型无定价表,金额不可知)"}
            <div className="mt-1 row-between">
              <label className="muted">预算上限 ¥<input className="ml-1" type="number" min={0} step="0.5" style={{ width: 90 }}
                value={maxCost} onChange={(e) => setMaxCost(e.target.value)} placeholder="不限" /></label>
              <button className="btn-sm" disabled={!!busy} onClick={runScan(false)}>确认开跑</button>
            </div>
          </div>
        )}
        {scanPaused && scan?.paused_reason && <div className="msg-err mt-2">{scan.paused_reason}</div>}
        {scanDone && state.scan_batches && (
          <div className="hint mt-2">
            梳理批次:近段 {state.scan_batches.by_kind?.near?.done ?? 0}/{state.scan_batches.by_kind?.near?.total ?? 0}
            {(state.scan_batches.failed_total ?? 0) > 0 && ` · 失败 ${state.scan_batches.failed_total} 批(续跑自动重试)`}
          </div>
        )}
      </div>

      {/* ④ 未来大纲(拍板②) */}
      <div className="card mb-3">
        <div className="row-between">
          <b>④ 未来大纲(坑回收计划)</b>
          <ConfirmGate
            confirmed={state.outline_confirmed}
            disabled={!coveredAll || !scanDone}
            onConfirm={confirmOutline}
            onUnconfirm={async () => { /* 撤回=回未拍板,重出后重新上锁 */ await continuationApi.saveDirection(pid, {
              card: picked, pit_priority: pitPriority, target_chapters: targetChapters,
            }); loadState(); }}
            confirmTitle={coveredAll ? "这份大纲我认了" : "坑没回收完,不能拍板"}
          />
        </div>
        <div className="card-desc mt-1">
          续写段卷纲 + 逐章章纲 + 每个坑的回收位。覆盖不全不许拍板——这是防「修复变二次烂尾」的硬门。
        </div>
        <div className="mt-2">
          <button className="btn-sm" disabled={!!busy || !state.direction_confirmed || !scanDone} onClick={runOutlinePlan}>
            {state.coverage.future_chapters > 0 ? "重出未来大纲" : "生成未来大纲"}
          </button>
          {!state.direction_confirmed && <span className="muted ml-1">先拍板②方向</span>}
          {state.direction_confirmed && !scanDone && <span className="muted ml-1">先完成③梳理</span>}
        </div>
        {state.coverage.future_chapters > 0 && (
          <div className="mt-2">
            <span className={coveredAll ? "hint" : "msg-err"}>
              坑覆盖:{state.coverage.covered}/{state.coverage.open_pits} · 未来章纲 {state.coverage.future_chapters} 章
              {coveredAll ? " · 可拍板" : " · 缺回收位,重出大纲或在伏笔台账标「放弃」"}
            </span>
            {!coveredAll && (
              <ul className="mt-1">
                {state.coverage.missing.slice(0, 8).map((m) => (
                  <li key={m.id} className="muted">#{m.id} {m.desc}({m.importance})</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>

      {/* ⑤ 样张(拍板③) */}
      <div className="card mb-3">
        <div className="row-between">
          <b>⑤ 样张过目 {state.sample_chapter ? <span className="muted">· 第 {state.sample_chapter} 章</span> : ""}</b>
          <ConfirmGate
            confirmed={state.sample_confirmed}
            disabled={!state.outline_confirmed || !state.sample_chapter}
            onConfirm={confirmSample}
            confirmTitle="这个水准可以代表后续"
          />
        </div>
        <div className="card-desc mt-1">
          按未来大纲写第 {state.last_chapter + 1} 章(完整管线+全套门禁),去写作页读一遍——像不像由你说了算。
        </div>
        <div className="mt-2 row-between">
          <button className="btn-sm" disabled={!!busy || !state.outline_confirmed} onClick={runSample}>
            {state.sample_chapter ? "重写样张" : "写样张"}
          </button>
          {state.sample_chapter && (
            <Link className="muted" to={`/project/${pid}/write`}>去写作页查看第 {state.sample_chapter} 章 →</Link>
          )}
        </div>
      </div>

      {/* ⑥ 门禁连写 */}
      <div className="card mb-3">
        <div className="row-between">
          <b>⑥ 门禁连写</b>
          <button className="btn-sm" disabled={!!busy || !state.sample_confirmed} onClick={runQueue}>
            开跑
          </button>
        </div>
        <div className="card-desc mt-1">
          三拍板齐全才放行;每章过一致性门禁+字数守卫,被拦即停等人工。
        </div>
        <div className="mt-2 row-between">
          <label className="muted">连写章数
            <input className="ml-1" type="number" min={1} max={50} style={{ width: 80 }}
              value={queueCount} onChange={(e) => setQueueCount(Number(e.target.value) || 1)} />
          </label>
          {!state.sample_confirmed && <span className="muted">拍板③后解锁</span>}
        </div>
      </div>

      {err && <div className="msg-err mb-2">{err}</div>}
      {busy && <div className="msg-info mb-2"><span className="spin" />{busy}{stage ? ` · ${stage}` : ""}</div>}
    </div>
  );
}
