"""Add translated name and description to assets

Revision ID: b1b9cf36d1e5
Revises: d29572590aeb
Create Date: 2026-12-12 10:15:14.001589

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b1b9cf36d1e5'
down_revision = 'd29572590aeb'
branch_labels = None
depends_on = None


COLUMNS = [
    ('name_cs', sa.String()),
    ('name_en', sa.String()),
    ('description_cs', sa.Text()),
    ('description_en', sa.Text()),
]


def upgrade():
    for name, type_ in COLUMNS:
        op.add_column('assets', sa.Column(name, type_, nullable=True))


def downgrade():
    for name, _ in reversed(COLUMNS):
        op.drop_column('assets', name)
