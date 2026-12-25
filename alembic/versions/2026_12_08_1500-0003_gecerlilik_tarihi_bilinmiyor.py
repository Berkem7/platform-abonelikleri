"""gecerlilik tarihi bilinmiyor

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08 15:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0003'
down_revision: Union[str, Sequence[str], None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Onaylı fiyatın geçerlilik tarihi bilinmiyor işareti (son zam ve 1 yıllık değişimde kullanılmaz)."""
    op.add_column('price_points', sa.Column('effective_date_unknown', sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade() -> None:
    op.drop_column('price_points', 'effective_date_unknown')
