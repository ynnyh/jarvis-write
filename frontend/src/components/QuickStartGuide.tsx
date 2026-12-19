// 新手三步极简前置引导卡片(可随时关闭,记住在 localStorage):
// 帮第一次打开藏山的作者一眼看懂:① 配模型 → ② 一句话开书 → ③ 写完一键出漫剧,
// 不必在几十个设置和工坊页里迷路。
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api } from "../api";
import { toast } from "../ui/Toaster";
import { errMsg } from "../pollJob";

const STORAGE_KEY = "jarvis-write.quickstart.dismissed.v1";

export default function QuickStartGuide({ hasProjects }: { hasProjects: boolean }) {
  const nav = useNavigate();
  const [dismissed, setDismissed] = useState<boolean>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) === "1";
    } catch {
      return false;
    }
  });
  const [llmReady, setLlmReady] = useState<boolean | null>(null);
  const [seeding, setSeeding] = useState(false);

  useEffect(() => {
    if (dismissed || typeof api.health !== "function") return;
    let alive = true;
    api
      .health()
      .then((h) => {
        if (!alive) return;
        const providers = h?.providers;
        const ok = Boolean(
          providers && Object.values(providers).some((v) => Boolean(v)),
        );
        setLlmReady(ok);
      })
      .catch(() => {
        if (alive) setLlmReady(null);
      });
    return () => {
      alive = false;
    };
  }, [dismissed]);

  if (dismissed) return null;

  function dismiss() {
    setDismissed(true);
    try {
      localStorage.setItem(STORAGE_KEY, "1");
    } catch {
      /* ignore */
    }
  }

  async function openDemoBook() {
    if (typeof api.seedDemoBook !== "function") return;
    setSeeding(true);
    try {
      const r = await api.seedDemoBook();
      toast.ok(r.created ? "已创建示范书" : "已打开示范书", `正在进入《${r.title}》`);
      nav(`/project/${r.project_id}/write?ch=1`);
    } catch (e) {
      toast.err("示范书打开失败", errMsg(e));
    } finally {
      setSeeding(false);
    }
  }

  return (
    <div className="card mb-3" data-testid="quickstart-guide">
      <div className="card-head mb-2">
        <b>3 步上手藏山</b>
        <span className="muted">不用研究复杂设置，按顺序点这三步就能开始写书与出片</span>
        <span className="grow" />
        <button className="btn-sm primary" disabled={seeding} onClick={() => void openDemoBook()}>
          {seeding ? "准备中…" : "免 Key 看示范书"}
        </button>
        <button className="btn-sm" onClick={dismiss}>
          不再显示
        </button>
      </div>
      <div className="quickstart-grid">
        <div className="notice quickstart-card">
          <div>
            <div className="quickstart-card-title">
              <b>① 填一个 AI 模型 Key</b>
              {llmReady === true && <span className="badge ok">已就绪</span>}
              {llmReady === false && <span className="badge warn">待配置</span>}
            </div>
            <div className="quickstart-card-desc">
              DeepSeek / Claude / OpenAI 兼容中转站任选一家，填完即可开工。
            </div>
          </div>
          <div className="quickstart-card-foot">
            <button className="btn-sm" onClick={() => nav("/settings")}>
              {llmReady ? "查看模型设置" : "去配模型 →"}
            </button>
          </div>
        </div>

        <div className="notice quickstart-card">
          <div>
            <div className="quickstart-card-title">
              <b>② 一句话开书并生成首章</b>
              {hasProjects && <span className="badge ok">已有作品</span>}
            </div>
            <div className="quickstart-card-desc">
              输入脑洞或导入旧书，系统自动搭架构、人物卡与防吃书圣经。
            </div>
          </div>
          <div className="quickstart-card-foot">
            <button className="btn-sm primary" onClick={() => nav("/new")}>
              立即新建小说 →
            </button>
          </div>
        </div>

        <div className="notice quickstart-card">
          <div>
            <div className="quickstart-card-title">
              <b>③ 一键转漫剧 / 短视频</b>
            </div>
            <div className="quickstart-card-desc">
              定稿章直接切集、拆分镜、批量渲染并导出成片或剪映实体草稿。
            </div>
          </div>
          <div className="quickstart-card-foot">
            <button className="btn-sm" onClick={() => nav("/original-drama")}>
              进入漫剧工坊 →
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
