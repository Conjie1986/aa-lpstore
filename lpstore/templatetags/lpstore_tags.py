from django import template

register = template.Library()


@register.filter
def isk(value, digits=2):
    """Compact ISK: 1.23b, 45.6m, 789.0k, 12.34."""
    if value is None or value == "":
        return "–"
    try:
        value = float(value)
    except (TypeError, ValueError):
        return value
    sign = "-" if value < 0 else ""
    value = abs(value)
    for limit, suffix in ((1e12, "t"), (1e9, "b"), (1e6, "m"), (1e3, "k")):
        if value >= limit:
            return f"{sign}{value / limit:.{digits}f}{suffix}"
    return f"{sign}{value:.{digits}f}"


@register.filter
def num(value, digits=0):
    """Thousands separators, or a dash for missing values."""
    if value is None or value == "":
        return "–"
    try:
        return f"{float(value):,.{int(digits)}f}"
    except (TypeError, ValueError):
        return value


@register.filter
def sortval(value):
    """Value for DataTables data-order; missing numbers sort below everything."""
    if value is None:
        return "-1e30"
    return value
