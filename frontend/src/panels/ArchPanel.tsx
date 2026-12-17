// 架构工作区:雪花四步产出,四块均可手动编辑,也可整体重生成
// 对生成的架构不满意时,开「架构研讨」和 AI 聊清楚想法 → 蒸馏成额外要求 → 按此重新生成
import { useEffect, useRef, useState } from "react";
import { api, Architecture, DistilledStyleProfile, Project, StyleProfile, Tendency, VoiceCapsule } from "../api";
import { pollJob, errMsg } from "../pollJob";
import TendencySelector from "../components/TendencySelector";
import CardsPanel from "./CardsPanel";
import { confirmDialog } from "../ui/ConfirmDialog";
import { confirmPeakPricing } from "../peakPricing";
import { toast } from "../ui/Toaster";
import { useJobReconnect } from "../hooks/useJobReconnect";
import { useDiscussChat } from "../hooks/useDiscussChat";

// 文风胶囊下拉的分组与顺序:网文类型是主诉求,放最前
const CAPSULE_GROUPS: { cat: VoiceCapsule["category"]; label: string }[] = [
  { cat: "web", label: "网文类型" },
  { cat: "literary", label: "文学名家" },
  { cat: "neutral", label: "通用笔法" },
];

interface Props {
  project: Project; arch: Architecture | null; onChanged: () => Promise<void>; hasContent?: boolean;
  // 重生成架构的代价提示用:现有大纲/正文规模
  outlinesCount?: number; writtenCount?: number;
}

const BLOCKS: { key: keyof Architecture; label: string; hint: string }[] = [
  { key: "core_seed", label: "核心种子", hint: "一句话故事本质:显性冲突 + 潜在危机" },
  { key: "character_dynamics", label: "角色动力学", hint: "每个角色的创伤/追求/渴望/面具/阴影/蜕变" },
  { key: "world_building", label: "世界观", hint: "物理/社会/隐喻三维度" },
  { key: "plot_architecture", label: "情节架构", hint: "三幕式 + 主要伏笔 + 贯穿悬念" },
];

// 创作偏好档案四字段:这本书贯穿全程的创作宪法,注入生成/重写/润色所有环节
const PROFILE_FIELDS: { key: keyof StyleProfile; label: string; ph: string }[] = [
  { key: "style", label: "文风", ph: "如:冷峻克制,多用短句白描,少用形容词" },
  { key: "taboos", label: "禁忌/避雷", ph: "如:不要后宫,不要血腥虐杀,不写主角降智" },
  { key: "audience", label: "读者定位", ph: "如:面向初中生的网文,节奏要快" },
  { key: "other", label: "其他创作主张", ph: "如:每章结尾留反转;对话推动剧情,少旁白" },
];

