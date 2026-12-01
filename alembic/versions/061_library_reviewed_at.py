"""Library pipeline: when he first watched a video's edit.

1-Dec (QC call): the Library shows Newly recorded, Pending editing, Pending
publishing and Published. A video leaves Newly recorded once he has watched it, so
the upload keeps the moment he first did. Nullable: every video recorded before this
is unwatched until he plays it (or already published, which wins regardless).

Revision ID: 061
Revises: 060
"""
import sqlalchemy as sa
from alembic import op

revision = "061"
down_revision = "060"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("recording_uploads", sa.Column("reviewed_at", sa.DateTime(), nullable=True))


def downgrade():
    op.drop_column("recording_uploads", "reviewed_at")
