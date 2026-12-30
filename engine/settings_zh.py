"""Common contracts. No provider defaults inherited from the OS."""

MODEL = "glm-4-flashx-250414"
DENSE = ""


class GLMError(RuntimeError):
    """A message safe to show to the local user."""


def require(condition, message):
    if not condition:
        raise ValueError(message)
