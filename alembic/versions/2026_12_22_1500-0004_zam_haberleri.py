"""zam haberleri

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-22 15:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Görülen zam haberleri: aynı haber için ikinci kez uyarı gitmesin."""
    op.create_table(
        'news_alerts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('service_id', sa.Integer(), nullable=False),
        sa.Column('title', sa.String(length=300), nullable=False),
        sa.Column('url', sa.String(length=500), nullable=False),
        sa.Column('url_hash', sa.String(length=64), nullable=False),
        sa.Column('found_at', sa.DateTime(), nullable=False),
        sa.Column('notified', sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_news_alerts_service_id_services')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_news_alerts')),
        sa.UniqueConstraint('service_id', 'url_hash', name=op.f('uq_news_alerts_service_id_url_hash')),
        mysql_charset='utf8mb4', mysql_collate='utf8mb4_turkish_ci', mysql_engine='InnoDB',
    )


def downgrade() -> None:
    op.drop_table('news_alerts')
