"""Hootsuite connection (8-Dec-2026, T-28067, The Integral Approach).

"We will share with you a page to connect ... they will feed Hootsuite" (7-Dec call).
The owner of a client's Hootsuite account signs in once on Hootsuite's own page; TCE
keeps the tokens (encrypted, never shown) so approved videos can be scheduled into his
Hootsuite. Both tables are in workspace_filter.GLOBAL_TABLES: one connection serves a
whole person-switch group, so tce.production.hootsuite filters them by the group's
workspaces explicitly on every read.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tce.db.base import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


class HootsuiteApp(Base):
    """TCE's own app at Hootsuite for one callback address, registered by TCE itself
    (dynamic client registration, a public client with PKCE: there is no secret)."""

    __tablename__ = "hootsuite_apps"

    redirect_uri: Mapped[str] = mapped_column(String(300), unique=True)
    client_id: Mapped[str] = mapped_column(String(200))
    client_name: Mapped[str] = mapped_column(String(200))


class HootsuiteConnection(Base):
    """One signed-in Hootsuite account for one person-switch group. workspace_id is the
    workspace it was connected from. Tokens are Fernet-encrypted and never leave here."""

    __tablename__ = "hootsuite_connections"

    # connected | needs_reconnect
    status: Mapped[str] = mapped_column(String(20), default="connected")
    member_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    member_name: Mapped[str | None] = mapped_column(String(300), nullable=True)
    member_email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    member_timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_id: Mapped[str] = mapped_column(String(200))
    redirect_uri: Mapped[str] = mapped_column(String(300))
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str] = mapped_column(Text)
    access_expires_at: Mapped[datetime] = mapped_column(DateTime)
    connected_at: Mapped[datetime] = mapped_column(DateTime)
    # [{id, type, username, avatar}] as Hootsuite last listed them
    profiles: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    profiles_read_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Phase 4: {person workspace uuid: {tce platform: hootsuite profile id}}
    profile_map: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
