// 项目列表(作家书房驾驶舱):新建走 /new 创作起步流,支持状态筛选、骨架态、书脊书卡与「更多」收纳菜单
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import * as Dialog from "@radix-ui/react-dialog";
import { api, Project, ProjectTodo, SequelDirection } from "../api";
import TitleSuggest from "../components/TitleSuggest";
import QuickStartGuide from "../components/QuickStartGuide";
import RetrospectiveDialog from "../panels/RetrospectiveDialog";
import { confirmDialog } from "../ui/ConfirmDialog";
import EmptyState from "../ui/EmptyState";
import { toast } from "../ui/Toaster";
import { pollJob, errMsg } from "../pollJob";
import { wizKeys } from "./onboarding/storage";

// 项目状态英文值 → 中文徽标(未知值原样兜底)
const PROJECT_STATUS_CN: Record<string, string> = { draft: "草稿", writing: "连载中" };

type ShelfFilter = "all" | "writing" | "draft" | "finished";

export default function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<ShelfFilter>("all");
  const [menuId, setMenuId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  // 首页驾驶舱(docs/19 中期):跨书聚合「今天该干什么」;失败静默(卡片降级无待办行)
  const [todos, setTodos] = useState<ProjectTodo[]>([]);
  useEffect(() => {
    api.dashboard().then((d) => setTodos(d.projects)).catch(() => undefined);
  }, [projects.length]);
  const nav = useNavigate();

  // 点击页面空白或按 Esc 自动收起书卡「更多」菜单
  useEffect(() => {
    if (menuId === null) return;
    const onDocClick = () => setMenuId(null);
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setMenuId(null); };
    window.addEventListener("click", onDocClick);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("click", onDocClick);
      window.removeEventListener("keydown", onKey);
    };
  }, [menuId]);

  // 整本导入(TXT/DOCX):选文件 + 可改书名,后端解析分卷/章节建为新项目
  const [importOpen, setImportOpen] = useState(false);
  // 导入去向:勾选后导入完成直接进「续写修复」页签(docs/38 书架入口)
  const [importForContinuation, setImportForContinuation] = useState(false);
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importTitle, setImportTitle] = useState("");
  const [importing, setImporting] = useState(false);

  // 开续集(docs/20 同批):基于一部已有作品(系统写的或导入的)开第二部/第三部。
  // 方向走「AI 出 8 张卡 → 选一张/整批重摇 → 可手填覆盖」的选卡模式(同灵感工坊)。
  const [sequelFor, setSequelFor] = useState<Project | null>(null);
  const [sequelTitle, setSequelTitle] = useState("");
  const [sequelDir, setSequelDir] = useState("");
  const [sequelBusy, setSequelBusy] = useState(false);
  const [dirCards, setDirCards] = useState<SequelDirection[] | null>(null);
  const [dirPicked, setDirPicked] = useState<number | null>(null);
  const [dirBusy, setDirBusy] = useState(false);
  const [dirStage, setDirStage] = useState("");
  const seenDirTitlesRef = useRef<string[]>([]);

  // 书级复盘(docs/36):从这部书提炼文风与教训,下一本开书时带上;档位与开关在设置页
  const [retroFor, setRetroFor] = useState<Project | null>(null);

  // 重命名编辑态:editingId 为正在改名的项目
  const [editingId, setEditingId] = useState<number | null>(null);
  const [editTitle, setEditTitle] = useState("");

  useEffect(() => {
    let alive = true;
    setLoading(true);
    api.listProjects()
      .then((list) => { if (alive) setProjects(list); })
      .catch((e) => { if (alive) setErr(errMsg(e)); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, []);

  const shelfStats = useMemo(() => {
    let writing = 0; let draft = 0; let finished = 0; let totalWords = 0;
    for (const p of projects) {
      totalWords += p.total_words ?? 0;
      if (p.finished) finished++;
      else if (p.setup_state || p.status === "draft") draft++;
      else writing++;
    }
    return { writing, draft, finished, totalWords };
  }, [projects]);

  const visibleProjects = useMemo(() => {
    if (filter === "all") return projects;
    if (filter === "finished") return projects.filter((p) => !!p.finished);
    if (filter === "draft") return projects.filter((p) => !p.finished && (!!p.setup_state || p.status === "draft"));
    return projects.filter((p) => !p.finished && !p.setup_state && p.status !== "draft");
  }, [projects, filter]);

  const topTodo = useMemo(
    () => todos.find((t) => !!t.suggestion && projects.some((p) => p.id === t.project_id)),
    [todos, projects],
  );

  function openSequel(p: Project) {
    setSequelFor(p);
    setSequelTitle(`${p.title}·续集`);
    setSequelDir("");
    setDirCards(null);
    setDirPicked(null);
    seenDirTitlesRef.current = [];
    void fetchDirections(p, []);
  }

  async function fetchDirections(p: Project, avoid: string[]) {
    setDirBusy(true); setErr("");
    try {
      const { job_id } = await api.sequelDirectionsAsync(p.id, avoid);
      const r = await pollJob<{ directions: SequelDirection[] }>(job_id, { onStage: setDirStage });
      const cards = r?.directions ?? [];
      setDirCards(cards);
      setDirPicked(null);
      seenDirTitlesRef.current = [...seenDirTitlesRef.current, ...cards.map((c) => c.title)];
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setDirBusy(false);
    }
  }

  function pickDirection(i: number) {
    if (!dirCards) return;
    setDirPicked(i);
    setSequelDir(dirCards[i].desc);
  }

  async function submitSequel() {
    if (!sequelFor) return;
    setSequelBusy(true); setErr("");
    try {
      const r = await api.createSequel(sequelFor.id, {
        title: sequelTitle.trim(),
        direction: sequelDir.trim(),
      });
      toast.ok(`续集《${sequelTitle.trim() || sequelFor.title + "·续集"}》已创建`,
        r.analyze_job_id
          ? "前作分析(前情提要+文风画像)生成中,完成后自动注入;先去大纲铺第二部的蓝图"
          : "前情提要与文风画像已就位,先去大纲铺第二部的蓝图");
      setSequelFor(null); setSequelTitle(""); setSequelDir("");
      setDirCards(null); setDirPicked(null);
      nav(`/project/${r.project_id}`);
    } catch (e) {
      toast.err("开续集失败", errMsg(e));
    } finally {
      setSequelBusy(false);
    }
  }

  async function submitImport() {
    if (!importFile) { setErr("先选一个 .txt / .docx 文件"); return; }
    setImporting(true); setErr("");
    try {
      const r = await api.importBook(importFile, importTitle);
      const gotoContinuation = importForContinuation;
      setImportOpen(false);
      setImportFile(null);
      setImportTitle("");
      setImportForContinuation(false);
      if (gotoContinuation) {
        toast.ok(`已导入《${r.title}》`, `共 ${r.chapters} 章;正在进入续写修复流程`);
        nav(`/project/${r.project_id}/book?tab=continuation`);
      } else {
        toast.ok(`已导入《${r.title}》`, `共 ${r.chapters} 章,可阅读、检索、翻新,或点「开续集」写第二部`);
      }
      const fresh = await api.listProjects();
      setProjects(fresh);
    } catch (e) {
      toast.err("导入失败", errMsg(e));
    } finally {
      setImporting(false);
    }
  }

  function startRename(p: Project) {
    setEditingId(p.id);
    setEditTitle(p.title);
  }

  async function saveRename(id: number) {
    const t = editTitle.trim();
    if (!t) { setErr("标题不能为空"); return; }
    setBusy(true); setErr("");
    try {
      const updated = await api.renameProject(id, t);
      setProjects((ps) => ps.map((p) => (p.id === id ? updated : p)));
      setEditingId(null);
    } catch (e) {
      setErr(errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  async function startDelete(p: Project) {
    setEditingId(null);
    if (p.finished) return; // 完本后已置灰,双保险
    // 拉真实章节数给确认弹层,让用户知道要删掉多少东西
    const count = await api.listChapters(p.id).then((chs) => chs.length).catch(() => null);
    const ok = await confirmDialog({
      title: `删除《${p.title}》?`,
      body: `将删除该项目及全部 ${count ?? "?"} 章正文、大纲、故事圣经,不可恢复。`,
      confirmText: "确认删除",
      danger: true,
    });
    if (!ok) return;
    setBusy(true); setErr("");
    try {
      await api.deleteProject(p.id);
      // 顺路清掉向导的本地缓存(草稿提示文字/候选卡/点火标记):不删的话,
      // 一旦新草稿复用同一 id(老库未跑 AUTOINCREMENT 迁移、库回滚等),
      // 缓存会被灌进新书——「删书重开,提示文字和卡片还是上一次的」
      const k = wizKeys(p.id);
      localStorage.removeItem(k.cache);
      localStorage.removeItem(k.dirty);
      localStorage.removeItem(k.pipe);
      setProjects((ps) => ps.filter((x) => x.id !== p.id));
      toast.ok(`已删除《${p.title}》`);
    } catch (e) {
      toast.err("删除失败", errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  // 完本标记:标完本后重命名/删除置灰,需先取消完本才能操作(防误删误改)
  async function toggleFinished(p: Project) {
    const turningOn = !p.finished;
    if (turningOn) {
      const ok = await confirmDialog({
        title: `标记《${p.title}》为「完本」?`,
        body: "标记后该书的「重命名」「删除」「清空正文」将锁定,需先取消完本才能操作。",
        confirmText: "标记完本",
      });
      if (!ok) return;
    }
    setBusy(true); setErr("");
    try {
      const updated = await api.patchProject(p.id, { finished: turningOn });
      setProjects((ps) => ps.map((x) => (x.id === p.id ? updated : x)));
      toast.ok(turningOn ? "已标记为完本" : "已取消完本",
        turningOn ? "重命名/删除已锁定,如需改动先取消完本" : "已恢复可重命名/删除");
    } catch (e) {
      toast.err("保存失败", errMsg(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="page-head">
        <h1>我的小说</h1>
        {/* 三个工坊的入口在左侧全局导航(ui/Sidebar);这里只留本书创作的主行动 */}
        <div className="actions">
          <button onClick={() => setImportOpen(true)}>导入旧书</button>
          <button className="primary" onClick={() => nav("/new")}>+ 新建小说</button>
        </div>
      </div>

      <QuickStartGuide hasProjects={projects.length > 0} />

      <Dialog.Root open={importOpen} onOpenChange={(open) => { if (!open && !importing) setImportOpen(false); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="dlg-overlay" />
          <Dialog.Content className="dlg-content">
            <Dialog.Title className="dlg-title">导入旧书</Dialog.Title>
            <Dialog.Description className="dlg-body">
              支持 .txt / .docx(≤120MB,约四千万字——千万字体量的超长篇也能整本进)。
              自动识别分卷与章节标题(第X章/序章/番外/后记…),没有章标题就按段落长度切章;
              导入的正文按「已定稿」入库,可直接阅读、检索、跑已有书翻新,也能一键开续集。
            </Dialog.Description>
            <div className="actions mt-2" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <input
                type="file"
                accept=".txt,.docx,.text"
                onChange={(e) => setImportFile(e.target.files?.[0] ?? null)}
              />
              <input
                type="text"
                placeholder="书名(留空用文件名)"
                value={importTitle}
                maxLength={100}
                onChange={(e) => setImportTitle(e.target.value)}
              />
              <label className="muted">
                <input
                  type="checkbox"
                  checked={importForContinuation}
                  onChange={(e) => setImportForContinuation(e.target.checked)}
                />{" "}
                导入后进入「续写修复」(烂尾书补完:诊断→方向→梳理→大纲→样张→连写)
              </label>
              {err && <span className="badge err">{err}</span>}
            </div>
            <div className="dlg-actions">
              <button disabled={importing} onClick={() => setImportOpen(false)}>取消</button>
              <button className="primary" disabled={importing || !importFile} onClick={submitImport}>
                {importing ? "解析导入中…" : "开始导入"}
              </button>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      <Dialog.Root open={!!sequelFor} onOpenChange={(open) => { if (!open && !sequelBusy) setSequelFor(null); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="dlg-overlay" />
          <Dialog.Content className="dlg-content dlg-scroll">
            <Dialog.Title className="dlg-title">开续集 · 承《{sequelFor?.title}》</Dialog.Title>
            <Dialog.Description className="dlg-body">
              新书自动继承这部书的文风倾向、核心梗与人物档案(架构沿用;导入的书由
              AI 依前情起草,可改);前作分析会把<b>前情提要</b>(上一部讲了什么)和
              <b>文风技法画像</b>(怎么写的)注入续集,每章字数按前作实际篇幅对齐。
              先选一个第二部的方向:
            </Dialog.Description>

            {/* 方向卡:AI 依据前作出 8 张,选一张或整批重摇;也可手填覆盖 */}
            {dirBusy ? (
              <div className="muted mt-2">
                <span className="spin spin-sm" /> {dirStage || "AI 正在读前作、出方向"}…
              </div>
            ) : dirCards && dirCards.length > 0 ? (
              <div className="sequel-dirs mt-2">
                {dirCards.map((c, i) => (
                  <button key={i} type="button"
                    className={"sequel-dir" + (dirPicked === i ? " picked" : "")}
                    onClick={() => pickDirection(i)}>
                    <b>{c.title}</b>
                    <span>{c.desc}</span>
                  </button>
                ))}
              </div>
            ) : (
              <div className="muted mt-2">{err || "没出方向卡,可直接手填方向。"}</div>
            )}
            <div className="actions mt-1">
              <button className="btn-sm" disabled={dirBusy}
                title="重新出一批(已出过的方向不会重复)"
                onClick={() => { if (sequelFor) void fetchDirections(sequelFor, seenDirTitlesRef.current); }}>
                {dirBusy ? "生成中…" : "换一批方向"}
              </button>
            </div>

            <div className="actions mt-2" style={{ flexDirection: "column", alignItems: "stretch" }}>
              <input
                type="text"
                placeholder="续集书名"
                value={sequelTitle}
                maxLength={100}
                onChange={(e) => setSequelTitle(e.target.value)}
              />
              <input
                type="text"
                placeholder="方向(点上方卡片带入,或自己写)"
                value={sequelDir}
                maxLength={400}
                onChange={(e) => { setDirPicked(null); setSequelDir(e.target.value); }}
              />
              {err && dirCards && dirCards.length > 0 && <span className="badge err">{err}</span>}
            </div>
            <div className="dlg-actions">
              <button disabled={sequelBusy} onClick={() => setSequelFor(null)}>取消</button>
              <button className="primary" disabled={sequelBusy || !sequelTitle.trim()} onClick={submitSequel}>
                {sequelBusy ? "创建中…" : "创建续集"}
              </button>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>

      {retroFor && (
        <RetrospectiveDialog
          pid={retroFor.id} title={retroFor.title}
          onClose={() => setRetroFor(null)}
        />
      )}

      {/* 作家书房驾驶舱:聚合统计 + 状态筛选 + 今日首条待办快达 */}
      {!loading && projects.length > 0 && (
        <div className="desk-strip">
          <div className="desk-filters" role="tablist" aria-label="按状态筛选书架">
            {([
              ["all", `全部 ${projects.length}`],
              ["writing", `连载中 ${shelfStats.writing}`],
              ["draft", `草稿 ${shelfStats.draft}`],
              ["finished", `完本 ${shelfStats.finished}`],
            ] as [ShelfFilter, string][]).map(([k, label]) => (
              <button
                key={k}
                type="button"
                className={"desk-pill" + (filter === k ? " on" : "")}
                onClick={() => setFilter(k)}
              >
                {label}
              </button>
            ))}
          </div>
          <div className="desk-meta">
            {shelfStats.totalWords > 0 && (
              <span className="muted">累计 {(shelfStats.totalWords / 10000).toFixed(1)} 万字</span>
            )}
            {topTodo && (
              <button
                type="button"
                className="btn-sm desk-todo-quick"
                onClick={() => nav(topTodo.path ?? `/project/${topTodo.project_id}`)}
              >
                今日待办:{topTodo.title} · {topTodo.suggestion} →
              </button>
            )}
          </div>
        </div>
      )}

      {err && !importOpen && !sequelFor && <div className="notice notice-err mb-3">{err}</div>}

      {loading ? (
        <div className="proj-grid" aria-busy="true" aria-label="加载书架中">
          {[0, 1, 2].map((i) => (
            <div key={i} className="proj-card proj-card-skel">
              <div className="proj-spine skel-box" />
              <div className="proj-body">
                <div className="skel-line skel-w60" />
                <div className="skel-line skel-w90" />
                <div className="skel-line skel-w40" />
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="proj-grid">
          {visibleProjects.map((p) => {
            const firstChar = (p.title || "书").trim().charAt(0) || "书";
            const spineCls = "proj-spine" + (p.finished ? " is-done" : p.setup_state ? " is-draft" : "");
            const menuOpen = menuId === p.id;
            return (
              <div key={p.id} className="proj-card">
                <div className={spineCls} aria-hidden="true">
                  <span className="proj-spine-char">{firstChar}</span>
                  {p.finished && <span className="proj-spine-mark">完</span>}
                </div>

                <div className="proj-body">
                  {editingId === p.id ? (
                    <div className="proj-rename">
                      <input
                        type="text"
                        value={editTitle}
                        autoFocus
                        maxLength={100}
                        onChange={(e) => setEditTitle(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") saveRename(p.id);
                          if (e.key === "Escape") setEditingId(null);
                        }}
                      />
                      <div className="actions mt-2">
                        <button className="btn-sm primary" disabled={busy} onClick={() => saveRename(p.id)}>保存</button>
                        <button className="btn-sm" disabled={busy} onClick={() => setEditingId(null)}>取消</button>
                        <TitleSuggest topic={p.topic} genre={p.genre} projectId={p.id} onPick={setEditTitle} />
                      </div>
                    </div>
                  ) : p.setup_state ? (
                    // 未完成起步流的草稿:引导继续
                    <Link to={`/new/${p.id}/${p.setup_state}`} className="proj-main">
                      <h2 className="proj-title">{p.title}
                        <span className="badge badge-draft">创建未完成</span>
                      </h2>
                      <div className="proj-meta">{p.topic || "还没定概念"} · 继续创建 →</div>
                    </Link>
                  ) : (
                    <div className="proj-main-wrap">
                      <Link to={`/project/${p.id}`} className="proj-main">
                        <h2 className="proj-title">{p.title}
                          <span className="badge">{PROJECT_STATUS_CN[p.status] ?? p.status}</span>
                          {p.finished && <span className="badge badge-finished">完本</span>}
                          {p.genre && <span className="badge">{p.genre}</span>}
                        </h2>
                        <div className="proj-meta">
                          {p.topic || "(未填主题)"}
                        </div>
                        <div className="proj-progress">
                          <div className="pp-bar">
                            <div className="pp-fill" style={{
                              width: `${Math.min(100, Math.round(((p.written_chapters ?? 0) / Math.max(1, p.target_chapters)) * 100))}%`,
                            }} />
                          </div>
                          <span className="pp-text">
                            {p.written_chapters ?? 0}/{p.target_chapters} 章
                            {(p.total_words ?? 0) > 0 && ` · ${((p.total_words ?? 0) / 10000).toFixed(1)} 万字`}
                          </span>
                        </div>
                      </Link>
                      {(() => {
                        const todo = todos.find((t) => t.project_id === p.id);
                        if (!todo?.suggestion) return null;
                        return (
                          <button type="button" className="proj-todo"
                            onClick={(e) => { e.stopPropagation(); nav(todo.path ?? `/project/${p.id}`); }}>
                            <span className="badge warn">待办</span> {todo.suggestion} →
                          </button>
                        );
                      })()}
                    </div>
                  )}

                  <div className="proj-actions">
                    {p.setup_state
                      ? <Link to={`/new/${p.id}/${p.setup_state}`} className="proj-go">继续创建 →</Link>
                      : <Link to={`/project/${p.id}`} className="proj-go">继续写作 →</Link>}
                    <div className="proj-more-wrap" onClick={(e) => e.stopPropagation()}>
                      <button
                        type="button"
                        className="btn-sm proj-more-btn"
                        aria-label={`更多操作 · ${p.title}`}
                        aria-expanded={menuOpen}
                        onClick={() => setMenuId(menuOpen ? null : p.id)}
                      >⋯ 更多</button>
                      {menuOpen && (
                        <div className="proj-more-menu" role="menu">
                          {(p.written_chapters ?? 0) > 0 && (
                            <button type="button" role="menuitem"
                              title="基于这部书开续集:继承文风/架构/人物,前情提要自动带进新书"
                              onClick={() => { setMenuId(null); openSequel(p); }}>开续集</button>
                          )}
                          {(p.written_chapters ?? 0) > 0 && (
                            <button type="button" role="menuitem"
                              title="复盘这部书:提炼文风与教训,下一本开书时带上"
                              onClick={() => { setMenuId(null); setRetroFor(p); }}>复盘</button>
                          )}
                          <button type="button" role="menuitem"
                            disabled={p.finished || busy}
                            title={p.finished ? "已完本,需先取消完本才能重命名" : undefined}
                            onClick={() => { setMenuId(null); startRename(p); }}>重命名</button>
                          <button type="button" role="menuitem"
                            disabled={busy}
                            onClick={() => { setMenuId(null); void toggleFinished(p); }}>
                            {p.finished ? "取消完本" : "标完本"}
                          </button>
                          <button type="button" role="menuitem"
                            className={p.finished ? "" : "danger"}
                            disabled={p.finished || busy}
                            title={p.finished ? "已完本,需先取消完本才能删除" : undefined}
                            onClick={() => { setMenuId(null); void startDelete(p); }}>
                            {p.finished ? "已锁定" : "删除"}
                          </button>
                        </div>
                      )}
                    </div>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
      {!loading && !projects.length && (
        <EmptyState>
          还没有项目。点右上角「新建小说」,一句话灵感开始:
          定概念 → 铺蓝图 → 写第一章,全程 AI 铺路、你拍板。
          第一次用可先看 <Link to="/help">「使用指南」</Link>。
        </EmptyState>
      )}
      {!loading && projects.length > 0 && !visibleProjects.length && (
        <EmptyState>
          当前筛选下没有作品。
          <button type="button" className="btn-sm ml-2" onClick={() => setFilter("all")}>查看全部</button>
        </EmptyState>
      )}
    </>
  );
}
