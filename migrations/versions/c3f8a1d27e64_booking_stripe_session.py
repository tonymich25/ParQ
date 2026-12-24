"""Link each booking to the Stripe session that paid for it."""

from alembic import op
import sqlalchemy as sa


revision = 'c3f8a1d27e64'
down_revision = 'a91f624ed803'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('bookings', sa.Column('stripe_session_id', sa.String(255), nullable=True))
    # Earlier bookings recorded their session only in the idempotency key.
    op.execute("""
        UPDATE bookings
        SET stripe_session_id = substr(k.key, length('stripe_') + 1)
        FROM idempotency_keys k
        WHERE k.key LIKE 'stripe\\_%'
          AND k.result ->> 'status' = 'success'
          AND k.result ->> 'booking_id' = CAST(bookings.id AS TEXT)
    """)
    op.create_unique_constraint('uq_bookings_stripe_session_id', 'bookings', ['stripe_session_id'])


def downgrade():
    op.drop_constraint('uq_bookings_stripe_session_id', 'bookings', type_='unique')
    op.drop_column('bookings', 'stripe_session_id')
