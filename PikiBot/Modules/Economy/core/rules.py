from typing import Any, Callable, Sequence
from decimal import Decimal

def describe(spec: RuleSpec, value: Any, fmt: Callable[[int], str]) -> str:
    if spec.kind == "money":
        return fmt(int(value))
    if spec.kind == "pct":
        return f"{Decimal(str(value)) * 100:g}%"
    if spec.kind == "bool":
        return "yes" if value else "no"
    if spec.kind == "idlist":
        return ", ".join(map(str, value)) or "none"
    return str(value)
