"""Translate weekly role policy into real spawn arguments, never model aliases."""


def inherits_session(role):
    return role.get("model") == "inherit" and role.get("reasoning_effort") == "inherit"


def spawn_args(role):
    if (role.get("model") == "inherit") != (role.get("reasoning_effort") == "inherit"):
        raise ValueError("inherit model and reasoning_effort together, or use an explicit fixed profile")
    args = {"fork_turns": "none"}
    for key in ("model", "reasoning_effort"):
        value = role.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"role {key} must be a nonempty policy value")
        if value != "inherit":
            args[key] = value
    return args
