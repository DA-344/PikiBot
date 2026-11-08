def format_money(amount: int, symbol: str, decimals: int) -> str:
    sign = "-" if amount < 0 else ""
    return f"{sign}{symbol}{abs(from_minor(amount, decimals)):,.{decimals}f}"
