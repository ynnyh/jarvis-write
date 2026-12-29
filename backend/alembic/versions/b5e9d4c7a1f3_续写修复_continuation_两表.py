"""续写修复线(docs/38):continuation_states + continuation_batches 两表。

续写域状态(三道拍板门+诊断快照+扫描运行状态)与批次台账(断点续跑/失败隔离/
进度统计的数据底座)。建表前查存在性:与 create_all 兜底共存,幂等。

Revision ID: b5e9d4c7a1f3
Revises: c7d9e1a3f5b2
Create Date: 2026-12-29 12:00:00.000000

"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b5e9d4c7a1f3'
down_revision: Union[str, None] = 'c7d9e1a3f5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _create_state_table() -> None:
    op.create_table(
        'continuation_states',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('direction', sa.JSON(), nullable=True),
        sa.Column('direction_confirmed', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('diagnosis', sa.JSON(), nullable=True),
        sa.Column('outline_confirmed', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('sample_confirmed', sa.Boolean(), nullable=False, server_default='0'),
        sa.Column('sample_chapter', sa.Integer(), nullable=True),
        sa.Column('scan', sa.JSON(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
    )
    # 与模型 Column(unique=True) 对齐:唯一索引形态(不是命名 UniqueConstraint)
    op.create_index(
        'ix_continuation_states_project_id', 'continuation_states', ['project_id'], unique=True
    )


def _create_batch_table() -> None:
    op.create_table(
        'continuation_batches',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('project_id', sa.Integer(), nullable=False),
        sa.Column('kind', sa.String(length=10), nullable=False),
        sa.Column('idx', sa.Integer(), nullable=False),
        sa.Column('chapter_start', sa.Integer(), nullable=True),
        sa.Column('chapter_end', sa.Integer(), nullable=True),
        sa.Column('chars', sa.Integer(), nullable=False, server_default='0'),
        sa.Column('status', sa.String(length=10), nullable=False, server_default='pending'),
        sa.Column('error', sa.Text(), nullable=False, server_default=''),
        sa.Column('result', sa.JSON(), nullable=True),
        sa.ForeignKeyConstraint(['project_id'], ['projects.id'], ondelete='CASCADE'),
        sa.UniqueConstraint('project_id', 'kind', 'idx', name='uq_continuation_batch'),
    )
    op.create_index('ix_continuation_batches_project_id', 'continuation_batches', ['project_id'])
    op.create_index('ix_continuation_batches_kind', 'continuation_batches', ['kind'])
    op.create_index('ix_continuation_batches_status', 'continuation_batches', ['status'])


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if 'continuation_states' not in tables:
        _create_state_table()
    if 'continuation_batches' not in tables:
        _create_batch_table()


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    tables = set(insp.get_table_names())
    if 'continuation_batches' in tables:
        op.drop_table('continuation_batches')
    if 'continuation_states' in tables:
        op.drop_table('continuation_states')
