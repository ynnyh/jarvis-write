# app/llm/router.py
# -*- coding: utf-8 -*-
"""
任务级模型路由（借鉴 AI_NovelGenerator 的 choose_configs 思路）。

不同生成任务用不同档位的配置，平衡成本与质量：
- 架构/蓝图/定稿/润色 → 强模型（quality 档 = 设置页标「默认」的配置）
- 草稿/摘要 → 快模型（fast 档 = 设置页标「快档」的配置, 未单独指定时跟随 quality 档）
- 主审评分/一致性门禁/定点修复 → 审校档（review = 设置页标「审校」的配置,
  未单独指定时跟随 quality 档）——写手与审校分模型,治「同模型自审自写」
"""
from __future__ import annotations

from enum import Enum

from .base import LLMAdapter
from .factory import create_llm_adapter


class Task(str, Enum):
    """生成任务类型，对应流水线里的各步骤。"""

    ARCHITECTURE = "architecture"       # 种子/角色/世界观/情节
    BLUEPRINT = "blueprint"             # 章节蓝图
    SCENE_PLAN = "scene_plan"           # 场景卡切分(一章 → 3-5 张卡,JSON)
    SCENE_DRAFT = "scene_draft"         # 场景级正文生成(一次只写一场)
    SCENE_ACCEPT = "scene_accept"       # 场景级验收(只判这一场,JSON)
    DRAFT = "draft"                     # 正文草稿
    SUMMARY = "summary"                 # 章节摘要
    FACT_EXTRACT = "fact_extract"       # 章后事实/状态抽取
    HANDOFF_EXTRACT = "handoff_extract" # 章末交接契约提取
    FINALIZE = "finalize"               # 定稿
    POLISH = "polish"                   # 润色
    CONSISTENCY = "consistency"         # 一致性校验
    IMPACT = "impact"                   # 大纲级联影响分析
    SETTING_IMPACT = "setting_impact"   # 设定级级联:影响粗筛+冲突段定位(JSON)
    SETTING_PATCH = "setting_patch"     # 设定级级联:段落定点修提案(JSON)
    DRAMA_ASSET = "drama_asset"         # 漫剧资产卡(风格/角色/场景)
    DRAMA_PLAN = "drama_plan"           # 漫剧集数规划
    DRAMA_SCRIPT = "drama_script"       # 漫剧单集剧本
    DRAMA_STORYBOARD = "drama_storyboard"  # 漫剧分镜
    DRAMA_PROMPT = "drama_prompt"       # 漫剧分镜三轨提示词
    DRAMA_PACK = "drama_pack"           # 漫剧成片包(朗读润色/转场/配乐标注)
    DRAMA_TRAILER = "drama_trailer"     # 漫剧预告片(高能混剪)
    PROMO_CHAT = "promo_chat"           # 宣传片研讨对话(多轮流式)
    PROMO_BRIEF = "promo_brief"         # 宣传片简报收敛
    PROMO_ASSET = "promo_asset"         # 宣传片风格卡/地标卡
    PROMO_SCRIPT = "promo_script"       # 宣传片解说词
    PROMO_STORYBOARD = "promo_storyboard"  # 宣传片分镜
    PROMO_PROMPT = "promo_prompt"       # 宣传片三轨提示词
    PROMO_PACK = "promo_pack"           # 宣传片成片包标注
    PROMO_CHUNKS = "promo_chunks"       # 宣传片生成切段(视频提示词)
    CLIPS_BATCH = "clips_batch"         # 情绪短片批产(三本子一次出)
    BIRTHDAY_BATCH = "birthday_batch"   # 生日祝福批产(三本子一次出)
    SERIES_IDEA = "series_idea"         # 角色系列·没灵感时 AI 出点子(主角概念/集剧情)
    SERIES_LOOK = "series_look"         # 角色系列·AI 代写定妆描述
    SERIES_PROMPT = "series_prompt"     # 角色系列·单集成片提示词(篇幅自由)
    ANIME_CAST = "anime_cast"           # 动画短剧·固定卡司设计(1 主角+配角)
    ANIME_SUGGEST = "anime_suggest"     # 动画短剧·没灵感时 AI 出点子(设定/集命题)
    ANIME_CHAT = "anime_chat"           # 动画短剧·简介聊天(点子补充完善,JSON)
    ANIME_TAKES = "anime_takes"         # 动画短剧·梗纲三选一(类型节奏库)
    ANIME_SHOTS = "anime_shots"         # 动画短剧·分镜展开(每镜 2-5 秒,JSON)
    ANIME_PROMPT = "anime_prompt"       # 动画短剧·整集分段精准提示词
    # 书籍元信息类短任务。这几条原先绕开本路由、直接按「协议名」造适配器,
    # 于是永远取到该协议里**创建最早**的那套配置,用户在设置页标「默认」的那套被丢掉
    # (症状:换成官方 DeepSeek 也没用,请求照旧打到最早那个中转站)。
    TITLE = "title"                     # 书名候选
    SYNOPSIS = "synopsis"               # 书籍简介
    COVER = "cover"                     # 封面提示词
    ANTHEM = "anthem"                   # 主题曲提示词(Suno)
    SUBMISSION = "submission"           # 投稿包(标题/标签/金句/简介/封面)
    PATTERN_DERIVE = "pattern_derive"   # 故事骨架反推:概念/描述 → 结构配方(JSON)
    EVOLUTION = "evolution"             # 写作复盘:证据包 → 记忆条目(JSON)
    FORESHADOW_SCAN = "foreshadow_scan"  # 续写修复(docs/38):旧书伏笔批次扫描(候选 JSON)


