from datetime import datetime

from rest_framework.exceptions import ValidationError


def parse_boolean(value, field_name):
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in {"true", "1"}:
        return True
    if normalized in {"false", "0"}:
        return False
    raise ValidationError({field_name: "Must be one of: true, false, 1, 0."})


def parse_date(value, field_name):
    if value is None:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        raise ValidationError({field_name: "Must use YYYY-MM-DD format."})


def parse_integer_id(value, field_name):
    if value is None:
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValidationError({field_name: "Must be a positive integer."})
    if parsed < 1:
        raise ValidationError({field_name: "Must be a positive integer."})
    return parsed


def parse_choice(value, field_name, choices):
    if value is None:
        return None
    if value not in choices:
        raise ValidationError(
            {field_name: f"Must be one of: {', '.join(sorted(choices))}."}
        )
    return value


def parse_ordering(value, allowed_fields, default):
    if value is None:
        return default
    field_name = value[1:] if value.startswith("-") else value
    if field_name not in allowed_fields:
        raise ValidationError(
            {"ordering": f"Must be one of: {', '.join(sorted(allowed_fields))}, optionally prefixed with -."}
        )
    return value


def date_range(params):
    date_from = parse_date(params.get("date_from"), "date_from")
    date_to = parse_date(params.get("date_to"), "date_to")
    if date_from and date_to and date_from > date_to:
        raise ValidationError({"date_to": "Must be on or after date_from."})
    return date_from, date_to

