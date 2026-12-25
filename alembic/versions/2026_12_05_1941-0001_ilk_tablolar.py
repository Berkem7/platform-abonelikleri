"""ilk tablolar

Revision ID: 0001
Revises: 
Create Date: 2026-12-05 19:41:56.559923

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0001'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Tüm tabloları oluşturur (utf8mb4_turkish_ci, InnoDB). Zamanlar UTC saklanır."""
    op.create_table('admin_users',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('totp_secret_encrypted', sa.String(length=512), nullable=True),
    sa.Column('last_login_at', sa.DateTime(), nullable=True),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_admin_users')),
    sa.UniqueConstraint('email', name=op.f('uq_admin_users_email')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('categories',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('slug', sa.String(length=64), nullable=False),
    sa.Column('name', sa.String(length=100), nullable=False),
    sa.Column('color', sa.String(length=7), nullable=False),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_categories')),
    sa.UniqueConstraint('slug', name=op.f('uq_categories_slug')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('fx_rates',
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('usd_try', sa.Numeric(precision=10, scale=4), nullable=False),
    sa.PrimaryKeyConstraint('date', name=op.f('pk_fx_rates')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('services',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('category_id', sa.Integer(), nullable=False),
    sa.Column('slug', sa.String(length=100), nullable=False),
    sa.Column('name', sa.String(length=150), nullable=False),
    sa.Column('initials', sa.String(length=4), nullable=False),
    sa.Column('official_url', sa.String(length=500), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.Column('check_mode', sa.Enum('auto', 'manual', name='check_mode'), nullable=False),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], name=op.f('fk_services_category_id_categories')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_services')),
    sa.UniqueConstraint('slug', name=op.f('uq_services_slug')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('alert_subscriptions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('email', sa.String(length=254), nullable=False),
    sa.Column('service_id', sa.Integer(), nullable=False),
    sa.Column('confirmed_at', sa.DateTime(), nullable=True),
    sa.Column('confirm_token_hash', sa.String(length=64), nullable=True),
    sa.Column('unsubscribe_token_hash', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_alert_subscriptions_service_id_services')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_alert_subscriptions')),
    sa.UniqueConstraint('email', 'service_id', name=op.f('uq_alert_subscriptions_email_service_id')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_alert_subscriptions_confirm_token_hash'), 'alert_subscriptions', ['confirm_token_hash'], unique=False)
    op.create_index(op.f('ix_alert_subscriptions_unsubscribe_token_hash'), 'alert_subscriptions', ['unsubscribe_token_hash'], unique=False)
    op.create_table('check_runs',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('service_id', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime(), nullable=False),
    sa.Column('finished_at', sa.DateTime(), nullable=True),
    sa.Column('trigger', sa.Enum('schedule', 'early_warning', 'user_report', 'manual', name='check_trigger'), nullable=False),
    sa.Column('result', sa.Enum('unchanged', 'changed', 'failed', 'suspicious', name='check_result'), nullable=True),
    sa.Column('message', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_check_runs_service_id_services')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_check_runs')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_check_runs_service_id_started_at'), 'check_runs', ['service_id', 'started_at'], unique=False)
    op.create_table('plans',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('service_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=150), nullable=False),
    sa.Column('period', sa.Enum('monthly', 'yearly', name='period'), nullable=False),
    sa.Column('channel', sa.Enum('web', 'app_store', 'google_play', name='channel'), nullable=False),
    sa.Column('currency', sa.Enum('TRY', 'USD', name='currency'), nullable=False),
    sa.Column('source_url', sa.String(length=500), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('sort_order', sa.Integer(), nullable=False),
    sa.Column('is_active', sa.Boolean(), nullable=False),
    sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_plans_service_id_services')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_plans')),
    sa.UniqueConstraint('service_id', 'name', 'period', 'channel', name=op.f('uq_plans_service_id_name_period_channel')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('service_extra_categories',
    sa.Column('service_id', sa.Integer(), nullable=False),
    sa.Column('category_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['category_id'], ['categories.id'], name=op.f('fk_service_extra_categories_category_id_categories'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_service_extra_categories_service_id_services'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('service_id', 'category_id', name=op.f('pk_service_extra_categories')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('user_reports',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('service_id', sa.Integer(), nullable=False),
    sa.Column('message', sa.Text(), nullable=False),
    sa.Column('screenshot_path', sa.String(length=500), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('handled_at', sa.DateTime(), nullable=True),
    sa.ForeignKeyConstraint(['service_id'], ['services.id'], name=op.f('fk_user_reports_service_id_services')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_reports')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('announcements',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('plan_id', sa.Integer(), nullable=False),
    sa.Column('new_amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('effective_date', sa.Date(), nullable=False),
    sa.Column('source_url', sa.String(length=500), nullable=False),
    sa.Column('status', sa.Enum('announced', 'confirmed', 'cancelled', name='announcement_status'), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['plan_id'], ['plans.id'], name=op.f('fk_announcements_plan_id_plans')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_announcements')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_table('price_points',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('plan_id', sa.Integer(), nullable=False),
    sa.Column('amount', sa.Numeric(precision=10, scale=2), nullable=False),
    sa.Column('currency', sa.Enum('TRY', 'USD', name='currency'), nullable=False),
    sa.Column('effective_from', sa.Date(), nullable=True),
    sa.Column('observed_at', sa.DateTime(), nullable=False),
    sa.Column('status', sa.Enum('approved', 'pending', 'rejected', name='price_status'), nullable=False),
    sa.Column('source_type', sa.Enum('official_page', 'app_store', 'archive', 'official_announcement', 'manual', name='source_type'), nullable=False),
    sa.Column('source_url', sa.String(length=500), nullable=True),
    sa.Column('evidence_path', sa.String(length=500), nullable=True),
    sa.Column('approved_by', sa.String(length=254), nullable=True),
    sa.Column('approved_at', sa.DateTime(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.ForeignKeyConstraint(['plan_id'], ['plans.id'], name=op.f('fk_price_points_plan_id_plans')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_price_points')),
    mysql_charset='utf8mb4',
    mysql_collate='utf8mb4_turkish_ci',
    mysql_engine='InnoDB'
    )
    op.create_index(op.f('ix_price_points_plan_id_status_effective_from'), 'price_points', ['plan_id', 'status', 'effective_from'], unique=False)


def downgrade() -> None:
    """Tüm tabloları siler (bağımlılık sırasının tersiyle)."""
    op.drop_table('price_points')
    op.drop_table('announcements')
    op.drop_table('user_reports')
    op.drop_table('service_extra_categories')
    op.drop_table('plans')
    op.drop_table('check_runs')
    op.drop_table('alert_subscriptions')
    op.drop_table('services')
    op.drop_table('fx_rates')
    op.drop_table('categories')
    op.drop_table('admin_users')
