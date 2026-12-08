"""Exception hierarchy. The CLI maps these to exit codes (SPEC §11)."""


class RunbackError(Exception):
    """Base class for every error Runback raises on purpose."""


class ConfigError(RunbackError):
    """Invalid config file, or invalid period/series options."""


class AuthError(RunbackError):
    """Missing or rejected start.gg API token."""


class ApiError(RunbackError):
    """start.gg API failure after retries."""


class RateLimitError(ApiError):
    """start.gg rate limit hit and not recovered by retrying."""


class ComplexityError(ApiError):
    """Query rejected for exceeding start.gg's complexity limit."""


class ServerError(ApiError):
    """start.gg answered with HTTP 5xx and kept doing so after retries."""


class NetworkError(ApiError):
    """Couldn't reach start.gg (connection failure, timeout) after retries."""


class ParseError(ApiError):
    """A start.gg object couldn't be turned into a model: missing fields, a bye or
    placeholder set, or a team entrant where a single player was expected."""


class CacheError(RunbackError):
    """The cache database can't be used, e.g. its schema is newer than this Runback."""
