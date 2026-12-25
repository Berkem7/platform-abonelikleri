"""admin oturumlari ve giris kilidi

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-05 21:46:51.419752

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0002'
down_revision: Union[str, Sequence[str], None] = '0001'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Admin oturumları tablosu; giriş kilidi ve TOTP tekrar koruması alanları."""
    op.create_table('admin_sessions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('token_hash', sa.String(length=64), nullable=False),
    sa.Column('admin_id', sa.Integer(), nullable=False),
    sa.Column('stage', sa.Enum('password_ok', 'active', name='session_stage'), nullable=False),
    sa.Column('csrf_token', sa.String(length=64), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('expires_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['admin_id'], ['admin_users.id'], name=op.f('fk_admin_sessions_admin_id_admin_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_admin_sessions')),
    sa.UniqueConstraint('token_hash', name=op.f('uq_admin_sessions_token_hash')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_admin_sessions_expires_at'), 'admin_sessions', ['expires_at'], unique=False)
    op.add_column('admin_users', sa.Column('failed_login_count', sa.Integer(), server_default='0', nullable=False))
    op.add_column('admin_users', sa.Column('locked_until', sa.DateTime(), nullable=True))
    op.add_column('admin_users', sa.Column('totp_last_step', sa.BigInteger(), nullable=True))
    op.add_column('admin_users', sa.Column('created_at', sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Geri alır (tablo silinince indeksi de silinir)."""
    op.drop_column('admin_users', 'created_at')
    op.drop_column('admin_users', 'totp_last_step')
    op.drop_column('admin_users', 'locked_until')
    op.drop_column('admin_users', 'failed_login_count')
    op.drop_table('admin_sessions')
