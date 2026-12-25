"""en gec tarihi

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-22 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Arşivden bulunan fiyat: tam başlangıç günü değil, ilk görüldüğü gün bilinir ("en geç")."""
    op.add_column('price_points', sa.Column('date_is_latest', sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column('price_points', sa.Column('old_price_seen_on', sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column('price_points', 'old_price_seen_on')
    op.drop_column('price_points', 'date_is_latest')
