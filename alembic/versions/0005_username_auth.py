"""Replace email verification with username authentication.

Revision ID: 0005_username_auth
Revises: 0004_email_verification
Create Date: 2026-12-10
"""

import re
import unicodedata
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_username_auth"
down_revision: Union[str, None] = "0004_email_verification"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _username_for_email(email: str | None, used: set[str]) -> str:
    local_part = (email or "").split("@", 1)[0]
    ascii_name = (
        unicodedata.normalize("NFKD", local_part)
        .encode("ascii", "ignore")
        .decode("ascii")
        .casefold()
    )
    base = re.sub(r"[^a-z0-9._-]+", "-", ascii_name)
    base = re.sub(r"^[^a-z0-9]+|[^a-z0-9]+$", "", base)[:32].rstrip("._-")
    if len(base) < 3:
        base = "user"

    candidate = base
    suffix_number = 1
    while candidate in used:
        suffix = f"_{suffix_number}"
        prefix = base[: 32 - len(suffix)].rstrip("._-")
        candidate = f"{prefix}{suffix}"
        suffix_number += 1

    used.add(candidate)
    return candidate


def upgrade() -> None:
    op.add_column("users", sa.Column("username", sa.String(length=32), nullable=True))
    op.add_column(
        "users", sa.Column("username_normalized", sa.String(length=32), nullable=True)
    )

    users = sa.table(
        "users",
        sa.column("id", sa.Uuid()),
        sa.column("email", sa.String(length=320)),
        sa.column("username", sa.String(length=32)),
        sa.column("username_normalized", sa.String(length=32)),
    )
    connection = op.get_bind()
    used: set[str] = set()
    rows = connection.execute(
        sa.select(users.c.id, users.c.email).order_by(users.c.id)
    ).all()
    for row in rows:
        username = _username_for_email(row.email, used)
        connection.execute(
            users.update()
            .where(users.c.id == row.id)
            .values(username=username, username_normalized=username.casefold())
        )

    op.drop_index(
        "ix_email_verification_challenges_user_created",
        table_name="email_verification_challenges",
    )
    op.drop_table("email_verification_challenges")
    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "email",
            existing_type=sa.String(length=320),
            nullable=True,
        )
        batch_op.alter_column(
            "email_normalized",
            existing_type=sa.String(length=320),
            nullable=True,
        )
        batch_op.alter_column(
            "username",
            existing_type=sa.String(length=32),
            nullable=False,
        )
        batch_op.alter_column(
            "username_normalized",
            existing_type=sa.String(length=32),
            nullable=False,
        )
        batch_op.drop_column("email_verified")

    op.create_index(
        "ix_users_username_normalized",
        "users",
        ["username_normalized"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_users_username_normalized", table_name="users")

    users = sa.table(
        "users",
        sa.column("id", sa.Uuid()),
        sa.column("email", sa.String(length=320)),
        sa.column("email_normalized", sa.String(length=320)),
        sa.column("username", sa.String(length=32)),
    )
    connection = op.get_bind()
    rows = connection.execute(
        sa.select(
            users.c.id,
            users.c.email,
            users.c.username,
        ).where(users.c.email.is_(None))
    )
    for row in rows:
        candidate = f"{row.username}-{row.id}@users.invalid"
        suffix_number = 1
        while connection.execute(
            sa.select(users.c.id).where(
                users.c.email_normalized == candidate.casefold()
            )
        ).first():
            candidate = f"{row.username}-{row.id}-{suffix_number}@users.invalid"
            suffix_number += 1
        connection.execute(
            users.update()
            .where(users.c.id == row.id)
            .values(
                email=candidate,
                email_normalized=candidate.casefold(),
            )
        )

    with op.batch_alter_table("users") as batch_op:
        batch_op.alter_column(
            "email",
            existing_type=sa.String(length=320),
            nullable=False,
        )
        batch_op.alter_column(
            "email_normalized",
            existing_type=sa.String(length=320),
            nullable=False,
        )
        batch_op.add_column(
            sa.Column(
                "email_verified",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )
        batch_op.drop_column("username_normalized")
        batch_op.drop_column("username")

    op.execute(sa.text("UPDATE users SET email_verified = true"))
    op.create_table(
        "email_verification_challenges",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "attempts >= 0",
            name="ck_email_verification_challenges_attempts",
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_email_verification_challenges_user_created",
        "email_verification_challenges",
        ["user_id", "created_at"],
    )