class Tier(str, Enum):
    QUALITY = "quality"  # 强模型
    FAST = "fast"        # 快模型
    REVIEW = "review"    # 审校档:主审/门禁/定点修复专用;未设置跟随 quality 档


# 任务 -> 档位。见 docs/01-architecture.md 第四节。
_TASK_TIER: dict[Task, Tier] = {
    Task.ARCHITECTURE: Tier.QUALITY,
    Task.BLUEPRINT: Tier.QUALITY,
    # 场景切分是结构判断活:切错了整章的骨架就歪了,与蓝图同档
    Task.SCENE_PLAN: Tier.QUALITY,
    # 场景级生成:这是真正的创作刀口(取代原「整章一发」的 DRAFT)。
    # 走 QUALITY 档是刻意的——钱应该只花在创作那一刀上,校验/抽取/去味走便宜档。
    Task.SCENE_DRAFT: Tier.QUALITY,
    # 场景验收与主审同属审校:与写手分模型,治「同模型自审自写」的评分偏差
    Task.SCENE_ACCEPT: Tier.REVIEW,
    Task.DRAFT: Tier.FAST,
    Task.SUMMARY: Tier.FAST,
    Task.FACT_EXTRACT: Tier.QUALITY,  # 抽取写圣经是长程一致性的数据源头,抽错污染全书,上强档
    Task.HANDOFF_EXTRACT: Tier.QUALITY,  # 章末契约是下章衔接与门禁比对的事实源,理由同上
    Task.FINALIZE: Tier.QUALITY,
    Task.POLISH: Tier.QUALITY,
    # 主审评分/一致性门禁/定点修复走审校档:写手(fast)与审校分模型,治
    # 「同模型自审自写」的评分偏差与误报;审校档未设置时回落 quality 档
    Task.CONSISTENCY: Tier.REVIEW,
    Task.IMPACT: Tier.QUALITY,
    Task.SETTING_IMPACT: Tier.QUALITY,
    Task.PATTERN_DERIVE: Tier.QUALITY,  # 配方质量决定整书的骨架,上强档
    # 复盘是评审提炼活:读的是作者劳动成果,错记一条就污染下一本书,与主审同档
    Task.EVOLUTION: Tier.REVIEW,
    # 伏笔批次扫描(docs/38):逐批扫旧书找「埋了的坑」。量大(整本书按 7000 字
    # 一批全扫),成本是第一约束,走快档;漏扫批次可断点重跑,候选最后还有一遍
    # 汇总去重兜着,单批质量损失可接受。
    Task.FORESHADOW_SCAN: Tier.FAST,
    Task.SETTING_PATCH: Tier.QUALITY,
    # 漫剧四步管线:改编质量优先,全部走强档(提示词锚段注入对模型服从性有要求)
    Task.DRAMA_ASSET: Tier.QUALITY,
    Task.DRAMA_PLAN: Tier.QUALITY,
    Task.DRAMA_SCRIPT: Tier.QUALITY,
    Task.DRAMA_STORYBOARD: Tier.QUALITY,
    Task.DRAMA_PROMPT: Tier.QUALITY,
    Task.DRAMA_PACK: Tier.QUALITY,
    Task.DRAMA_TRAILER: Tier.QUALITY,
    # 宣传片管线:研讨/解说词要才气,简报/分镜/提示词求稳
    Task.PROMO_CHAT: Tier.QUALITY,
    Task.PROMO_BRIEF: Tier.QUALITY,
    Task.PROMO_ASSET: Tier.QUALITY,
    Task.PROMO_SCRIPT: Tier.QUALITY,
    Task.PROMO_STORYBOARD: Tier.QUALITY,
    Task.PROMO_PROMPT: Tier.QUALITY,
    Task.PROMO_PACK: Tier.QUALITY,
    Task.PROMO_CHUNKS: Tier.QUALITY,
    Task.CLIPS_BATCH: Tier.QUALITY,
    # 生日祝福批产:寿星定制要才气与专属梗,同情绪短片上强档
    Task.BIRTHDAY_BATCH: Tier.QUALITY,
    # 角色系列:定妆是全系列一致性锚求稳,单集提示词要细节密度与镜头感
    Task.SERIES_IDEA: Tier.QUALITY,
    Task.SERIES_LOOK: Tier.QUALITY,
    Task.SERIES_PROMPT: Tier.QUALITY,
    # 动画短剧:卡司是全季一致性锚、出梗要才气、分镜与提示词是结构化长输出,全上强档
    Task.ANIME_CAST: Tier.QUALITY,
    Task.ANIME_SUGGEST: Tier.QUALITY,
    Task.ANIME_CHAT: Tier.QUALITY,
    Task.ANIME_TAKES: Tier.QUALITY,
    Task.ANIME_SHOTS: Tier.QUALITY,
    Task.ANIME_PROMPT: Tier.QUALITY,
    # 书籍元信息:书名/简介/投稿包是门面活,一次性、字数少,上强档不心疼。
    # **必须显式列出**——`_TASK_TIER.get(task, Tier.FAST)` 缺省是快档,漏一条就是静默降档。
    Task.TITLE: Tier.QUALITY,
    Task.SYNOPSIS: Tier.QUALITY,
    Task.COVER: Tier.QUALITY,
    Task.ANTHEM: Tier.QUALITY,
    Task.SUBMISSION: Tier.QUALITY,
}

