"""widen projects.final_status (legal approval text overflowed varchar(60) on Postgres)

Revision ID: 6b1e2f4a9c10
Revises: 18c714d0af24
"""
from alembic import op
import sqlalchemy as sa

revision = '6b1e2f4a9c10'
down_revision = '18c714d0af24'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("projects") as b:
        b.alter_column("final_status", existing_type=sa.String(length=60), type_=sa.String(length=300), existing_nullable=False)


def downgrade() -> None:
    with op.batch_alter_table("projects") as b:
        b.alter_column("final_status", existing_type=sa.String(length=300), type_=sa.String(length=60), existing_nullable=False)
