"""赛季编号与当前赛季标记：season 表新增 seq、is_current。"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import text
from sqlalchemy.dialects.mysql import INTEGER

revision = "0007_season_selection"
down_revision = "0006_player_team"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("season", sa.Column("seq", INTEGER(unsigned=True), nullable=True))
    op.execute(
        "UPDATE season JOIN (SELECT id, ROW_NUMBER() OVER (ORDER BY id) AS rn FROM season) r "
        "ON season.id = r.id SET season.seq = r.rn"
    )
    op.alter_column("season", "seq", existing_type=INTEGER(unsigned=True), nullable=False)
    op.add_column(
        "season",
        sa.Column("is_current", sa.Boolean(), nullable=False, server_default=text("0")),
    )
    op.execute(
        "UPDATE season s JOIN (SELECT id FROM season WHERE status <> 'closed' "
        "ORDER BY id DESC LIMIT 1) c ON s.id = c.id SET s.is_current = 1"
    )


def downgrade() -> None:
    op.drop_column("season", "is_current")
    op.drop_column("season", "seq")
