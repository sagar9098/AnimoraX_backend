"""Escape text exported to spreadsheets without changing stored values."""


def safe_csv(value):
    text = str(value if value is not None else "")
    return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
