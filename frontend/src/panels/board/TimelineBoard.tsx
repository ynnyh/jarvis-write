// 时序事实时间线:每条角色轨道把该角色的时序事实画成章节区间条——
// 「第 N 章时他是什么状态」的可视化版(与故事圣经·时间机同源同数据,零 LLM)。
// 区间条采用贪心车道排布(packLanes),同一角色同时段多条事实垂直分行绝不重叠遮挡;
// 点条展示事实详情卡并可一键跳到对应章节(触屏与桌面一致可达)。
import { useEffect, useMemo, useState } from "react";
import { api, FactSpan, FactsTimelineOut } from "../../api";
import { errMsg } from "../../pollJob";

const FACT_TYPE_CN: Record<string, string> = {
  state: "状态", ability: "能力", possession: "持有", relationship: "关系", location: "位置",
};
const IMP_CN: Record<string, string> = { critical: "关键", major: "重要", minor: "次要" };

/** 贪心区间车道排布:按起始章升序放置,重叠的区间自动落到下一条泳道,避免条与条互相遮挡。 */
export function packFactLanes(facts: FactSpan[], maxCh: number): FactSpan[][] {
  const sorted = [...facts].sort((a, b) => {
    if (a.valid_from !== b.valid_from) return a.valid_from - b.valid_from;
    const endA = a.valid_until ?? maxCh;
    const endB = b.valid_until ?? maxCh;
    return endB - endA;
  });
  const lanes: FactSpan[][] = [];
  const laneEnds: number[] = [];
  for (const f of sorted) {
    const end = f.valid_until ?? maxCh;
    let placed = false;
    for (let i = 0; i < laneEnds.length; i++) {
      if (laneEnds[i] < f.valid_from) {
        lanes[i].push(f);
        laneEnds[i] = Math.max(end, f.valid_from);
        placed = true;
        break;
      }
    }
    if (!placed) {
      lanes.push([f]);
      laneEnds.push(Math.max(end, f.valid_from));
    }
  }
  return lanes;
}

function spanRangeText(f: FactSpan): string {
  return f.valid_until != null
    ? `第${f.valid_from}–${f.valid_until}章`
    : `第${f.valid_from}章起,至今有效`;
}

function spanTip(f: FactSpan): string {
  return `${f.content}\n${FACT_TYPE_CN[f.fact_type] ?? f.fact_type} · ${IMP_CN[f.importance] ?? f.importance}\n${spanRangeText(f)}`;
}

const LANE_H = 20;

