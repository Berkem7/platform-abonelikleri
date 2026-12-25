"""paket dipnotu ve elle bakılan paket işareti

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('plans', sa.Column('public_note', sa.String(length=300), nullable=True))
    op.add_column('plans', sa.Column('manual_check', sa.Boolean(), server_default=sa.text('0'), nullable=False))


def downgrade() -> None:
    op.drop_column('plans', 'manual_check')
    op.drop_column('plans', 'public_note')
