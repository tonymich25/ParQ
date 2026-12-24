"""Add the tables used by the booking service."""

from alembic import op
import sqlalchemy as sa


revision = 'cb7d483fa291'
down_revision = '7e360c2dcbb9'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        'idempotency_keys',
        sa.Column('key', sa.String(255), primary_key=True),
        sa.Column('result', sa.JSON()),
        sa.Column('created_at', sa.DateTime()),
        sa.Column('updated_at', sa.DateTime()),
        if_not_exists=True,
    )
    op.create_table(
        'spot_leases',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('spot_id', sa.Integer(), sa.ForeignKey('parking_spots.id'), nullable=False),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('reservation_id', sa.String(36), nullable=False, unique=True),
        sa.Column('parking_lot_id', sa.Integer(), nullable=False),
        sa.Column('booking_date', sa.Date(), nullable=False),
        sa.Column('start_time', sa.Time(), nullable=False),
        sa.Column('end_time', sa.Time(), nullable=False),
        sa.Column('held_until', sa.DateTime(), nullable=False),
        sa.Column('processed', sa.Boolean()),
        if_not_exists=True,
    )
    op.create_table(
        'pending_bookings',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('reservation_id', sa.String(36), nullable=False, unique=True),
        sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id'), nullable=False),
        sa.Column('parking_lot_id', sa.Integer(), nullable=False),
        sa.Column('spot_id', sa.Integer(), nullable=False),
        sa.Column('booking_date', sa.Date(), nullable=False),
        sa.Column('start_time', sa.Time(), nullable=False),
        sa.Column('end_time', sa.Time(), nullable=False),
        sa.Column('amount', sa.Float(), nullable=False),
        sa.Column('created_at', sa.DateTime()),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        if_not_exists=True,
    )
    for column in ('reservation_id', 'expires_at', 'user_id'):
        op.create_index(f'idx_pending_{column}', 'pending_bookings', [column], if_not_exists=True)

    op.create_table(
        'active_connections_fallback',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('socket_id', sa.String(255), nullable=False, unique=True),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('room_name', sa.String(255), nullable=False),
        sa.Column('start_time', sa.String(10), nullable=False),
        sa.Column('end_time', sa.String(10), nullable=False),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.Column('expires_at', sa.DateTime(), nullable=False),
        if_not_exists=True,
    )
    for column in ('socket_id', 'room_name', 'expires_at'):
        op.create_index(f'idx_ac_{column}', 'active_connections_fallback', [column], if_not_exists=True)


def downgrade():
    op.drop_table('active_connections_fallback')
    op.drop_table('pending_bookings')
    op.drop_table('spot_leases')
    op.drop_table('idempotency_keys')
