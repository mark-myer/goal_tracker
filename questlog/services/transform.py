from simpleeval import simple_eval


SAFE_FUNCTIONS = {
    "round": round,
    "abs": abs,
    "min": min,
    "max": max,
    "int": int,
    "float": float,
}


def apply_transform(raw_value: float, expression: str | None) -> float:
    if not expression:
        return float(raw_value)
    try:
        result = simple_eval(expression, names={"value": float(raw_value)}, functions=SAFE_FUNCTIONS)
        return float(result)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Invalid transform expression '{expression}': {exc}") from exc


def validate_transform(expression: str | None) -> str | None:
    """Reject expressions that can't produce a number, at save time rather than on first update."""
    if expression is None or not expression.strip():
        return None
    expression = expression.strip()
    last_error: ValueError | None = None
    # Try a couple of inputs so e.g. "100 / (value - 1)" isn't rejected for dividing by zero at 1.
    for sample in (1.0, 2.0, 0.0):
        try:
            apply_transform(sample, expression)
            return expression
        except ValueError as exc:
            last_error = exc
    raise last_error
