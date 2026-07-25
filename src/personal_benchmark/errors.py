"""Stable public exceptions used across benchmark modules."""


class BenchmarkError(Exception):
    """Base error for expected benchmark failures."""


class ValidationError(BenchmarkError):
    """Input or registry data failed deterministic validation."""


class PhaseError(BenchmarkError):
    """An operation is forbidden in the active project phase."""


class FreezeError(BenchmarkError):
    """A frozen object cannot be changed or is not ready to freeze."""


class WireAuditError(BenchmarkError):
    """A provider changed the opaque canonical request."""


class SmokeBudgetError(BenchmarkError):
    """The smoke campaign call budget would be exceeded."""


class ProviderError(BenchmarkError):
    """A provider could not be resolved, authenticated, or invoked."""