# 任务 -> 采样温度。创作类任务要发散(高温),判断/抽取/压缩类要稳准(低温)。
# 之前所有任务都用 default_temperature=0.7,文风千章一面、抽取偶发跳字都与此有关。
# 注:推理类模型可能忽略 temperature,传了无害;非推理模型立竿见影。
_TASK_TEMPERATURE: dict[Task, float] = {
    Task.ARCHITECTURE: 0.85,   # 顶层设定要有想象力
    Task.BLUEPRINT: 0.75,      # 章节施工图,创意与结构兼顾
    # 切分是结构判断:要稳(同一章两次切分不该给出完全不同的骨架),但张力波形
    # 要给一点创意空间,所以比抽取类高、比创作类低
    Task.SCENE_PLAN: 0.6,
    # 场景级生成:比整章草稿更发散。单场注意力收窄后,高温带来的灵气不会再被
    # 「兼顾全章 31 个变量」稀释掉——这是治白水的直接手段。
    Task.SCENE_DRAFT: 1.0,
    Task.SCENE_ACCEPT: 0.2,    # 验收是判断活,低温最稳可复现
    Task.DRAFT: 0.95,          # 草稿最发散,先把灵气写出来,后面定稿收
    Task.FINALIZE: 0.7,        # 定稿拔高但克制,不放飞
    Task.POLISH: 0.7,          # 润色同上
    Task.SUMMARY: 0.3,         # 摘要忠实压缩,不要二次创作
    Task.FACT_EXTRACT: 0.2,    # 抽取求准,低温最稳
    Task.HANDOFF_EXTRACT: 0.2, # 契约提取同为抽取类,低温最稳
    Task.CONSISTENCY: 0.3,     # 一致性/审校判断要稳定可复现
    Task.IMPACT: 0.4,          # 影响分析偏判断
    # 漫剧:剧本要鲜活(高温),分镜/提示词是结构化输出锚段注入(低温稳)
    Task.DRAMA_ASSET: 0.6,     # 资产卡:稳定可复现的描述
    Task.DRAMA_PLAN: 0.6,      # 集规划:切分判断为主,留点创意
    Task.DRAMA_SCRIPT: 0.8,    # 剧本台词要有戏
    Task.DRAMA_STORYBOARD: 0.5,  # 分镜结构化,克制
    Task.DRAMA_PROMPT: 0.4,    # 提示词翻译/锚段嵌入,求稳求准
    Task.DRAMA_PACK: 0.4,      # 成片包标注/朗读润色,忠实为先
    Task.DRAMA_TRAILER: 0.7,   # 预告片要钩子感,文案大胆些
    Task.PROMO_CHAT: 0.8,      # 研讨要有真知灼见的语感
    Task.PROMO_BRIEF: 0.5,     # 简报收敛,忠实共识
    Task.PROMO_ASSET: 0.6,     # 资产卡稳定
    Task.PROMO_SCRIPT: 0.8,    # 解说词要有文气
    Task.PROMO_STORYBOARD: 0.5,
    Task.PROMO_PROMPT: 0.4,    # 锚段嵌入求稳
    Task.PROMO_PACK: 0.4,
    Task.PROMO_CHUNKS: 0.5,    # 运动叙事要连贯
    Task.CLIPS_BATCH: 0.85,   # 情绪短片要才气与钩子
    Task.BIRTHDAY_BATCH: 0.85,  # 生日祝福要专属梗与钩子,同样要发散
    # 角色系列:出点子要发散,定妆求稳(锚定全系列形象),单集提示词克制
    Task.SERIES_IDEA: 0.9,
    Task.SERIES_LOOK: 0.5,
    Task.SERIES_PROMPT: 0.6,
    # 动画短剧:出梗纲要才气(高温),聊天是搭档语感(偏高),卡司稳定可复现、
    # 分镜/提示词结构化求稳(低温)
    Task.ANIME_CAST: 0.6,
    Task.ANIME_SUGGEST: 0.95,
    Task.ANIME_CHAT: 0.8,
    Task.ANIME_TAKES: 0.9,
    Task.ANIME_SHOTS: 0.5,
    Task.ANIME_PROMPT: 0.4,
}


