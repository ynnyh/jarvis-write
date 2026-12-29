"""数据模型汇总。

在此统一导入所有 ORM 模型,确保:
1. create_all / migrate.py 能发现全部表(项目不用 Alembic);
2. 外部按 `from app.db.models import Project, Outline, ...` 使用。

表设计详见 docs/02-data-model.md。
"""
from app.db.models.project import Project, Architecture
from app.db.models.outline import Outline, OutlineVersion
from app.db.models.scene import SCENE_STATUSES, Scene, SceneVersion
from app.db.models.chapter import Chapter, ChapterVersion
from app.db.models.story_bible import (
    Entity,
    Fact,
    Relationship,
    KnowledgeState,
)
from app.db.models.foreshadowing import Foreshadowing
from app.db.models.fact_usage import FactUsage
from app.db.models.preset import TendencyPreset
from app.db.models.setting import ProviderConfig, ProviderSetting
from app.db.models.summary import ChapterSummary
from app.db.models.chapter_state import ChapterState
from app.db.models.chapter_issue import ChapterIssue
from app.db.models.chapter_feedback import ChapterFeedback
from app.db.models.motif import WritingMotif
from app.db.models.mark import ChapterMark
from app.db.models.premise import Premise
from app.db.models.premise_ledger import PremiseLedger
from app.db.models.writing_card import WritingCard
from app.db.models.gen_input import GenInput
from app.db.models.usage import FeatureUsage, LlmUsage, LlmRetry
from app.db.models.user import User
from app.db.models.app_setting import AppSetting
from app.db.models.invite_code import InviteCode
from app.db.models.job import Job, JobStep
from app.db.models.chapter_order import ChapterOrder
from app.db.models.script import Script, ScriptEpisode
from app.db.models.share import ShareLink
from app.db.models.drama import (
    DramaStyleCard,
    DramaCharacterCard,
    DramaSceneCard,
    DramaEpisode,
    DramaShot,
    DramaProductionPack,
    DramaTrailer,
)
from app.db.models.promo import PromoPlan, PromoShot
from app.db.models.clips import ClipShoot, MoodClip
from app.db.models.birthday import BirthdayShoot, BirthdayWish
from app.db.models.series import SeriesCharacter, SeriesEpisode
from app.db.models.anime import AnimeSeries, AnimeEpisode
from app.db.models.skill_pack import SkillPack
from app.db.models.render import RenderConfig, RenderTask, TtsTrack
from app.db.models.evolution import EvolutionMemory, EvolutionPref
from app.db.models.continuation import ContinuationState, ContinuationBatch

__all__ = [
    "GenInput",
    "User",
    "AppSetting",
    "InviteCode",
    "Project",
    "Architecture",
    "Outline",
    "OutlineVersion",
    "Scene",
    "SceneVersion",
    "SCENE_STATUSES",
    "Chapter",
    "ChapterVersion",
    "Entity",
    "Fact",
    "Relationship",
    "KnowledgeState",
    "Foreshadowing",
    "FactUsage",
    "TendencyPreset",
    "WritingCard",
    "ProviderSetting",
    "ProviderConfig",
    "ChapterSummary",
    "ChapterState",
    "ChapterIssue",
    "ChapterFeedback",
    "WritingMotif",
    "ChapterMark",
    "LlmUsage",
    "LlmRetry",
    "FeatureUsage",
    "Job",
    "JobStep",
    "ChapterOrder",
    "Script",
    "ScriptEpisode",
    "ShareLink",
    "DramaStyleCard",
    "DramaCharacterCard",
    "DramaSceneCard",
    "DramaEpisode",
    "DramaShot",
    "DramaProductionPack",
    "DramaTrailer",
    "PromoPlan",
    "PromoShot",
    "MoodClip",
    "ClipShoot",
    "BirthdayWish",
    "BirthdayShoot",
    "SeriesCharacter",
    "SeriesEpisode",
    "AnimeSeries",
    "AnimeEpisode",
    "SkillPack",
    "RenderConfig",
    "RenderTask",
    "TtsTrack",
    "EvolutionPref",
    "EvolutionMemory",
    "ContinuationState",
    "ContinuationBatch",
]
