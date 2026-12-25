"""kontrol ayrıntısı: hangi paketler gerçekten okundu, hangi fiyatlar kesinleşti

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-24 02:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('check_runs', sa.Column('details', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('check_runs', 'details')