# 任务 -> 输出预算。长文本任务(草稿/定稿/润色)给足 max_tokens:
# 全局默认 8192 对长章节偏紧,推理模型思考还会再吃掉一截,容易截断/空正文。
# 短任务不在表里,用配置/全局默认即可。
_TASK_MAX_TOKENS: dict[Task, int] = {
    Task.DRAFT: 16384,
    # 场景级生成:单场 1200-1800 字,预算比整章宽松——整章一发时的 16384 要装下
    # 4000+ 字,场景级只需装下 1800 字,留出的余量让模型不必为省 token 收着写。
    # 上限拉到 16384 是因为推理模型思考会先吃一大截(与 CONSISTENCY 同一教训)。
    Task.SCENE_DRAFT: 16384,
    # 单章 3-5 张卡的 JSON,每卡约 200 字 ≈ 300 token,加上思考余量给 8192
    Task.SCENE_PLAN: 8192,
    Task.SCENE_ACCEPT: 16384,   # 与 CONSISTENCY 同理由:思考可能吃穿预算
    Task.FINALIZE: 16384,
    Task.POLISH: 12288,
    Task.ARCHITECTURE: 8192,
    Task.BLUEPRINT: 8192,
    # 漫剧批量输出(角色卡×12/分镜×24/提示词×8 一批)给足额度
    Task.DRAMA_SCRIPT: 8192,
    Task.DRAMA_STORYBOARD: 8192,
    Task.DRAMA_PROMPT: 8192,
    # 集规划:每集钩子/卡点约 100-150 字 ≈ 150 token/集;目标集数放开后一次最多
    # 120 集 ≈ 1.8 万 token——6000 的旧预算只够 40 集,目标 80 集会被截断成半截 JSON
    Task.DRAMA_PLAN: 16384,
    # 资产卡(风格/角色/场景/定妆照)按批出,每条 100-160 字;推理模型的思考
    # 还要再吃一大截,5000 实测会把定妆照 JSON 砍在半句话上(Unterminated string)
    Task.DRAMA_ASSET: 8192,
    Task.DRAMA_PACK: 6000,
    Task.DRAMA_TRAILER: 8000,
    Task.PROMO_CHAT: 4000,
    Task.PROMO_BRIEF: 4000,
    Task.PROMO_ASSET: 4000,
    Task.PROMO_SCRIPT: 6000,
    Task.PROMO_STORYBOARD: 8000,
    Task.PROMO_PROMPT: 8000,
    Task.PROMO_PACK: 6000,
    Task.PROMO_CHUNKS: 6000,
    Task.CLIPS_BATCH: 8000,
    Task.BIRTHDAY_BATCH: 8000,
    # 角色系列:定妆与单集提示词篇幅自由(允许上千字),推理模型思考再吃一截,
    # 4000 会把长提示词砍在半句话上(与 DRAMA_ASSET 同一教训)
    Task.SERIES_IDEA: 3000,
    Task.SERIES_LOOK: 6000,
    Task.SERIES_PROMPT: 8000,
    # 动画短剧:卡司 3-4 人×定妆每人不低于 100 字、梗纲 3×四拍、分镜 15-30 镜
    # JSON、提示词每段 ≥400 字×4-6 段——都是长输出,给足预算防截断(同一教训)
    Task.ANIME_CAST: 8192,
    Task.ANIME_SUGGEST: 3000,
    Task.ANIME_CHAT: 4000,
    Task.ANIME_TAKES: 6000,
    Task.ANIME_SHOTS: 12000,
    Task.ANIME_PROMPT: 16384,
    # 校验类 JSON 任务:输出本身只有几百字,但中转渠道的部分后端会忽略
    # thinking 参数(2026-09-08 50 章压测实锤:魔芋上游轮换后端,落上不认参数的
    # 后端时思考默认开且 effort 高,8192 预算被思考吃穿,JSON 截断在半途→
    # 一致性检查/主审解析失败→整章隔离)。16384 与正文任务同档:思考开也兜得住,
    # 思考关时用量不变(计费按实际输出)。
    Task.CONSISTENCY: 16384,      # 一致性检查 + 主审评分 + 校对 + 门禁修复共用
    Task.FACT_EXTRACT: 16384,     # 章后事实抽取
    Task.HANDOFF_EXTRACT: 16384,  # 章末交接契约
    Task.SETTING_IMPACT: 16384,   # 设定级联:粗筛/定位,JSON 输出同上教训
    Task.PATTERN_DERIVE: 16384,   # 骨架反推:配方四件套 JSON,同上
    Task.SETTING_PATCH: 16384,    # 设定级联:段落改写提案
}


