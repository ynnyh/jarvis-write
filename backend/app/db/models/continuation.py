# app/db/models/continuation.py
"""续写修复线(docs/38):烂尾书的逆向梳理、大纲补全与门禁续写。

两个表,职责分得很开:

- ContinuationState:每本书一行的「续写域」状态——三道拍板门(方向/大纲/样张)、
  快速体检档的诊断快照、完整梳理档的运行状态。拍板语义对齐 brief_confirmed:
  上游内容一变,下游拍板自动复位(见 api/projects/continuation.py)。
- ContinuationBatch:完整梳理档的批次台账——按**字符预算**切批(不是按章数,
  防无标题书兜底切出几千碎章把成本放大),每批一行,状态机
  pending/running/done/failed/skipped。断点续跑、失败隔离、进度统计全靠它:
  重跑只跑 pending/failed 的行,单批失败不拖垮整轮,完成度一条 GROUP BY 就有。
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.base import Base, TimestampMixin


class ContinuationState(Base, TimestampMixin):
    """续写修复状态(docs/38):与项目 1:1,首次进入续写域时创建。"""

    __tablename__ = "continuation_states"

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True, unique=True
    )
    # 拍板①:续写方向 {card: {title, desc}, pit_priority: str, target_chapters: int}。
    # 方向内容一变 → 大纲/样张拍板自动复位(下游拍板对着的是看过的那版方向)。
    direction: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    direction_confirmed: Mapped[bool] = mapped_column(default=False)
    # 快速体检档诊断快照:{chapters, total_chars, median_words, split:{...},
    # stop_point:{...}, pits_preview:[...], cast:[...], at}。只存结论不存全文。
    diagnosis: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    # 拍板②:未来大纲确认(坑回收完整性校验通过才允许置 True,见 coverage 端点)
    outline_confirmed: Mapped[bool] = mapped_column(default=False)
    # 拍板③:样张过目确认(确认后才放连写队列)
    sample_confirmed: Mapped[bool] = mapped_column(default=False)
    sample_chapter: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 完整梳理档运行状态:{status: running/paused/done/failed, job_id, budget_cap,
    # started_at, finished_at, paused_reason, near_chapters, far_enabled}。
    # 批次明细不在这里(那会随书变大),在 continuation_batches 表。
    scan: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class ContinuationBatch(Base):
    """完整梳理档批次台账:kind × idx 唯一,一茬扫描可断点续跑、可统计。"""

    __tablename__ = "continuation_batches"
    __table_args__ = (
        UniqueConstraint("project_id", "kind", "idx", name="uq_continuation_batch"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    project_id: Mapped[int] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    # far=远期分层摘要窗口 / near=近段逐章精修(idx=章号) / pit=伏笔扫描批次 /
    # merge=收尾合并(名册去重+坑台账汇总,一行)
    kind: Mapped[str] = mapped_column(String(10), index=True)
    idx: Mapped[int] = mapped_column(Integer)
    chapter_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chapter_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chars: Mapped[int] = mapped_column(Integer, default=0)
    # pending / running / done / failed / skipped
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    # 批次产物(far:窗口摘要文本 / pit:伏笔候选 JSON / near:{brief, rolling_len})
    result: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
