import re


MAX_CONFIGURATIONS = 32
ASSET_TYPES = ("material", "appearance", "rule")
VALUE_FIELDS = {f"{kind}_id" for kind in ASSET_TYPES} | {"properties"}
STATE_FIELDS = ("suppressed", "hidden")
RULE_FIELDS = VALUE_FIELDS - {"rule_id"}
ASPECT_FIELDS = {"aspects", "assets", "theme_tables"}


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
        type(table) is not dict or not {"active_id", "rows"} <= set(table)
        or set(table) - ({"active_id", "rows", "feature_columns"} | ASPECT_FIELDS)
        or type(table["rows"]) is not dict or not 1 <= len(table["rows"]) <= MAX_CONFIGURATIONS
    ):
        raise ConfigurationError("table", "invalid configuration table")
    activate(table, table["active_id"])
    for configuration_id, rows in table["rows"].items():
        _validate_id(configuration_id)
        validate_rows(rows)


def _error(message):
    return ConfigurationError("aspects", message, reason=message)


def _object(value, label):
    if type(value) is not dict or len(value) > 32:
        raise _error(f"{label} must be an object with at most 32 entries")
    return value


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def _asset(kind, asset, assets, targets):
    _object(asset, kind)
    if kind == "material":
        if (
            set(asset) != {"name", "density_kg_m3"}
            or type(asset["name"]) is not str or not asset["name"].strip() or len(asset["name"]) > 100
            or not _number(asset["density_kg_m3"], 0.001, 1e6)
        ):
            raise _error("material requires a name and positive density in kg/m³")
    elif kind == "appearance":
        if (
            set(asset) != {"color"} or type(asset["color"]) is not str
            or not re.fullmatch(r"#[0-9a-fA-F]{6}", asset["color"])
        ):
            raise _error("appearance requires a #RRGGBB color")
    elif kind == "rule":
        process = asset.get("process")
        if process == "configuration":
            _values({key: value for key, value in asset.items() if key != "process"},
                    assets, targets, fields=RULE_FIELDS)
            return
        if process == "sheet_metal":
            if (
                set(asset) == {"process", "thickness_mm", "bend_radius_mm", "k_factor"}
                and _number(asset["thickness_mm"], 0.001, 10000)
                and _number(asset["bend_radius_mm"], 0.001, 10000)
                and _number(asset["k_factor"], 0, 1)
            ):
                return
        if process == "plastic" and set(asset) == {"process", "wall_mm"} and _number(
            asset["wall_mm"], 0.001, 10000
        ):
            return
        raise _error("rule requires sheet_metal thickness/bend radius/K-factor or plastic wall thickness")


def _values(value, assets, targets, *, fields=VALUE_FIELDS, allow_themes=False):
    _object(value, "configured values")
    allowed = fields | set(STATE_FIELDS) | ({"themes"} if allow_themes else set())
    if set(value) - allowed:
        raise _error("unknown configured aspect")
    for kind in ASSET_TYPES:
        key = f"{kind}_id"
        if key in value:
            ref = value[key]
            if type(ref) is not str or ref not in assets.get(kind, {}):
                raise _error(f"unknown {kind} {ref!r}")
    for key, item in _object(value.get("properties", {}), "properties").items():
        _validate_id(key)
        if not (
            type(item) is bool or type(item) is str and len(item) <= 200
            or type(item) in (int, float) and -1e15 <= item <= 1e15
        ):
            raise _error(f"property {key!r} must be a short string, boolean, or finite number")
    for field, options in zip(STATE_FIELDS, targets):
        ids = value.get(field, [])
        if (
            type(ids) is not list or len(ids) > 100
            or any(type(key) is not str or key not in options for key in ids)
            or len(set(ids)) != len(ids)
        ):
            raise _error(f"{field} must contain unique existing IDs of eligible features/bodies")
    if allow_themes:
        for theme_table in _object(value.get("themes", {}), "theme assignments"):
            _validate_id(theme_table)


