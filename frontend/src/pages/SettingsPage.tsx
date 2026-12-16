// 设置页(桌面/网页统一,SPA 内路由 /#/settings):
// 将 9 张卡片按使用频次与关注点归为 4 组,并提供顶部分类切换(默认「全部」方便一眼总览,
// 点击分组可快速聚焦到目标配置,避免高频的模型/出片设置被埋在版本与账号之后):
//   · 模型与出片:写作 LLM 渠道 + 生图/生视频/配音配置
//   · 风格与进化:Skill 包定制 + 进化引擎
//   · 外观与安全:主题/桌面偏好 + 登录密码(server) + 应用锁(local)
//   · 用量与关于:Token 统计 + 版本与更新检查
// 桌面能力经 desktop.ts 优雅降级:非桌面(网页)隐藏更新相关 UI。
// 各卡片已拆分到 pages/settings/,本文件只装配容器。
import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { isDesktop } from "../desktop";
import { AboutUpdateCard } from "./settings/AboutUpdateCard";
import { AccountCard } from "./settings/AccountCard";
import { AppLockCard } from "./settings/AppLockCard";
import { ProvidersCard } from "./settings/ProvidersCard";
import { UsageCard } from "./settings/UsageCard";
import { PreferencesCard } from "./settings/PreferencesCard";
import { RenderCard } from "./settings/RenderCard";
import { SkillPacksCard } from "./settings/SkillPacksCard";
import { EvolutionCard } from "./settings/EvolutionCard";

type SectionKey = "all" | "model" | "style" | "prefs" | "about";

const SECTIONS: { key: SectionKey; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "model", label: "模型与出片" },
  { key: "style", label: "风格与进化" },
  { key: "prefs", label: "外观与安全" },
  { key: "about", label: "用量与关于" },
];

export default function SettingsPage() {
  const [section, setSection] = useState<SectionKey>("all");
  const show = (k: Exclude<SectionKey, "all">) => section === "all" || section === k;

  return (
    <div className="settings-page">
      <div className="settings-head">
        <Link to="/" className="linkbtn">← 返回工作台</Link>
        <h1>设置</h1>
      </div>

      <div className="settings-nav" role="tablist" aria-label="设置分组">
        {SECTIONS.map((s) => (
          <button
            key={s.key}
            type="button"
            role="tab"
            aria-selected={section === s.key}
            className={"chip" + (section === s.key ? " on" : "")}
            onClick={() => setSection(s.key)}
          >
            {s.label}
          </button>
        ))}
      </div>

      {show("model") && (
        <section className="settings-group">
          <h2 className="settings-group-title">模型与出片</h2>
          <ProvidersCard />
          <RenderCard />
        </section>
      )}

      {show("style") && (
        <section className="settings-group">
          <h2 className="settings-group-title">风格与进化</h2>
          <SkillPacksCard />
          <EvolutionCard />
        </section>
      )}

      {show("prefs") && (
        <section className="settings-group">
          <h2 className="settings-group-title">外观与安全</h2>
          <PreferencesCard />
          <AccountCard />
          <AppLockCard />
        </section>
      )}

      {show("about") && (
        <section className="settings-group">
          <h2 className="settings-group-title">用量与关于</h2>
          <UsageCard />
          <AboutUpdateCard />
        </section>
      )}

      <div className="settings-foot">
        <a
          href="/docs"
          onClick={(e) => {
            // 桌面壳不处理 target=_blank;交后端用系统浏览器打开
            if (isDesktop()) { e.preventDefault(); api.openLink(`${location.origin}/docs`).catch(() => {}); }
          }}
          target={isDesktop() ? undefined : "_blank"}
          rel="noreferrer"
        >
          API 文档 / OpenAPI →
        </a>
      </div>
    </div>
  );
}
