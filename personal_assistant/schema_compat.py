"""Expose JSON Schema validation when Hermes supplies jsonschema."""


class MissingDependency(ValueError):
    """The operation requires an optional Python package."""


try:
    from jsonschema import Draft7Validator, FormatChecker, ValidationError, validate
    from jsonschema.exceptions import best_match
except ImportError:
    HAS_JSONSCHEMA = False

    def _missing(*args, **kwargs):
        raise MissingDependency(
            "This Personal Assistant action needs the Python package jsonschema. "
            "Hermes installs it with its `mcp` or `all` extra; ask the person who runs Hermes to enable one of them."
        )

    Draft7Validator = FormatChecker = best_match = validate = _missing

    class ValidationError(Exception):
        __init__ = _missing
else:
    HAS_JSONSCHEMA = True