def _tier_config(tier: Tier) -> dict:
    """档位 -> 当前生效的命名配置(cc-switch 风格)。

    quality 档用标了「默认」的配置;fast 档用标了「快档」的配置,
    未单独指定快档时跟随 quality 档(见 factory.resolve_tier_config)。
    """
    from .factory import resolve_tier_config

    return resolve_tier_config(tier.value)


def get_adapter_for(task: Task, **overrides) -> LLMAdapter:
    """按任务拿到合适的适配器。

    按任务档位选配置,按任务默认温度/输出预算补默认值(调用方显式传入的
    temperature / max_tokens 优先,其次任务默认,最后才是配置/全局默认)。
    overrides 可覆盖 temperature / max_tokens / timeout 等。
    """
    tier = _TASK_TIER.get(task, Tier.FAST)
    cfg = _tier_config(tier)
    if "temperature" not in overrides and task in _TASK_TEMPERATURE:
        overrides["temperature"] = _TASK_TEMPERATURE[task]
    if "max_tokens" not in overrides and task in _TASK_MAX_TOKENS:
        overrides["max_tokens"] = _TASK_MAX_TOKENS[task]
    # 环节打标(docs/37):llm_usage.task / llm_retries.label 的归因源头。
    # 设在实例上而非工厂参数,零侵入;鸭子类型的假适配器(测试)setattr 也不炸。
    adapter = (
        create_llm_adapter(config_id=cfg["id"], **overrides)
        if cfg.get("id") is not None
        # .env 兜底的配置没有 id,按协议名走旧路径
        else create_llm_adapter(cfg["interface_format"], **overrides)
    )
    try:
        adapter.task_label = task.value
    except Exception:  # noqa: BLE001 — 打标失败不影响生成
        pass
    # 跨渠道 failover 候选:主渠道重试耗尽/欠费/key 失效时自动轮换到其余
    # 已配置的渠道(fallback 执行见 base.ask_with_failover)。候选与主渠道
    # 同 overrides(温度/预算按任务对齐),task_label 同打,用量归因不串档。
    if cfg.get("id") is not None:
        try:
            from .factory import build_failover_adapters

            adapter.failover_adapters = build_failover_adapters(
                cfg, overrides=overrides, task_label=task.value
            )
        except Exception:  # noqa: BLE001 — 候选构建失败不影响主渠道
            pass
    return adapter


