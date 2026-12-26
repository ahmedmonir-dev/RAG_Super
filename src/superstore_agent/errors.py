"""Errors whose message is safe and useful to show to the user or the model."""


class ToolError(Exception):
    """The request cannot be answered as asked. The message says why and what would work."""
