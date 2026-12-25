"""zam alarmi

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-22 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE_ARGS = {'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_turkish_ci', 'mysql_engine': 'InnoDB'}


def upgrade() -> None:
    """Her e-postanın kendi linkleri olsun diye token'lar ayrı tabloya taşınır; gönderim kuyruğu ve iş işaretleri."""
    op.create_table(
        'alert_tokens',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('purpose', sa.Enum('confirm', 'unsubscribe', 'delete_all', name='alert_token_purpose'), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('email', sa.String(length=254), nullable=False),
        sa.Column('subscription_id', sa.Integer(), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['subscription_id'], ['alert_subscriptions.id'], ondelete='CASCADE',
                                name=op.f('fk_alert_tokens_subscription_id_alert_subscriptions')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_alert_tokens')),
        sa.UniqueConstraint('token_hash', name=op.f('uq_alert_tokens_token_hash')),
        **TABLE_ARGS,
    )
    op.create_index(op.f('ix_alert_tokens_email'), 'alert_tokens', ['email'])
    op.create_table(
        'alert_deliveries',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('subscription_id', sa.Integer(), nullable=False),
        sa.Column('price_point_id', sa.Integer(), nullable=False),
        sa.Column('previous_point_id', sa.Integer(), nullable=False),
        sa.Column('queued_at', sa.DateTime(), nullable=False),
        sa.Column('sent_at', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['subscription_id'], ['alert_subscriptions.id'], ondelete='CASCADE',
                                name=op.f('fk_alert_deliveries_subscription_id_alert_subscriptions')),
        sa.ForeignKeyConstraint(['price_point_id'], ['price_points.id'],
                                name=op.f('fk_alert_deliveries_price_point_id_price_points')),
        sa.ForeignKeyConstraint(['previous_point_id'], ['price_points.id'],
                                name=op.f('fk_alert_deliveries_previous_point_id_price_points')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_alert_deliveries')),
        sa.UniqueConstraint('subscription_id', 'price_point_id',
                            name=op.f('uq_alert_deliveries_subscription_id_price_point_id')),
        **TABLE_ARGS,
    )
    op.create_table(
        'job_marks',
        sa.Column('name', sa.String(length=50), nullable=False),
        sa.Column('done_at', sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint('name', name=op.f('pk_job_marks')),
        **TABLE_ARGS,
    )
    for column in ('confirm_token_hash', 'unsubscribe_token_hash'):
        op.drop_index(op.f(f'ix_alert_subscriptions_{column}'), table_name='alert_subscriptions')
        op.drop_column('alert_subscriptions', column)


def downgrade() -> None:
    for column in ('confirm_token_hash', 'unsubscribe_token_hash'):
        op.add_column('alert_subscriptions', sa.Column(column, sa.String(length=64), nullable=True))
        op.create_index(op.f(f'ix_alert_subscriptions_{column}'), 'alert_subscriptions', [column])
    op.drop_table('job_marks')
    op.drop_table('alert_deliveries')
    op.drop_table('alert_tokens')