def tier_of(task: Task) -> Tier:
    return _TASK_TIER.get(task, Tier.FAST)


def review_is_self_reviewing() -> bool:
    """审校档是否实际指向与强档同一套配置(即「自己写的自己打分」)。

    默认配置下 review 档未单独指定 → 回落 quality 链 → 同一个模型既写正文、
    又给这篇正文打四维分。LLM-as-judge 本身就有乐观偏差,同模型自审会再放大
    一层;用户看到的「主审评分」因此不是客观度量。

    这里不强行改配置(分不分模型是用户的成本选择),而是把这件事变成**可检测的
    显式事实**:设置页/生成结果据此提示,别让用户以为分数是客观的。
    读配置失败时保守返回 False(宁可不提示,也不误报)。
    """
    try:
        quality = _tier_config(Tier.QUALITY) or {}
        review = _tier_config(Tier.REVIEW) or {}
    except Exception:  # noqa: BLE001 — 配置读取失败不影响生成主流程
        return False
    if not quality or not review:
        return False
    q_id, r_id = quality.get("id"), review.get("id")
    if q_id is not None and r_id is not None:
        return q_id == r_id
    # .env 兜底路径没有 id:按协议 + 模型名 + 服务地址比对
    key = lambda c: (c.get("interface_format"), c.get("model"), c.get("base_url"))  # noqa: E731
    if key(quality) == (None, None, None):
        return False  # 信息不足,不猜
    return key(quality) == key(review)
