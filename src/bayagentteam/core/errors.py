from datetime import datetime


class BatError(Exception):
    """Base class. Anything raised inside a node blocks the ticket with the message attached."""


class ConfigError(BatError):
    pass


class PlanInvalid(BatError):
    pass


class UsageCapExceeded(BatError):
    pass


class RuntimeFailure(BatError):
    def __init__(self, code: str, message: str = ""):
        super().__init__(f"{code}: {message}" if message else code)
        self.code = code


class RateLimited(BatError):
    """Subscription limit reached: the ticket waits, no attempt is used."""

    def __init__(self, retry_at: datetime, message: str = "rate limited"):
        super().__init__(message)
        self.retry_at = retry_at
