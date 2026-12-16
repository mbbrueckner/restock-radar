"""Why a check can fail. In every case the availability is unknown, not "sold out"."""


class SourceError(Exception):
    """A check failed. The text is meant for the user."""


class Blocked(SourceError):
    """The shop refused access. Stay away for a while."""


class Unreadable(SourceError):
    """The page loaded but made no sense: a queue, a captcha or a redesign."""


class Temporary(SourceError):
    """A network or server problem that usually goes away by itself."""
