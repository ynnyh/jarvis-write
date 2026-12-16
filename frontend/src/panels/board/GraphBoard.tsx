// 关系图谱看板(docs/19 M4):全书人物为节点、关系边为连线,按章节时序滑块看
// 「第 N 章时」的关系状态(Relationship 自带 valid_from/until,天然支持)。
// 手写 SVG 圆形布局,不引图库;支持点节点高亮关联子图 + 右侧人物关系详情卡(移动端无需 hover 也能看关系),
// 按 entity_type 区分节点颜色;pending 边虚线标注。
import { useEffect, useMemo, useState } from "react";
import { api, CharacterCard, CharactersOut } from "../../api";
import { errMsg } from "../../pollJob";

const ENTITY_TYPE_CN: Record<string, string> = {
  character: "人物",
  faction: "势力",
  organization: "势力",
  location: "地点",
  item: "物品",
  artifact: "物品",
};

interface GraphEdge {
  key: string;
  fromId: number;
  toId: number;
  a: { x: number; y: number };
  b: { x: number; y: number };
  label: string;
  pending: boolean;
}

export default function GraphBoard({ pid, onGotoChapter }: {
  pid: number; onGotoChapter?: (n: number) => void;
}) {
  const [data, setData] = useState<CharactersOut | null>(null);
  const [err, setErr] = useState("");
  const [maxChapter, setMaxChapter] = useState(0);
  const [cursor, setCursor] = useState(0);
  const [selectedId, setSelectedId] = useState<number | null>(null);

  useEffect(() => {
    (async () => {
      setErr("");
      setSelectedId(null);
      try {
        const out = await api.characters(pid);
        setData(out);
        const m = Math.max(
          1,
          ...out.characters.flatMap((c) => [
            ...c.appearance_chapters,
            ...c.relations.map((r) => r.valid_from),
          ]),
        );
        setMaxChapter(m);
        setCursor(m);
      } catch (e) { setErr(errMsg(e)); }
    })();
  }, [pid]);

  const nodes = useMemo(() => {
    const chars = data?.characters ?? [];
    const n = chars.length;
    const R = 175;
    const cx = 260; const cy = 260;
    return chars.map((c, i) => {
      const angle = (i / Math.max(n, 1)) * Math.PI * 2 - Math.PI / 2;
      return {
        card: c,
        x: cx + R * Math.cos(angle),
        y: cy + R * Math.sin(angle),
      };
    });
  }, [data]);

  const edges = useMemo(() => {
    const byId = new Map(nodes.map((n) => [n.card.id, n]));
    const out: GraphEdge[] = [];
    for (const c of data?.characters ?? []) {
      for (const r of c.relations) {
        if (cursor < r.valid_from) continue;
        if (r.valid_until !== null && cursor >= r.valid_until) continue;
        const other = data?.characters.find((x) => x.name === r.other_name);
        const na = byId.get(c.id);
        const nb = other ? byId.get(other.id) : undefined;
        if (!na || !nb) continue;
        out.push({
          key: `${c.id}-${r.other_name}-${r.valid_from}`,
          fromId: c.id,
          toId: nb.card.id,
          a: { x: na.x, y: na.y }, b: { x: nb.x, y: nb.y },
          label: r.description, pending: r.status === "pending",
        });
      }
    }
    return out;
  }, [nodes, data, cursor]);

  const selectedCard: CharacterCard | null = useMemo(
    () => (selectedId == null ? null : (data?.characters.find((c) => c.id === selectedId) ?? null)),
    [data, selectedId],
  );

  // 选中节点后,统计与之直连的邻居 id 集合,便于在图上高亮子图、弱化其余节点
  const connectedIds = useMemo(() => {
    if (selectedId == null) return null;
    const s = new Set<number>([selectedId]);
    for (const e of edges) {
      if (e.fromId === selectedId) s.add(e.toId);
      if (e.toId === selectedId) s.add(e.fromId);
    }
    return s;
  }, [selectedId, edges]);

  const selectedRelations = useMemo(() => {
    if (!selectedCard) return [];
    return selectedCard.relations.filter(
      (r) => cursor >= r.valid_from && (r.valid_until === null || cursor < r.valid_until),
    );
  }, [selectedCard, cursor]);

  if (err) return <div className="msg-err">{err}</div>;
  if (!data) return <div className="muted"><span className="spin" />加载人物图谱…</div>;

  return (
    <div className="card">
      <div className="card-head">
        <h2>关系图谱</h2>
        <span className="muted">
          点击任意节点高亮关联关系并查看详情;拖动滑块回看「第 N 章时」的关系网。虚线=待确认。
        </span>
      </div>

      {data.characters.length < 2 ? (
        <div className="muted mt-2">
          圣经人物不足两个,还没有可画的图谱。每写完一章,抽取会自动登记人物与关系——
          写到第 3 章左右,这里会长出第一批连线。
        </div>
      ) : (
        <>
          <div className="graph-slider">
            <span className="muted">第 1 章</span>
            <input type="range" min={1} max={maxChapter} value={cursor}
              onChange={(e) => setCursor(Number(e.target.value))} />
            <span className="muted">第 {maxChapter} 章</span>
            <b className="ml-2">当前:第 {cursor} 章</b>
          </div>

          <div className="graph-layout">
            <div className="graph-stage">
              <svg className="graph-svg" viewBox="0 0 520 520" role="img" aria-label="人物关系图谱">
                {edges.map((e) => {
                  const hit = selectedId != null && (e.fromId === selectedId || e.toId === selectedId);
                  const dim = selectedId != null && !hit;
                  const mx = (e.a.x + e.b.x) / 2;
                  const my = (e.a.y + e.b.y) / 2;
                  return (
                    <g key={e.key}>
                      <line x1={e.a.x} y1={e.a.y} x2={e.b.x} y2={e.b.y}
                        className={"graph-edge" + (e.pending ? " pending" : "") + (hit ? " is-hit" : "") + (dim ? " is-dim" : "")}>
                        <title>{e.label}{e.pending ? "(待确认)" : ""}</title>
                      </line>
                      {hit && e.label && (
                        <text x={mx} y={my - 4} textAnchor="middle" className="graph-edge-label">
                          {e.label.length > 10 ? e.label.slice(0, 10) + "…" : e.label}
                        </text>
                      )}
                    </g>
                  );
                })}
                {nodes.map((n) => {
                  const isSel = selectedId === n.card.id;
                  const isDim = connectedIds != null && !connectedIds.has(n.card.id);
                  return (
                    <g key={n.card.id}
                      className={"graph-node" + (isSel ? " is-selected" : "") + (isDim ? " is-dim" : "")}
                      role="button"
                      tabIndex={0}
                      aria-label={n.card.name}
                      onClick={() => setSelectedId((prev) => (prev === n.card.id ? null : n.card.id))}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelectedId((prev) => (prev === n.card.id ? null : n.card.id));
                        }
                      }}
                    >
                      <circle cx={n.x} cy={n.y} r={isSel ? 19 : 16}
                        className={n.card.retired ? "retired" : ""}
                        data-entity-type={n.card.entity_type}>
                        <title>{n.card.name}:{n.card.profile || "人物"}{n.card.retired ? "(已退场)" : ""}</title>
                      </circle>
                      <text x={n.x} y={n.y + 32} textAnchor="middle">{n.card.name}</text>
                    </g>
                  );
                })}
              </svg>
            </div>

            <aside className="graph-detail" data-testid="graph-detail">
              {selectedCard ? (
                <>
                  <div className="graph-detail-head">
                    <b>{selectedCard.name}</b>
                    <span className="badge mute">
                      {ENTITY_TYPE_CN[selectedCard.entity_type] ?? selectedCard.entity_type}
                    </span>
                    {selectedCard.retired && <span className="badge warn">已退场</span>}
                    <button type="button" className="btn-sm ml-auto" onClick={() => setSelectedId(null)}>取消选中</button>
                  </div>
                  {selectedCard.profile && (
                    <p className="graph-detail-profile">{selectedCard.profile}</p>
                  )}
                  <div className="graph-detail-sec">
                    <div className="graph-detail-k">第 {cursor} 章生效关系（{selectedRelations.length}）</div>
                    {selectedRelations.length === 0 ? (
                      <div className="muted">当前章节暂无登记的对外关系。</div>
                    ) : (
                      <ul className="graph-rel-list">
                        {selectedRelations.map((r, i) => (
                          <li key={i}>
                            <b>→ {r.other_name}</b>：{r.description}
                            {r.status === "pending" && <span className="badge warn ml-2">待确认</span>}
                            <span className="muted ml-2">
                              (第{r.valid_from}章起{r.valid_until != null ? `至第${r.valid_until}章` : ""})
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                  {!!selectedCard.appearance_chapters.length && (
                    <div className="graph-detail-sec">
                      <div className="graph-detail-k">出场章节（点章节直达）</div>
                      <div className="chips">
                        {selectedCard.appearance_chapters.slice(0, 12).map((ch) => (
                          <button key={ch} type="button" className="chip"
                            onClick={() => onGotoChapter?.(ch)}>第{ch}章</button>
                        ))}
                        {selectedCard.appearance_chapters.length > 12 && (
                          <span className="muted">等 {selectedCard.appearance_chapters.length} 章</span>
                        )}
                      </div>
                    </div>
                  )}
                  {onGotoChapter && (
                    <div className="mt-2">
                      <button type="button" className="btn-sm primary"
                        onClick={() => onGotoChapter(selectedCard.appearance_chapters[0] ?? 1)}>
                        跳到首次出场（第 {selectedCard.appearance_chapters[0] ?? 1} 章）→
                      </button>
                    </div>
                  )}
                </>
              ) : (
                <div className="muted">
                  点击左侧图谱中的任意节点，即可高亮其关系网并在这里查看人物档案、关系说明与出场章节（触屏无需悬停）。
                </div>
              )}
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
