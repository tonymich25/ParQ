"""Add optional map coordinates for parking lots."""

from alembic import context, op
import sqlalchemy as sa


revision = 'a91f624ed803'
down_revision = 'cb7d483fa291'
branch_labels = None
depends_on = None


def upgrade():
    # Some installations already populated coordinates outside of Alembic.
    existing_columns = set()
    if not context.is_offline_mode():
        existing_columns = {
            col['name'] for col in sa.inspect(op.get_bind()).get_columns('parking_lots')
        }
    for name in ('lat', 'long'):
        if name not in existing_columns:
            op.add_column('parking_lots', sa.Column(name, sa.Float(precision=53)))


def downgrade():
    op.drop_column('parking_lots', 'long')
    op.drop_column('parking_lots', 'lat')
