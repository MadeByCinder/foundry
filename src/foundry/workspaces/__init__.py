"""Local, disposable source workspaces (not security sandboxes)."""

from .local import LocalWorkspaceProvider, WorkspaceError

__all__ = ['LocalWorkspaceProvider', 'WorkspaceError']
