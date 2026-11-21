import re


MAX_CONFIGURATIONS = 32


class ConfigurationError(ValueError):
    def __init__(self, code, message, **params):
        super().__init__(message)
        self.diagnostic = {"code": f"configuration_{code}", "params": params}


def _validate_id(configuration_id):
    if not isinstance(configuration_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", configuration_id):
        raise ConfigurationError("id", "configuration ID must contain 1–64 ASCII letters, digits, underscores, or hyphens")


def add(table, configuration_id, rows):
    _validate_id(configuration_id)
    if configuration_id in table["rows"]:
        raise ConfigurationError("duplicate", f"duplicate configuration ID {configuration_id!r}", id=configuration_id)
    if len(table["rows"]) >= MAX_CONFIGURATIONS:
        raise ConfigurationError("limit", f"a document supports at most {MAX_CONFIGURATIONS} configurations")
    return {**table, "rows": {**table["rows"], configuration_id: rows}}


def activate(table, configuration_id):
    if configuration_id is not None:
        _validate_id(configuration_id)
        if configuration_id not in table["rows"]:
            raise ConfigurationError("missing", f"unknown configuration ID {configuration_id!r}", id=configuration_id)
    return {**table, "active_id": configuration_id}


def validate(table, validate_rows):
    if (
        type(table) is not dict or set(table) not in ({"active_id", "rows"}, {"active_id", "rows", "feature_columns"})
        or type(table["rows"]) is not dict or not 1 <= len(table["rows"]) <= MAX_CONFIGURATIONS
    ):
        raise ConfigurationError("table", "invalid configuration table")
    activate(table, table["active_id"])
    for configuration_id, rows in table["rows"].items():
        _validate_id(configuration_id)
        validate_rows(rows)
