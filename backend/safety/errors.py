"""Errors of the safety layer. Each carries the HTTP status the API answers with."""


class SafetyError(Exception):
    status_code = 400


class Forbidden(SafetyError):
    status_code = 403


class NotFound(SafetyError):
    status_code = 404


class Conflict(SafetyError):
    status_code = 409


class Gone(SafetyError):
    status_code = 410


class TooBusy(SafetyError):
    """The user already has `sandbox.max_concurrent_per_user` queries running."""
    status_code = 429