def _merge_effects(result, values):
    for field in STATE_FIELDS:
        result[field] = list(dict.fromkeys(result[field] + values.get(field, [])))
    for field in VALUE_FIELDS - {"properties"}:
        if field in values:
            result[field] = values[field]
    result["properties"].update(values.get("properties", {}))


def resolve_aspects(table, configuration_id):
    row = table.get("aspects", {}).get(configuration_id, {})
    tables = table.get("theme_tables", {})
    result = {"suppressed": [], "hidden": [], "themes": row.get("themes", {}), "properties": {}}
    for theme_table, variant in result["themes"].items():
        if type(variant) is not str or variant not in tables.get(theme_table, {}):
            raise _error(f"unknown theme {theme_table}/{variant}")
        values = tables[theme_table][variant]
        for key, value in values.items():
            if key == "properties":
                if result[key].keys() & value.keys():
                    raise _error("theme tables assign overlapping properties")
                result[key].update(value)
            elif key in STATE_FIELDS:
                result[key] = list(dict.fromkeys(result[key] + value))
            elif key in result:
                raise _error(f"theme tables assign overlapping {key}")
            else:
                result[key] = value
    rule_id = row.get("rule_id", result.get("rule_id"))
    if rule_id is not None:
        rule = table["assets"]["rule"][rule_id]
        if rule["process"] == "configuration":
            _merge_effects(result, rule)
    _merge_effects(result, row)
    for kind in ASSET_TYPES:
        if key := result.get(f"{kind}_id"):
            result[kind] = table["assets"][kind][key]
    return result


def validate_aspects(table, features, bodies):
    targets = (features, bodies)
    assets = _object(table.get("assets", {}), "asset libraries")
    if set(assets) - set(ASSET_TYPES):
        raise _error("unknown asset library")
    for kind, library in assets.items():
        for ident, asset in _object(library, kind).items():
            _validate_id(ident)
            _asset(kind, asset, assets, targets)
    for table_id, variants in _object(table.get("theme_tables", {}), "theme tables").items():
        _validate_id(table_id)
        if not variants:
            raise _error("theme table must have at least one variant")
        for variant, values in _object(variants, "theme variants").items():
            _validate_id(variant)
            _values(values, assets, targets)
    for ident, row in _object(table.get("aspects", {}), "configuration aspects").items():
        _validate_id(ident)
        if ident not in table["rows"]:
            raise _error(f"unknown configuration {ident!r}")
        _values(row, assets, targets, allow_themes=True)
        resolve_aspects(table, ident)


def retain_aspect_targets(table, node_ids):
    def retain(values):
        return {**values, **{field: [key for key in values[field] if key in node_ids]
                            for field in STATE_FIELDS if field in values}}
    candidate = dict(table)
    if "aspects" in table:
        candidate["aspects"] = {ident: retain(values) for ident, values in table["aspects"].items()}
    if "theme_tables" in table:
        candidate["theme_tables"] = {
            ident: {variant: retain(values) for variant, values in variants.items()}
            for ident, variants in table["theme_tables"].items()
        }
    if "rule" in table.get("assets", {}):
        candidate["assets"] = {
            **table["assets"], "rule": {ident: retain(asset) for ident, asset in table["assets"]["rule"].items()},
        }
    return candidate


def set_aspect_entry(table, action, data):
    ident = data.get("id")
    _validate_id(ident)
    value = data.get("value")
    if not table["rows"]:
        raise _error("add a named configuration before configuring aspects")
    if action == "configure_aspects":
        return {**table, "aspects": {**table.get("aspects", {}), ident: value}}
    if action == "put_configuration_asset":
        kind = data.get("kind")
        if kind not in ASSET_TYPES:
            raise _error("unknown asset type")
        assets = table.get("assets", {})
        return {**table, "assets": {**assets, kind: {**assets.get(kind, {}), ident: value}}}
    if action == "put_theme_variant":
        name = data.get("variant")
        _validate_id(name)
        tables = table.get("theme_tables", {})
        return {**table, "theme_tables": {**tables, ident: {**tables.get(ident, {}), name: value}}}
    raise _error("unknown configuration aspect action")