export default function ArchPanel({ project, arch, onChanged, hasContent, outlinesCount = 0, writtenCount = 0 }: Props) {
  const [form, setForm] = useState<Record<string, string>>({});
  const [dirty, setDirty] = useState(false);
  const [tendency, setTendency] = useState<Tendency>({});
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  // 组件卸载时中止轮询,防止卸载后继续 setState
  const abortRef = useRef<AbortController | null>(null);
  useEffect(() => () => abortRef.current?.abort(), []);

  // 挂载时接回还在跑的架构生成(切走页面再回来),显示进度而非装作没事(抽到 useJobReconnect)。
  useJobReconnect({
    pid: project.id,
    kind: `architecture-${project.id}`,
    busyPrefix: "架构生成中:",
    abortRef,
    setBusy,
    setErr,
    onDone: async () => {
      await onChanged();
      setMsg("架构已生成。下一步:去「大纲」生成章节蓝图。");
    },
  });

  // ---- 架构研讨对话状态(聊清不满意在哪 → 蒸馏出额外要求 → 按此重新生成) ----
  const [discussOpen, setDiscussOpen] = useState(false);
  const [directive, setDirective] = useState(""); // AI 蒸馏出的额外要求
  const discussLogRef = useRef<HTMLDivElement>(null);
  // 单通道研讨循环(乐观发送/失败回退)抽到 useDiscussChat;回复里带回蒸馏出的 directive
  const {
    msgs: discussMsgs, input: discussInput, setInput: setDiscussInput,
    busy: discussing, err: discussErr, send: sendDiscuss,
  } = useDiscussChat(
    (next) => api.discussArchitecture(project.id, next),
    { onReply: (r) => setDirective(r.directive || "") },
  );

  // ---- 创作偏好档案(贯穿全书,注入所有生成环节) ----
  const [profile, setProfile] = useState<StyleProfile>({ style: "", taboos: "", audience: "", other: "", voice_key: "", voice_sample: "" });
  const [profileDirty, setProfileDirty] = useState(false);
  const [profileBusy, setProfileBusy] = useState("");
  const [extracting, setExtracting] = useState(false);
  const [capsules, setCapsules] = useState<VoiceCapsule[]>([]); // 名家/预设文风胶囊下拉选项
  const [voiceExtracting, setVoiceExtracting] = useState(false); // 从已认可章节提取范本中
  const [distilling, setDistilling] = useState(false);
  const [distilled, setDistilled] = useState<{ profile: DistilledStyleProfile; rendered: string } | null>(null);
  // 老书首次进本页:档案为空但有内容时自动提炼一次(只触发一次,避免反复跑)
  const autoExtractRef = useRef(false);

  useEffect(() => {
    if (arch) {
      setForm({
        core_seed: arch.core_seed, character_dynamics: arch.character_dynamics,
        world_building: arch.world_building, plot_architecture: arch.plot_architecture,
      });
      setDirty(false);
    }
  }, [arch]);

  // 载入创作偏好档案;若为空且书里已有内容,自动提炼一次(直接启用,只触发一次)
  useEffect(() => {
    let cancelled = false;
    api.getStyleProfile(project.id)
      .then((p) => {
        if (cancelled) return;
        setProfile(p); setProfileDirty(false);
        const empty = !p.style && !p.taboos && !p.audience && !p.other;
        if (empty && hasContent && !autoExtractRef.current) {
          autoExtractRef.current = true;
          extractProfile(true);
        }
      })
      .catch(() => undefined);
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [project.id, hasContent]);

  // 载入名家/预设文风胶囊(下拉选项)
  useEffect(() => {
    let cancelled = false;
    api.listVoiceCapsules(project.id)
      .then((r) => { if (!cancelled) setCapsules(r.capsules); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [project.id]);

  // 对话流自动滚到底
  useEffect(() => {
    if (discussOpen) discussLogRef.current?.scrollTo(0, discussLogRef.current.scrollHeight);
  }, [discussMsgs, discussing, discussOpen]);

  async function regenerate(withDirective = "") {
    // 覆盖现有架构是重操作:已有架构时二次确认(未保存的手改也会被覆盖)
    const hadArch = !!arch;
    if (arch) {
      // 代价账:重生成架构会连带让现有大纲/正文落到旧架构上
      const impact = [
        outlinesCount ? `${outlinesCount} 章大纲` : "",
        writtenCount ? `${writtenCount} 章正文本体` : "",
      ].filter(Boolean).join("、") || "大纲";
      const ok = await confirmDialog({
        title: withDirective ? "按研讨要求重新生成架构?" : "重新生成整个架构?",
        body: `现有四块内容(含未保存的手动修改)将被 AI 新结果覆盖。重写后,现有 ${impact}将标为「基于旧架构/失配」——可随后重铺蓝图,或清空正文与蓝图重来。`,
        confirmText: "重新生成",
        danger: true,
      });
      if (!ok) return;
    }
    if (!(await confirmPeakPricing(1))) return; // 峰时(官方 ×2)提示:架构生成是整书级重操作,会话内确认一次
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setBusy("架构生成:排队中…"); setErr(""); setMsg("");
    try {
      const { job_id } = await api.generateArchitectureAsync(project.id, tendency, withDirective);
      // 轮询任务进度(雪花四步:种子→角色→世界观→情节)
      await pollJob(job_id, {
        signal: ctrl.signal,
        onStage: (stage) => setBusy(`架构生成中:${stage}`),
      });
      if (ctrl.signal.aborted) return;
      await onChanged();
      setMsg(
        hadArch ? (withDirective
          ? "已按研讨要求重新生成架构。若之前已铺过大纲/写过正文,它们在旧架构上——去「大纲」步骤选择重铺蓝图或清空重来。"
          : "架构已重新生成。若之前已铺过大纲/写过正文,它们在旧架构上——去「大纲」步骤选择重铺蓝图或清空重来。")
          : (withDirective
            ? "已按研讨要求生成架构。下一步:去「大纲」生成章节蓝图。"
            : "架构已生成。下一步:去「大纲」生成章节蓝图。"),
      );
      if (withDirective) setDiscussOpen(false); // 采纳后收起研讨面板
    } catch (e) {
      if (!ctrl.signal.aborted) setErr(errMsg(e));
    } finally { if (!ctrl.signal.aborted) setBusy(""); }
  }

  async function save() {
    setBusy("保存修改…"); setErr(""); setMsg("");
    try {
      await api.patchArchitecture(project.id, form);
      await onChanged();
      setMsg("架构修改已保存(版本+1)。注意:已生成的大纲不会自动变,大幅改动后建议重新生成蓝图。");
      setDirty(false);
    } catch (e) { setErr(errMsg(e)); } finally { setBusy(""); }
  }

  async function saveProfile() {
    setProfileBusy("保存档案…");
    try {
      const p = await api.saveStyleProfile(project.id, profile);
      setProfile(p); setProfileDirty(false);
      toast.ok("创作偏好档案已保存", "后续生成/重写/润色都会遵循这份档案");
    } catch (e) { toast.err("保存失败", errMsg(e)); } finally { setProfileBusy(""); }
  }

  // 档案有未保存手改时,覆盖前先确认(提炼/吸收都会整份替换档案)
  async function confirmOverwriteProfile(): Promise<boolean> {
    if (!profileDirty) return true;
    return confirmDialog({
      title: "偏好档案有未保存的修改",
      body: "继续会整份替换档案,未保存的手动修改将丢失。",
      confirmText: "继续替换",
      danger: true,
    });
  }

  // 把研讨蒸馏出的主张吸收进档案(LLM 归类合并),成功后刷新本地档案
  async function absorbDirective() {
    if (!directive.trim()) return;
    if (!(await confirmOverwriteProfile())) return;
    setProfileBusy("正在把主张整理进档案…");
    try {
      const p = await api.absorbStyleProfile(project.id, directive.trim());
      setProfile(p); setProfileDirty(false);
      toast.ok("已吸收进创作偏好档案", "可在下方档案卡查看/微调");
    } catch (e) { toast.err("吸收失败", errMsg(e)); } finally { setProfileBusy(""); }
  }

  // 从已有内容反向提炼档案(直接启用)。auto=true 为老书首次自动提炼,弹提示让作者知情
  async function extractProfile(showToast: boolean) {
    if (extracting) return;
    if (!(await confirmOverwriteProfile())) return;
    setExtracting(true);
    try {
      const p = await api.extractStyleProfile(project.id);
      setProfile(p); setProfileDirty(false);
      if (showToast) toast.ok("已从你的内容提炼出创作偏好档案", "已自动启用,可在档案卡查看微调");
    } catch (e) {
      if (showToast) toast.err("提炼失败", errMsg(e));
    } finally { setExtracting(false); }
  }

  // 从已认可章节提取一段代表性正文当文风范本(不经 LLM;后端直接落库启用)
  async function extractVoice() {
    if (voiceExtracting) return;
    if (!(await confirmOverwriteProfile())) return;
    setVoiceExtracting(true);
    try {
      const p = await api.extractVoiceSample(project.id);
      setProfile(p); setProfileDirty(false);
      toast.ok("已从已认可章节提取文风范本", "后续生成与「AI 味自愈」都会参照这段笔法");
    } catch (e) { toast.err("提取失败", errMsg(e)); }
    finally { setVoiceExtracting(false); }
  }

  const selectedCapsule = capsules.find((c) => c.key === profile.voice_key);

  return (
    <>
      <div className="card">
        <div className="card-head">
          <h2 className="grow">
            顶层架构 {arch && <span className="badge">v{arch.version}</span>}
            {arch?.concept_stale && <span className="badge warn" style={{ marginLeft: 8 }}>基于旧概念</span>}
          </h2>
          {arch && dirty && (
            <button className="primary" disabled={!!busy} onClick={save}>
              {busy && <span className="spin" />}保存手动修改
            </button>
          )}
        </div>
        {arch?.concept_stale && (
          <div className="card card-warn mt-2">
            <b>⚠ 概念已更换,这份架构还挂在旧概念上</b>
            <div className="card-desc mt-1">
              你换了故事概念,但下面四块仍是按旧概念生成的。建议「重新生成整个架构」按新概念重写;否则后面的大纲/正文会继续沿用旧设定。
            </div>
          </div>
        )}
        <div className="card-desc mt-2">
          {arch
            ? "四块内容都可以直接改——这是你的书,AI 只是初稿。改完记得保存。"
            : "还没有架构。选好倾向后点「生成架构」,AI 按雪花写作法四步产出。"}
        </div>
        {!arch && (
          <div className="mt-3">
            <TendencySelector node="outline" value={tendency} onChange={setTendency} compact />
            <button className="primary mt-2" disabled={!!busy} onClick={() => regenerate()}>
              {busy && <span className="spin" />}生成架构
            </button>
          </div>
        )}
        {busy && <div className="muted mt-2">{busy}</div>}
        {msg && <div className="msg-ok mt-2">{msg}</div>}
        {err && <div className="msg-err mt-2">{err}</div>}
      </div>

      <div className="card">
        <div className="card-head">
          <h3 className="grow">创作偏好档案</h3>
          {hasContent && (
            <button disabled={extracting || !!profileBusy} onClick={() => extractProfile(true)}
              title="从概念/架构/简介/正文反向提炼出档案,适合已写好的书">
              {extracting && <span className="spin" />}从已有内容提炼
            </button>
          )}
          {profileDirty && (
            <button className="primary" disabled={!!profileBusy || extracting} onClick={saveProfile}>
              {profileBusy && <span className="spin" />}保存档案
            </button>
          )}
        </div>
        <div className="card-desc">
          这本书贯穿全程的创作宪法——文风、禁忌、读者定位。填了之后,生成、重写、润色、大纲、架构每个环节都会高优先级遵循。已写好的书可点「从已有内容提炼」自动归纳;和 AI 研讨时聊出的主张,也能一键吸收进来。
        </div>
        {extracting && <div className="muted mt-2"><span className="spin" />正在从你的内容提炼档案(约半分钟)…</div>}
        <div className="mt-3">
          {PROFILE_FIELDS.map((f) => (
            <div key={f.key} className="profile-field">
              <label className="fl">{f.label}</label>
              <textarea
                rows={2}
                placeholder={f.ph}
                value={profile[f.key]}
                onChange={(e) => { setProfile({ ...profile, [f.key]: e.target.value }); setProfileDirty(true); }}
              />
            </div>
          ))}
        </div>
        {profileBusy && <div className="muted mt-2">{profileBusy}</div>}
      </div>

      {/* 文风范本:去 AI 腔的「正向锚」——给生成/自愈一个具体的模仿对象 */}
      <div className="card">
        <div className="card-head">
          <h3 className="grow">文风范本 <span className="hint">· 去 AI 腔的正向锚</span></h3>
          {hasContent && (
            <button disabled={voiceExtracting || !!profileBusy} onClick={extractVoice}
              title="从已认可章节取一段代表性正文当范本,让生成/自愈学你认可的笔法">
              {voiceExtracting && <span className="spin" />}从已认可章节提取
            </button>
          )}
          {profileDirty && (
            <button className="primary" disabled={!!profileBusy || extracting} onClick={saveProfile}>
              {profileBusy && <span className="spin" />}保存
            </button>
          )}
        </div>
        <div className="card-desc">
          给生成和「AI 味自愈」一个具体的模仿对象,是去 AI 腔最有效的一招。可选一位名家/预设笔法,或贴一段你欣赏的范文,或从已认可章节自动提取。范本只影响语感笔法,不改动剧情。
        </div>
        <div className="profile-field mt-3">
          <label className="fl">名家 / 预设笔法</label>
          <select value={profile.voice_key}
            onChange={(e) => { setProfile({ ...profile, voice_key: e.target.value }); setProfileDirty(true); }}>
            <option value="">不指定(用通用去味规则)</option>
            {CAPSULE_GROUPS.map(({ cat, label }) => {
              const group = capsules.filter((c) => c.category === cat);
              if (!group.length) return null;
              return (
                <optgroup key={cat} label={label}>
                  {group.map((c) => (
                    <option key={c.key} value={c.key}>{c.name}</option>
                  ))}
                </optgroup>
              );
            })}
          </select>
          {selectedCapsule && (
            <div className="muted mt-1">
              <span className="badge">风格参考 · 非原作节选</span> {selectedCapsule.directive}
            </div>
          )}
        </div>
        <div className="profile-field mt-3">
          <div style={{ display: "flex", alignItems: "center", gap: 8, marginBottom: 4 }}>
            <label className="fl" style={{ margin: 0 }}>文风范文</label>
            <span className="grow" />
            <button
              className="btn-sm"
              disabled={distilling || (profile.voice_sample || "").trim().length < 100}
              title={(profile.voice_sample || "").trim().length < 100 ? "至少贴入 100 字样文才能提炼" : "按句式/用词/修辞/节奏/距离/语调 6 维提炼仿写指令"}
              onClick={async () => {
                setDistilling(true);
                try {
                  const res = await api.distillStyle(profile.voice_sample || "");
                  setDistilled(res);
                  toast.ok("六维风格卡已提炼", `已识别风格「${res.profile.name}」`);
                } catch (e) {
                  toast.err("风格提炼失败", errMsg(e));
                } finally {
                  setDistilling(false);
                }
              }}
            >
              {distilling ? "提炼中…" : "提炼六维风格卡"}
            </button>
          </div>
          <textarea rows={6}
            placeholder="贴一段你欣赏的文字当范本(3000 字内,建议一两个完整场景),或用右上角「从已认可章节提取」自动填入…"
            value={profile.voice_sample}
            onChange={(e) => { setProfile({ ...profile, voice_sample: e.target.value }); setProfileDirty(true); }} />
          <div className="muted mt-1">{(profile.voice_sample || "").length}/3000 字,超出保存时自动截断</div>
          {distilled && (
            <div className="notice mt-2">
              <div className="card-head mb-1">
                <b>六维风格卡 · {distilled.profile.name}</b>
                <span className="grow" />
                <button
                  className="btn-sm primary"
                  onClick={() => {
                    const merged = [profile.style?.trim(), distilled.rendered.trim()].filter(Boolean).join("\n");
                    setProfile({ ...profile, style: merged });
                    setProfileDirty(true);
                    toast.ok("已写入上方「文风」字段", "记得点「保存档案」生效");
                  }}
                >
                  写入写作风格
                </button>
                <button className="btn-sm" onClick={() => setDistilled(null)}>收起</button>
              </div>
              <div className="muted" style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>
                {distilled.rendered.trim()}
              </div>
            </div>
          )}
        </div>
        {voiceExtracting && <div className="muted mt-2"><span className="spin" />正在从已认可章节提取范本…</div>}
      </div>

      {/* 手法卡紧跟偏好档案:两者都是整书级约束,档案管「写什么」,手法卡管「怎么写」 */}
      <CardsPanel pid={project.id} />

      {arch && (
        <div className="card">
          <div className="card-head">
            <h3 className="grow">对架构不满意?和 AI 聊聊</h3>
            <button className="btn-sm" onClick={() => setDiscussOpen((v) => !v)}>
              {discussOpen ? "收起研讨" : "开始研讨"}
            </button>
          </div>
          <div className="card-desc">
            反复重生成还是不对味,多半是你脑子里的想法没传进去。把哪里不满意、想要什么聊清楚,AI 会整理成明确要求,再按此重新生成——比盲目重来靠谱。
          </div>
          {discussOpen && (
            <div className="arch-discuss mt-3">
              <div className="rd-log" ref={discussLogRef}>
                {discussMsgs.length === 0 && !discussing && (
                  <div className="muted rd-empty">
                    试试:「主角太正派了,我想要个有道德瑕疵的反英雄」「结局别大团圆」「世界观再硬核一点」
                  </div>
                )}
                {discussMsgs.map((m, i) => (
                  <div key={i} className={"rd-msg rd-" + m.role}>
                    <div className="rd-bubble">{m.content}</div>
                  </div>
                ))}
                {discussing && (
                  <div className="rd-msg rd-assistant">
                    <div className="rd-bubble muted"><span className="spin spin-sm" />思考中…</div>
                  </div>
                )}
              </div>
              {directive && (
                <div className="arch-directive">
                  <div className="rp-label">AI 整理出的调整要求(重新生成时会高优先级遵循)</div>
                  <textarea rows={Math.min(10, Math.max(3, directive.split("\n").length + 1))}
                    value={directive} onChange={(e) => setDirective(e.target.value)} />
                  <div className="rp-actions">
                    <button className="primary" disabled={!!busy} onClick={() => regenerate(directive)}>
                      {busy && <span className="spin" />}按这些要求重新生成架构
                    </button>
                    <button disabled={!!profileBusy} onClick={absorbDirective}
                      title="把这些主张沉淀进创作偏好档案,后续所有章节都会遵循">
                      {profileBusy && <span className="spin" />}存进偏好档案
                    </button>
                    <button disabled={!!busy} onClick={() => setDirective("")}>清空,继续聊</button>
                  </div>
                </div>
              )}
              <div className="rd-input">
                <textarea
                  rows={2}
                  value={discussInput}
                  placeholder="说说哪里不满意、你想要什么…(Enter 发送,Shift+Enter 换行)"
                  disabled={discussing}
                  onChange={(e) => setDiscussInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendDiscuss(); }
                  }}
                />
                <div className="rp-actions">
                  <button className="primary" disabled={discussing || !discussInput.trim()} onClick={sendDiscuss}>
                    {discussing && <span className="spin" />}发送
                  </button>
                </div>
              </div>
              {discussErr && <div className="msg-err mt-2">{discussErr}</div>}
            </div>
          )}
        </div>
      )}

      {arch && BLOCKS.map((b) => (
        <div key={b.key} className="card arch-block">
          <h3>{b.label} <span className="hint">· {b.hint}</span></h3>
          <textarea
            rows={Math.min(14, Math.max(4, (form[b.key] ?? "").split("\n").length + 1))}
            value={form[b.key] ?? ""}
            onChange={(e) => { setForm({ ...form, [b.key]: e.target.value }); setDirty(true); }}
          />
        </div>
      ))}

      {arch && (
        <div className="card">
          <h3>整体重生成</h3>
          <div className="card-desc">
            对现有架构整体不满意时使用,会覆盖以上四块(版本+1,可在数据库回溯)。若有具体想法,建议先用上方「架构研讨」聊清楚再生成。
          </div>
          <TendencySelector node="outline" value={tendency} onChange={setTendency} compact />
          <button className="danger mt-2" disabled={!!busy} onClick={() => regenerate()}>
            {busy && <span className="spin" />}重新生成整个架构
          </button>
        </div>
      )}
    </>
  );
}
