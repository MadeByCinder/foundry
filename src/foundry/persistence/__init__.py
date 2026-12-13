"""Durable session storage; keep databases outside disposable workspaces."""

from .sqlite import EventConflict, SQLiteSessionStore

__all__ = ["EventConflict", "SQLiteSessionStore"]
