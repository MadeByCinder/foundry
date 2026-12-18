"""Provider-independent persistence failures exposed through SessionStore."""


class EventConflict(ValueError):
    """An existing identity was reused with different event content."""


class ConcurrentWrite(RuntimeError):
    """The session changed after the caller read its state."""


class RuntimeIncomplete(RuntimeError):
    """An execution did not yield a trustworthy proposal; reconcile before retry."""

    def __init__(self, session_id: str, status: str):
        self.session_id = session_id
        self.status = status
        super().__init__(f'Runtime session {session_id}: {status}; reconcile before another attempt')


class VerificationIncomplete(RuntimeError):
    """A verification attempt is uncertain; do not automatically repeat its commands."""
