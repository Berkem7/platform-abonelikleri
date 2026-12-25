"""eksik abonelik bildirimi

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-22 22:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Sitede olmayan servis de bildirilebilir: o zaman service_id boş, yazılan ad missing_name'dedir."""
    op.alter_column('user_reports', 'service_id', existing_type=sa.Integer(), nullable=True)
    op.add_column('user_reports', sa.Column('missing_name', sa.String(length=80), nullable=True))


def downgrade() -> None:
    op.execute("DELETE FROM user_reports WHERE service_id IS NULL")  # eski tabloda karşılığı yok
    op.drop_column('user_reports', 'missing_name')
    op.alter_column('user_reports', 'service_id', existing_type=sa.Integer(), nullable=False)
