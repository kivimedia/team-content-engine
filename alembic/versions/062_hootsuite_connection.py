"""Hootsuite connection: TCE's own app per callback address, and one signed-in account.

8-Dec (T-28067, The Integral Approach): Leor signs in to his Hootsuite once so approved
videos can be scheduled into it. Two new tables, nothing else touched.

Revision ID: 062
Revises: 061
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "062"
down_revision = "061"
branch_labels = None
depends_on = None

# JSONB on the server, plain JSON where the tests build the tables (SQLite).
JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _common() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("workspace_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    ]


def upgrade():
    op.create_table(
        "hootsuite_apps",
        *_common(),
        sa.Column("redirect_uri", sa.String(300), nullable=False, unique=True),
        sa.Column("client_id", sa.String(200), nullable=False),
        sa.Column("client_name", sa.String(200), nullable=False),
    )
    op.create_index("ix_hootsuite_apps_workspace_id", "hootsuite_apps", ["workspace_id"])
    op.create_table(
        "hootsuite_connections",
        *_common(),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("member_id", sa.String(64), nullable=True),
        sa.Column("member_name", sa.String(300), nullable=True),
        sa.Column("member_email", sa.String(320), nullable=True),
        sa.Column("member_timezone", sa.String(64), nullable=True),
        sa.Column("client_id", sa.String(200), nullable=False),
        sa.Column("redirect_uri", sa.String(300), nullable=False),
        sa.Column("access_token_enc", sa.Text(), nullable=False),
        sa.Column("refresh_token_enc", sa.Text(), nullable=False),
        sa.Column("access_expires_at", sa.DateTime(), nullable=False),
        sa.Column("connected_at", sa.DateTime(), nullable=False),
        sa.Column("profiles", JSON, nullable=False, server_default=sa.text("'[]'")),
        sa.Column("profiles_read_at", sa.DateTime(), nullable=True),
        sa.Column("profile_map", JSON, nullable=False, server_default=sa.text("'{}'")),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    op.create_index("ix_hootsuite_connections_workspace_id", "hootsuite_connections", ["workspace_id"])


def downgrade():
    op.drop_index("ix_hootsuite_connections_workspace_id", table_name="hootsuite_connections")
    op.drop_table("hootsuite_connections")
    op.drop_index("ix_hootsuite_apps_workspace_id", table_name="hootsuite_apps")
    op.drop_table("hootsuite_apps")
