def validate_values(values, configuration_ids, error, *, inherit=False):
    if (
        not isinstance(values, dict) or not values or values.keys() - configuration_ids
        or any(
            type(value) not in (str, int, float) and not (inherit and value is None)
            for value in values.values()
        )
    ):
        raise error()


def user_columns(rows):
    if not rows:
        return []
    by_configuration = {
        configuration_id: {row["name"]: row for row in table if row["type"] == "number"}
        for configuration_id, table in rows.items()
    }
    first = next(iter(by_configuration.values()))
    return [
        {"name": name, "unit": row["unit"], "values": {
            configuration_id: table[name]["expression"] for configuration_id, table in by_configuration.items()
        }}
        for name, row in first.items()
        if all(name in table and table[name]["unit"] == row["unit"] for table in by_configuration.values())
    ]


def set_user_column(rows, name, values):
    return {
        configuration_id: [
            {**row, "expression": values[configuration_id]} if row["name"] == name else row
            for row in table
        ] if configuration_id in values else table
        for configuration_id, table in rows.items()
    }


def set_feature_column(columns, key, values):
    node_id, field = key
    updates = {**feature_values(columns).get(key, {}), **values}
    updates = {configuration_id: value for configuration_id, value in updates.items() if value is not None}
    new_columns = []
    for column in columns:
        if (column["node_id"], column["field"]) != key:
            new_columns.append(column)
        elif updates:
            new_columns.append({**column, "values": updates})
            updates = {}
    if updates:
        new_columns.append({"node_id": node_id, "field": field, "values": updates})
    return new_columns


def feature_values(columns):
    return {(column["node_id"], column["field"]): column["values"] for column in columns}
