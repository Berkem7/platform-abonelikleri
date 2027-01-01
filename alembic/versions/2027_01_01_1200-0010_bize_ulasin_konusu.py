"""bize ulaşın konusu

Revision ID: 0010
Revises: 0009
Create Date: 2027-01-01 12:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0010'
down_revision: Union[str, Sequence[str], None] = '0009'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """"Bize ulaşın" formunda seçilen konu; diğer formlardan gelen bildirimlerde boştur."""
    op.add_column('user_reports', sa.Column(
        'topic', sa.Enum('yanlis-fiyat', 'zam', 'eksik-abonelik', 'sorun', 'oneri', 'diger', name='contact_topic'), nullable=True))


def downgrade() -> None:
    op.execute("DELETE FROM user_reports WHERE topic IS NOT NULL AND service_id IS NULL")  # eski tabloda karşılığı yok
    op.drop_column('user_reports', 'topic')
