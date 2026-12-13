"""Provider-independent persistence failures exposed through SessionStore."""


class EventConflict(ValueError):
    """An existing identity was reused with different event content."""


class ConcurrentWrite(RuntimeError):
    """The session changed after the caller read its state."""
