<div align="center">

# 藏山 · Cangshan (`jarvis-write`)

**写到 100 章不吃书 · 段落级去 AI 味 · 输入省 70% 费用 · 小说一键脱水转高能漫剧**

[![Latest Release](https://img.shields.io/github/v/release/ynnyh/jarvis-write?style=flat-square&color=33454e&label=Release)](https://github.com/ynnyh/jarvis-write/releases/latest)
[![License](https://img.shields.io/badge/License-Apache--2.0-b08d4f?style=flat-square)](LICENSE)
[![Tests](https://img.shields.io/badge/Tests-2200%2B%20Passed-3d7050?style=flat-square)](#质量回归与测试)
[![Website](https://img.shields.io/badge/Docs-%E5%AE%98%E7%BD%91%E4%B8%8E%E5%9C%A8%E7%BA%BF%E6%BC%94%E7%A4%BA-33454e?style=flat-square)](https://ynnyh.github.io/jarvis-write/)

[English](README_EN.md) · **简体中文** · [🌐 官网与在线文档](https://ynnyh.github.io/jarvis-write/) · [🖥️ 下载 Windows 桌面版](https://github.com/ynnyh/jarvis-write/releases/latest) · [🧩 去 AI 味 Skill](skills/cangshan-deai/SKILL.md) · [🫂 QQ 交流群](#community)

</div>

---

> ⚡ **30 秒免 Key 零门槛体验**：下载 Windows 桌面版打开首页，点击 **「免 Key 看示范书」**，无需填写任何 API Key 即可立即体验完整 3 章精修正文、时序故事圣经、伏笔账本与漫剧爆点体检。
>
> 📖 **在线只读样章**：[直接试读内置长篇《破封纪》](http://111.228.10.230:8080/app/)（公开只读体验账号 `demo` / `demo123456`）；想在线体验生成功能可进文末 [QQ 群](#community) 领邀请码，桌面版单机免登录免邀请码。
>
> 🛍️ **作者小店 · AI 订阅与官渠中转**：[yuehun.aileaderme.top/products](https://yuehun.aileaderme.top/products) —— ChatGPT / Claude / Gemini 会员与官渠中转 API，藏山「模型设置」所需渠道一站配齐。

写长篇小说时，AI 工具真正的痛点从来不是“写不出来”，而是写到几十万字后**人设崩、伏笔丢、大纲改不动、一眼 AI 腔**。

**藏山（jarvis-write）不是又一个套壳聊天生成器**——生成文字的活交给大模型，本项目做的是包在大模型外面的**本地优先控制层**：时序故事圣经管事实、伏笔调度管回收、大纲级联管改动、去 AI 味门禁管文风——**模型只管写字，章法归你**。

> 🎯 **初心：写《剑来》《青山》那样的长篇网文——先「能看」，再「爱看」，终「好看」。**
> 能看是底线（百万字不崩人设、不自相矛盾）；爱看是及格（章章有钩子、大纲随时改得动）；好看是追求（文字有质感、读不出 AI 腔）。详见 [项目愿景](docs/00-overview.md)。

<p align="center">
  <img src="docs/assets/screenshots/demo-tour.gif" alt="藏山实机演示：免 Key 示范书、故事圣经、漫剧爆点体检" width="840">
</p>
<p align="center"><i>真机实录：30 秒逛完「免 Key 示范书 → 正文即界面 → 时序故事圣经 → 漫剧爆点密度体检」（高清 MP4 见官网 <a href="https://ynnyh.github.io/jarvis-write/#demo-video">ynnyh.github.io/jarvis-write</a>）</i></p>

<details>
<summary>📸 查看更多界面截图（工作台 / 理解卡 / 漫剧工坊 / 故事工坊 / 移动端）</summary>

| 正文即界面写作工作台 | 首页 · 我的小说 |
|---|---|
| <img src="docs/assets/screenshots/01-workbench.png" width="420"> | <img src="docs/assets/screenshots/02-home.png" width="420"> |

| 开书理解卡（先对齐再动笔） | 漫剧工坊（场次制剧本与爽点地图） |
|---|---|
| <img src="docs/assets/screenshots/05-intent-card.png" width="420"> | <img src="docs/assets/screenshots/06-drama-workshop.png" width="420"> |

| 应用锁（本地隐私保护） | 故事工坊（一段话拍竖屏短片） |
|---|---|
| <img src="docs/assets/screenshots/03-applock.png" width="420"> | <img src="docs/assets/screenshots/04-story-workshop.png" width="420"> |

移动端全路由零溢出适配，手机浏览器打开即用：

<p>
  <img src="docs/assets/screenshots/mobile-01.jpg" width="170">
  <img src="docs/assets/screenshots/mobile-02.jpg" width="170">
  <img src="docs/assets/screenshots/mobile-03.jpg" width="170">
  <img src="docs/assets/screenshots/mobile-04.jpg" width="170">
</p>

</details>

---

## 🧭 不用研究复杂设置，三步即可开工

| 01 · 填一个模型 Key（或免 Key 试读） | 02 · 一句话开书 · 先读前三章样稿 | 03 · 连载写稿或一键转漫剧出片 |
|---|---|---|
| 支持 DeepSeek / Claude / Gemini / OpenAI 兼容中转站，全站自动开启 **Prompt Caching** 省 50%–75% 输入费用；也可先点首页「免 Key 看示范书」逛完再配。 | 输入一句话脑洞或导入旧书（TXT/DOCX），**理解卡**逐条确认防静默改题材 → 分钟级先出前三章，读着对味再铺全书架构与圣经。 | 混合检索 + 3 层记忆 + POV 防剧透守住长篇不崩；定稿章一键切集、**爆点密度体检与加压**、批量预检出片或导出**剪映实体草稿 ZIP**。 |

---

## ⚡ 为什么选藏山？与普通 AI 写作工具的区别

| 维度 | 普通 AI 聊天 / 常规套壳生成器 | 藏山（jarvis-write） |
|---|---|---|
| **长篇防吃书** | 上下文超长后迅速失忆、角色张冠李戴、伏笔埋完就忘 | **混合检索**（FTS5 + 2 字中文人名兜底 + 关系图 1-hop + 伏笔原章回读）+ **3 层自适应记忆** + **POV 防剧透红线** |
| **去 AI 味** | 全文重润容易洗掉剧情细节，且换词后仍满篇 AI 腔 | **段落级定点手术（≤30%）** + **零 LLM 机械保真守卫**（锁死人名/数字）+ 9 类套话规则 + 叙事架构指纹 + **6 维样文风格蒸馏** |
| **改大纲** | 改了第 5 章设定，后面几十章大纲和正文全靠人肉翻修 | **大纲级联更新**：自动改动分级 → 下游影响分析 → 勾选级联重生成，已有正文自动标失配、全程版本化可回退 |
| **Token 成本** | 每章重复全量发送设定，越写越贵 | 全站自动拆分稳定 system 前缀并挂载 **Prompt Caching**（Anthropic / OpenAI / DeepSeek），输入费用直降 **50%–75%** |
| **小说转漫剧** | 照搬小说慢热节奏，缺画面锚、人物换脸、还要手敲字幕 | **零 LLM 爆点密度体检 + 一键「⚡ 爆点加压」**（脱水/3 秒冷开场/强反转）+ 资产锚锁脸 + 站内直出/提示词双路线 + **剪映实体草稿 ZIP** |
| **数据与体验** | 数据锁死在平台、小输入框写长文案被截断 | **本地优先 SQLite + 自动热备**；正文即界面 + 段落 diff 逐条验收 + **全站多行输入框随内容自动撑高** |

---

## ✨ 六大核心引擎（v0.61–v0.69 持续进化）

### 1. 长篇不吃书：混合检索 + 3 层自适应记忆 + POV 防剧透
- **全链路混合检索**：整章模式与场景级模式统一接入「FTS5 全文检索 + 2 字中文人名/道具 LIKE 兜底 + 人物关系图 1-hop 邻域扩展 + 伏笔埋设原章回读」，写到 100+ 章依然精准命中关键设定。
- **3 层自适应滚动记忆**：16 章后自动切换「远期全书总览 + 近 10 章逐章脉络」，彻底告别传统 800 字滚动摘要的压缩失忆；每条圣经事实绑定生效章节区间，支持时间线可视化查阅“第 N 章时角色是什么状态”。
- **POV 视角防剧透红线**：显式隔离读者已知、全知视角与当前 POV 角色未知的底牌，杜绝角色“未卜先知”破功。
- **伏笔四态调度 + 场景级生成**：伏笔全生命周期管理（埋设 / 强化 / 回收 / 弃用）到期自动提醒；场景卡自带目标、张力档、人物与资源红线，单场不达标只重写该场。

### 2. 去 AI 味闭环：段落级定点手术 + 机械保真守卫 + 6 维风格蒸馏
- **双向锚定**：正向支持名家/预设仿写参考（标注“风格参考·非原作节选”）、喂入自有样文或从已认可章节提取；负向用 `✗AI 腔 → ✓人话` 反例库封杀套话。
- **量化门禁 + 叙事架构指纹**：9 类套话规则 + 句长 burstiness / 节拍器句组 / 身体反应复读频次抓拍 + 叙事架构指纹（说教点题 / 结局三脚架 / 模板转折 / 指代漂移 / 事件空降），超标自动去味并复测收敛，没改好自动回退。
- **段落级去味与机械保真**：精准锁定高 AI 味段落（≤30%）局部手术，过一道**零 LLM 机械保真守卫**校验人名、数字、专名零丢失，既去味又不改歪剧情。
- **样文六维风格蒸馏**：贴一段你喜欢的样文，一键蒸馏出视角、句式、对话、修辞、基调、钩法六维风格卡，跨章跨书复用。

### 3. 可控开书与大纲级联：从“抽卡”变成“点菜”
- **开书两处确认**：选书种（短故事 / 长篇连载 / 开放式连载）→ 一句话脑洞或「随机开一本」（可挂参考文本拆解借鉴维度）→ **理解卡确认 ①**（逐条可改，绝不静默改题材）→ **样稿确认 ②**（分钟级先出前三章，读着对味再铺全链）。
- **核心梗卡 + 章节订单制**：核心梗卡锁定高概念、兑现机制与禁忌；写前一张「本章作战图」一屏看全，写后「交稿对账」逐条裁决；章纲支持 🔒 锁定，连续 3 章不兑现核心梗自动发出「文扑预警」。
- **大纲级联更新**：任意修改某章大纲，系统自动做改动分级（小改零成本短路）、分析下游受影响章节、勾选后级联重生成，已有正文自动标失配，大纲全程版本化可回退。
- **已有书翻新 & 开续集 & 旧书导入**：支持整本 TXT/DOCX 导入（兼容 GBK，自动分卷切章）、老章节节拍回填与重润/重写、以及首页书卡一键「开续集」继承前情与六维文风画像。
- **续写修复（烂尾书补完）**：把喜欢的烂尾书整本导入，逆向梳理出前情摘要 / 故事圣经 / 章末契约 / **未回收坑台账**，AI 补全续写大纲（**每个坑必须安排回收位**，回收计划不全不许拍板），方向 / 大纲 / 样张三处拍板后门禁连写；梳理成本**预估先行、断点续跑、硬预算暂停**（超长书按字符预算切批，成本与章数解耦）。工具不内置书源，用户自带文本、个人创作辅助定位。

### 4. 进化记忆 & 全站 Prompt Caching
- **连载全程实时进化**：对已有定稿的书一键「复盘」，AI 通读你认可的定稿、手改痕迹与指令，提炼带出处的文风/教训/偏好；确认后的进化记忆不仅回注新书理解卡，更在**连载写稿全程实时注入**（三档自治旋钮可控，默认关闭，逐条可删）。
- **全站 Prompt Caching**：自动将稳定的世界观/圣经/风格前缀与动态章节指令分离，原生适配 Anthropic / OpenAI / DeepSeek 缓存协议，长篇输入成本直降 **50%–75%**。
- **渠道主动限速与自动轮换**：支持多套模型配置（强档 / 审校 / 快档分离）、按渠道设并发与 RPM 限速防 429；默认渠道限流或欠费时自动切换备用渠道续跑并落重试台账；模型深度思考（reasoning）逐字直播，杜绝黑盒干等。

### 5. 小说转漫剧：爆点提纯 + 多供应商出片 + 剪映实体草稿
针对“长篇小说铺垫多、漫剧要求前 3 秒入戏且爆点密集”的天然差异，漫剧工坊打通了**提纯改编 → 资产锁脸 → 批量出片 → 专业合成 / 剪映交付**全链路：

```
① 画风拍板 & 资产锚        ② 切集 & 爆点提纯              ③ 分镜 & 三轨提示词            ④ 批量出片 & 专业合成 / 导出
  画风/角色/场景锁定段  →    场次制剧本 + 爽点地图     →     中文六层/英文/负面词      →    火山即梦/本地 ComfyUI/聚合网关
  角色定妆照锁脸             零 LLM 爆点体检 + ⚡一键加压    单双框/MJ 站一键粘贴           Ken Burns/-16 LUFS/人声闪避
  (AI 按书荐前三)            砍水戏·3秒冷开场·断崖卡点       Seedance 2.0 / Wan 2.5 方言    剪映实体草稿.zip / SRT / CSV
```

- **小说转漫剧爆点体检与一键加压**：编剧 Prompt 内置脱水法则（砍心理独白/环境空镜、前 3 秒冷开场、≤18 字短句）；零 LLM 诊断面板即时给剧本打分（均句字数 / 旁白占比 / 爽点地图完整度 / 开头节奏），偏慢热时一键 **「⚡ 爆点加压」** 定向重塑（旧版自动留历史快照）。
- **「只产提示词」与「站内直出」双路线自由切换**：
  - 不接视频 API 也能用：每格自动生成适配单框站（豆包/GPT-image）、双框站（即梦/可灵/ComfyUI）与 Midjourney 的一键粘贴提示词（含 Seedance 2.0 / Wan 2.5 方言），配合定妆照锁脸零漂移。
  - 想站内一键出片也支持：内置 `MediaProvider` 多供应商注册表（火山即梦 / 本地 ComfyUI / AutoDL ComfyUI / OpenAI 聚合），支持站内文生图、**整集批量渲染预检确认单 + 一键补齐缺失镜头**，以及专业 FFmpeg 合成（静帧 Ken Burns 缓推、`-16 LUFS` 响度统一、BGM 人声闪避、台词字幕烧录）与**打包真实音视频/图片素材的剪映草稿 ZIP**。

### 6. 正文即界面 & 零负担交互体验
- **写作即阅读**：打开写作区直接面向本章正文，点选段落就地改稿、边读边批注、右侧常驻流式 AI 窄栏讨论，AI 改动全部 **diff 逐条验收**、旧版自动留快照；同时提供 CodeMirror 6 **自由改稿**与左参照右新稿的**同文双轨**模式。
- **高效导航与检索**：`Ctrl+K` 命令面板、`Ctrl+Shift+F` 全书 FTS5 全文检索（正文/大纲/圣经/事实/伏笔五维横查）、牛皮纸/纸张/夜间全书阅读器、以及免登录只读公开分享链接。
- **全站舒适打磨（v0.69）**：全站 40+ 处多行输入框随用户输入自动撑高（长脑洞、改编重点、AI 对话全部完整展示不截断），卡片/列表/开关留白与桌面/移动端零溢出适配一次拉满。

---

## 🎬 不只写小说：内置 8 大制片与剧本工坊

共享同一套资产一致性锚、三轨提示词、切段、SRT 与出片引擎，不写小说也能当独立短视频/剧本制片台：

| 工坊 | 适用场景 | 核心亮点 |
|---|---|---|
| **🎬 小说转漫剧** | 已定稿小说衍生竖屏漫剧 | 爆点密度体检 + ⚡一键加压 · 定妆照锁脸 · 批量预检出片 · 专业合成 · 剪映实体草稿 |
| **🎞️ 原创漫剧 / 动画短剧** | 固定卡司原创系列（≥20s 不封顶） | AI 设计可 🔒 锁定全季卡司 · 每集先聊再拍 · 一镜一卡（画面卡+零外貌运动卡）· 末帧接力 |
| **🎭 剧本工坊** | 独立写剧 / 小说改编文字剧本 | Fountain 风格场次剧本 · 一次出全部分集大纲 · 逐集衔接生成 · 场景块高亮 |
| **📣 宣传片工坊** | 城市 / 景区 / 品牌宣传片 | 先与 AI 策划总监多轮流式研讨 → 收敛锁定创作简报 · 素材点事实红线防年代/数据幻觉 |
| **⚡ 情绪短片 / 投流种草** | 15/30s 情绪短片 & 小说金句投流 | 一次产 3 套不同切入本子试号；小说投流带**金句原文溯源校验**，编造当场标红 |
| **💡 灵感工坊** | 治愈手绘/黏土/像素/动物拟人等 12 种玩法 | 玩法自带强画风锚，一键出三本子，适合账号日常试号与更新 |
| **✨ 故事工坊** | 随手冒出一个好场景直接拍 | 忠实还原你的原梗 + 同场景两套镜头语言变体，自带角色定妆卡防漂移 |
| **🎂 生日祝福 & 🐈 系列短片** | 寿星定制祝福片 / 5-15s 单主角系列 | 寿星回忆点防编造校验 + 6 套儿童动画世界包（支持真实照片图生视频）；单主角低成本日更 |

---

## 🧩 轻量去 AI 味 Skill（给 Claude Code / Cursor / Codex 用）

如果你平时已经在终端或 IDE 里用 AI Agent 写故事/润稿，无需部署整套系统，直接把藏山的去 AI 味方法论装进你的 Agent 即可使用：

- Skill 文件位置：[skills/cangshan-deai/SKILL.md](skills/cangshan-deai/SKILL.md)
- 包含完整的 **9 类 AI 味套话排查清单 + 叙事架构指纹 + 段落级定点去味纪律 + 机械保真守卫规则**，零外部依赖，复制到 `~/.claude/skills/cangshan-deai/`（或对应工具的 skills 目录）即可生效。

---

## 💰 写一本长篇的成本：约一杯奶茶钱

以官方 DeepSeek 实测 50 章长篇压测为参考（未计缓存前）：
- **单章（~2500 字）**：峰时约 ¥0.16，低峰（00:30–08:30）约 ¥0.08；开启全站 **Prompt Caching** 后，长篇输入 token 费用可进一步直降 **50%–75%**。
- **10 万字长篇（40 章）**：总计约 **¥2~5**，不限字数不限时长，无平台会员抽成。
- 设置页「用量与花费」按模型实时统计 token 与折算花费；官方 DeepSeek 配置支持一键查询**实时账户余额**并提示当前峰谷时段。

---

## 🚀 快速开始

### 方式一：Windows 桌面版（最简单 · 开箱即用）
从 [GitHub Releases](https://github.com/ynnyh/jarvis-write/releases/latest) 下载最新的 `jarvis-write_<版本>_x64-setup.exe` 双击安装。
- 免登录单机运行，数据存在本机（`%APPDATA%\jarvis-write`），无需部署环境。
- 打开首页可直接点 **「免 Key 看示范书」** 零成本体验，或在「设置 → 模型设置」填好自己的 API Key 立即开写。

### 方式二：Docker 一条命令（多用户自部署）
官方多架构镜像（`amd64` / `arm64`）随每次 `v*` 发版自动构建推送：

```bash
docker run -d --name jarvis-write -p 8000:8000 \
  -e APP_MODE=server -e APP_ENV=prod \
  -e INVITE_CODE=你的邀请码 -e JWT_SECRET=请替换为随机长串 \
  -e ADMIN_USERNAME=admin -e ADMIN_PASSWORD=请替换为强密码 \
  -v jarvis_write_data:/srv/data \
  ghcr.io/ynnyh/jarvis-write:latest
```

或源码构建：`git clone https://github.com/ynnyh/jarvis-write.git && cd jarvis-write && docker compose up --build`，访问 `http://localhost:8000`。

### 方式三：安卓 App / PWA（远程客户端）
- **APK 直装**：从 [Releases](https://github.com/ynnyh/jarvis-write/releases/latest) 下载 `jarvis-write-android-debug.apk`（Capacitor 壳，支持直连自己的部署服务）。
- **PWA 免安装**：手机浏览器打开你的站点 → 菜单「添加到主屏幕」即获全屏 App 体验。

### 方式四：本地源码开发

```bash
# 后端（首次需建 venv、pip install -r requirements.txt、cp .env.example .env）
cd backend && python -m app                 # http://127.0.0.1:8000

# 前端（另开终端，/api 自动代理到 8000）
cd frontend && npm install && npm run dev   # http://localhost:5173
```

<details>
<summary>⚙️ 服务端核心环境变量与数据安全说明</summary>

| 配置项 | 说明 |
|---|---|
| `JWT_SECRET` | JWT 签名密钥，**公网部署必填随机长串**；`APP_ENV=prod` 使用弱默认值将拒绝启动 |
| `ADMIN_PASSWORD` | 初始管理员密码，Docker 部署必填 |
| `INVITE_CODE` | 注册邀请码；**留空则关闭注册** |
| LLM API Key | 支持 DeepSeek / Claude / OpenAI / Gemini 及任意 OpenAI 兼容中转站，推荐登录后在「设置页」按账号配置多套命名渠道（`.env` 仅作兜底） |

- **数据保护**：启动迁移前自动 SQLite 热备到 `migrations-backup/`；服务端每日自动热备保留 14 份；删书进 30 天软删除回收站；全站 40+ 处用户输入与渠道重试落台账。完整配置项见 [backend/.env.example](backend/.env.example)。

</details>

---

## 📚 技术栈与文档索引

- **后端**：Python 3.12 + FastAPI（REST + SSE）+ SQLAlchemy 2.x + SQLite（FTS5 trigram 全文检索）+ Pydantic v2；自研多协议 LLM 适配层（零 LangChain 依赖，原生 Prompt Caching + 自动轮换 + 流式兜底）
- **前端**：React 18 + TypeScript + Vite + CodeMirror 6 + TanStack Query
- **桌面 / 移动 / 部署**：Tauri 2 + PyInstaller（Windows NSIS 安装包）· Capacitor（Android）· 单容器多架构 Docker

> 🌐 在线文档站（全套架构与设计文档 + 本地搜索）：[ynnyh.github.io/jarvis-write](https://ynnyh.github.io/jarvis-write/)

| 文档 | 内容 |
|---|---|
| [docs/00-overview.md](docs/00-overview.md) | 项目愿景、设计思路与同类开源项目深度对比 |
| [docs/01-architecture.md](docs/01-architecture.md) | 系统架构、目录结构与技术选型理由 |
| [docs/02-data-model.md](docs/02-data-model.md) | 完整数据模型：表结构、字段与关系 |
| [docs/03-engines.md](docs/03-engines.md) | 核心引擎设计：一致性 / 大纲级联 / 润色 / 翻新与质量增强 |
| [docs/04-tag-system.md](docs/04-tag-system.md) | 标签化倾向系统设计 |
| [docs/05-roadmap.md](docs/05-roadmap.md) | 路线图、阶段验收记录与实现偏差 |
| [backend/README.md](backend/README.md) | 后端运行、测试与目录细节 |

> **诚实说明（已知边界）**：
> 1. AI 讨论/研讨与蓝图生成均已支持流式或逐章实时进度；逐章正文生成因串联去味、一致性与字数守卫多步审校，采用「后台异步任务 + 实时阶段进度」。
> 2. 全书全文检索深度依赖 SQLite FTS5 trigram（`MATCH` / `bm25()` / `json_each`），当前数据库绑定 SQLite，暂不支持仅改 `DATABASE_URL` 直切 Postgres。

---

<a id="质量回归与测试"></a>

## 🧪 质量回归与测试

```bash
# 后端：全量接口 + 引擎 + mock LLM 链路测试（隔离临时库）
cd backend && python -m pytest

# 前端：58 套单测（含零幽灵 CSS 变量与 UI 约定门禁）+ 生产构建
cd frontend && npm test -- --run && npm run build

# Prompt 改动确定性回归门禁（AI 味 / 复读 / 事实抽取 / 篇幅比越界即非 0 退出）
cd backend && python -m app.evals run --fixture po_feng_ji --label after
python -m app.evals gate <after.json>
```

关键环节（一致性检查 / 章后抽取 / 主审评分）失败均显式标记 `degraded` 并隔离章节待人工复核，绝不静默冒充通过。详见 [CONTRIBUTING.md](CONTRIBUTING.md)。

---

<a id="community"></a>

## 🫂 交流群与支持

遇到问题、领取**在线版体验邀请码**、反馈需求或交流网文/漫剧工作流，欢迎扫码进 QQ 群：

<p align="center">
  <img src="docs/assets/qq-group-qr.jpg" alt="jarvis-write QQ 交流群 1006352530" width="220">
</p>

<p align="center"><b>QQ 群：1006352530</b> · 进群领在线版邀请码（Windows 桌面版免邀请码）</p>

> 🛍️ **作者小店**：[yuehun.aileaderme.top/products](https://yuehun.aileaderme.top/products) —— ChatGPT / Claude / Gemini 会员与官渠中转 API 卡密店，支持游客下单、付款自动发货，在藏山「模型设置」里即填即用。

## 🙏 鸣谢

本项目站在多位开源先行者的肩膀上，特此致谢（完整源码级对比见 [docs/00-overview.md](docs/00-overview.md)）：

- **雪花写作法 Prompt 体系** ← [AI_NovelGenerator](https://github.com/YILING0013/AI_NovelGenerator)
- **伏笔四态追踪** ← [NovelClaw](https://github.com/iLearn-Lab/NovelClaw)
- **事实绑章节区间的时序真相库** ← [knowrite](https://github.com/knoai/knowrite)
- **读者/角色已知分离 · 揭示调度 · 重复用词检测** ← [KazKozDev/NovelGenerator](https://github.com/KazKozDev/NovelGenerator)
- **知识图谱式 Story Bible 组织** ← [graphify-novel](https://github.com/Anshler/graphify-novel)
- **Web 全流程工程化分层** ← [AI-Novel-Writing-Assistant](https://github.com/ExplosiveCoderflome/AI-Novel-Writing-Assistant)

大纲级联更新引擎、混合检索与 3 层自适应记忆、段落级去 AI 味与机械保真守卫、标签化倾向系统、漫剧爆点提纯与全链路控制层为本项目原创整合实现。

## 📄 License

本项目以 [Apache License 2.0](LICENSE) 开源。Copyright 2026 ynnyh.