export default function TimelineBoard({ pid, onGotoChapter }: {
  pid: number; onGotoChapter?: (n: number) => void;
}) {
  const [data, setData] = useState<FactsTimelineOut | null>(null);
  const [err, setErr] = useState("");
  const [typeFilter, setTypeFilter] = useState<string>("all");
  const [picked, setPicked] = useState<{ entityName: string; fact: FactSpan } | null>(null);

  useEffect(() => {
    (async () => {
      setErr("");
      setPicked(null);
      try { setData(await api.factsTimeline(pid)); } catch (e) { setErr(errMsg(e)); }
    })();
  }, [pid]);

  const maxCh = data?.max_chapter ?? 0;
  const types = useMemo(() => {
    const set = new Set<string>();
    (data?.tracks ?? []).forEach((t) => t.facts.forEach((f) => set.add(f.fact_type)));
    return Array.from(set);
  }, [data]);
  const tracks = useMemo(() => {
    const all = data?.tracks ?? [];
    const filtered = typeFilter === "all"
      ? all
      : all
        .map((t) => ({ ...t, facts: t.facts.filter((f) => f.fact_type === typeFilter) }))
        .filter((t) => t.facts.length > 0);
    return filtered.map((t) => ({ ...t, lanes: packFactLanes(t.facts, Math.max(maxCh, 1)) }));
  }, [data, typeFilter, maxCh]);

  return (
    <>
      {err && <div className="msg-err mb-2">{err}</div>}

      <div className="card">
        <div className="card-head">
          <h2>状态时间线</h2>
          <span className="muted">
            时序事实按章节区间分层排布(重叠自动分行不遮挡)——点任意区间条查看详情并可跳转对应章
          </span>
          <div className="grow" />
          <span className="ov-key"><i className="ov-sw" style={{ background: "var(--err)" }} />关键</span>
          <span className="ov-key"><i className="ov-sw" style={{ background: "var(--warn)" }} />重要</span>
          <span className="ov-key"><i className="ov-sw" style={{ background: "var(--text-3)" }} />次要</span>
        </div>

        {types.length > 1 && (
          <div className="chips mt-2">
            <button type="button" className={"chip" + (typeFilter === "all" ? " on" : "")}
              onClick={() => setTypeFilter("all")}>全部类型</button>
            {types.map((t) => (
              <button key={t} type="button"
                className={"chip" + (typeFilter === t ? " on" : "")}
                onClick={() => setTypeFilter(t)}>
                {FACT_TYPE_CN[t] ?? t}
              </button>
            ))}
          </div>
        )}

        {picked && (
          <div className="tl-detail mt-2" data-testid="timeline-detail">
            <div className="tl-detail-main">
              <b>{picked.entityName}</b>
              <span className="badge mute">{FACT_TYPE_CN[picked.fact.fact_type] ?? picked.fact.fact_type}</span>
              <span className="badge mute">{IMP_CN[picked.fact.importance] ?? picked.fact.importance}</span>
              <span className="muted">{spanRangeText(picked.fact)}</span>
              <div className="tl-detail-text">{picked.fact.content}</div>
            </div>
            <div className="actions">
              {onGotoChapter && (
                <button type="button" className="btn-sm primary"
                  onClick={() => onGotoChapter(picked.fact.valid_from)}>
                  去第 {picked.fact.valid_from} 章 →
                </button>
              )}
              <button type="button" className="btn-sm" onClick={() => setPicked(null)}>收起</button>
            </div>
          </div>
        )}

        <div className="ov-scroll mt-2">
          <div className="ov-fs">
            <div className="ov-fs-axis">
              <span className="ov-fs-label" />
              <div className="ov-fs-ticks">
                {Array.from({ length: maxCh }, (_, i) => i + 1).map((n) => {
                  const dense = typeof window !== "undefined" && window.innerWidth <= 640;
                  const step = Math.max(1, Math.ceil(maxCh / (dense ? 8 : 24)));
                  return (
                    <span key={n} className="ov-fs-tick">
                      {n === 1 || n === maxCh || n % step === 0 ? n : ""}
                    </span>
                  );
                })}
              </div>
            </div>
            {tracks.map((t) => {
              const trackHeight = Math.max(1, t.lanes.length) * LANE_H + 6;
              return (
                <div key={t.entity_id} className="ov-fs-row ov-fs-row-top">
                  <span className="ov-fs-label" title={t.name}>
                    {t.name}{t.retired && <span className="muted">(退场)</span>}
                  </span>
                  <div className="ov-fs-track" style={{ height: trackHeight }}>
                    {t.lanes.map((lane, laneIdx) =>
                      lane.map((f, i) => {
                        const end = f.valid_until ?? maxCh;
                        const color = f.importance === "critical" ? "var(--err)"
                          : f.importance === "major" ? "var(--warn)" : "var(--text-3)";
                        const isPicked = picked?.entityName === t.name && picked?.fact === f;
                        return (
                          <button
                            key={`${laneIdx}-${i}`}
                            type="button"
                            className={"ov-fs-bar tl-bar" + (isPicked ? " is-picked" : "")}
                            style={{
                              left: `${((f.valid_from - 1) / Math.max(maxCh, 1)) * 100}%`,
                              width: `${(Math.max(end - f.valid_from + 1, 1) / Math.max(maxCh, 1)) * 100}%`,
                              top: `${laneIdx * LANE_H + 3}px`,
                              height: `${LANE_H - 4}px`,
                              bottom: "auto",
                              background: color,
                            }}
                            title={spanTip(f)}
                            onClick={() => setPicked({ entityName: t.name, fact: f })}
                          >
                            <span className="tl-bar-txt">{f.content}</span>
                          </button>
                        );
                      }),
                    )}
                  </div>
                </div>
              );
            })}
            {data && !tracks.length && (
              <div className="muted">
                {data.tracks.length
                  ? "该类型下暂无事实,换一个类型试试。"
                  : "暂无时序事实。生成章节后自动抽取,或在「故事圣经」手动登记。"}
              </div>
            )}
            {data && data.other_entities_count > 0 && (
              <div className="muted mt-2">
                另有 {data.other_entities_count} 个角色事实较少未成轨道,可在「人物」页签查看。
              </div>
            )}
          </div>
        </div>
      </div>
    </>
  );
}
