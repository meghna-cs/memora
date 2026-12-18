"""Structural checks for the frozen 0001 prototype schema."""
import re

import sqlalchemy as sa


LEGACY_COLUMNS = {
    "project": {"id": sa.String(48), "name": sa.String(), "repository": sa.String(), "space": sa.String(),
                "created_at": sa.DateTime()},
    "benchmark": {"id": sa.Integer(), "project_id": sa.String(48), "trial": sa.String(), "condition": sa.String(),
                  "measurements": sa.JSON(), "created_at": sa.DateTime()},
    "retrieval": {"id": sa.Integer(), "project_id": sa.String(48), "mode": sa.String(), "milliseconds": sa.Integer(),
                  "succeeded": sa.Boolean(), "created_at": sa.DateTime()},
}
UNIQUE_COLUMNS = {"project": {"space"}, "benchmark": {"project_id", "trial", "condition"}}


def compatible_type(actual, expected):
    if not isinstance(actual, type(expected)):
        return False
    if isinstance(expected, sa.String):
        return actual.length is None or (expected.length is not None and actual.length >= expected.length)
    if isinstance(expected, sa.DateTime):
        return actual.timezone == expected.timezone
    return True


def has_condition_check(inspection):
    # PostgreSQL reflects an IN predicate as ANY(ARRAY[...]) with casts.
    for constraint in inspection.get_check_constraints("benchmark"):
        expression = constraint["sqltext"]
        if sorted(re.findall(r"'([^']*)'", expression)) != ["off", "on"]:
            continue
        sql = re.sub(r'\s+|"', '', expression.lower())
        sql = re.sub(r"::(?:charactervarying|text)(?:\[\])?", "", sql)
        sql = sql.translate(str.maketrans("", "", "()[]"))
        if sql in {f"{predicate}{values}" for predicate in ("conditionin", "condition=anyarray")
                   for values in ("'off','on'", "'on','off'")}:
            return True
    return False


def validates_project_foreign_key(inspection, constraint):
    options = constraint.get("options") or {}
    return (constraint["constrained_columns"] == ["project_id"]
            and constraint["referred_schema"] in {None, inspection.default_schema_name}
            and constraint["referred_table"] == "project" and constraint["referred_columns"] == ["id"]
            and all((options.get(action) or "NO ACTION").upper() in {"NO ACTION", "RESTRICT"}
                    for action in ("ondelete", "onupdate")))


def validate_legacy_table(inspection, table, dialect):
    issues = []
    columns = {column["name"]: column for column in inspection.get_columns(table)}
    if inspection.get_pk_constraint(table)["constrained_columns"] != ["id"]:
        issues.append("expected primary key (id)")
    for name, expected in LEGACY_COLUMNS[table].items():
        column = columns.get(name)
        if column is None:
            issues.append(f"missing column {name}")
            continue
        # SQLite only generates integer IDs for a rowid primary key declared as INTEGER.
        rowid_key = dialect.name == "sqlite" and table != "project" and name == "id"
        actual = column["type"]
        if not compatible_type(actual, expected) or (rowid_key and str(actual).upper() != "INTEGER"):
            issues.append(f"{name} has incompatible type {actual}; expected {expected}")
        if column["nullable"] and not rowid_key:
            issues.append(f"{name} must be NOT NULL")

    for name in sorted(columns.keys() - LEGACY_COLUMNS[table].keys()):
        column = columns[name]
        if not column["nullable"] and column["default"] is None and not (column.get("computed") or column.get("identity")):
            issues.append(f"extra required column {name} has no default")

    unique = UNIQUE_COLUMNS.get(table)
    if unique and not any(set(key["column_names"]) == unique for key in inspection.get_unique_constraints(table)):
        fields = ", ".join(sorted(unique))
        issues.append(f"missing UNIQUE ({fields})")
    if table != "project" and not any(validates_project_foreign_key(inspection, key)
                                      for key in inspection.get_foreign_keys(table)):
        issues.append("missing compatible foreign key (project_id) -> project(id)")
    if table == "benchmark" and not has_condition_check(inspection):
        issues.append("missing CHECK restricting condition to 'off' or 'on'")
    if table == "retrieval" and not any(
        index["column_names"] == ["project_id"] and not index["unique"]
        and not any(key.endswith("_where") and clause is not None
                    for key, clause in (index.get("dialect_options") or {}).items())
        for index in inspection.get_indexes(table)
    ):
        issues.append("missing non-partial index on (project_id)")
    return issues


def validate_legacy_schema(connection, *, require_all=False):
    inspection = sa.inspect(connection)
    existing = set(inspection.get_table_names()) & LEGACY_COLUMNS.keys()
    if require_all and existing != LEGACY_COLUMNS.keys():
        missing = ", ".join(sorted(LEGACY_COLUMNS.keys() - existing))
        raise RuntimeError(f"Revision 0001_demo_baseline is missing legacy tables: {missing}. Upgrade stopped.")
    for table in sorted(existing):
        issues = validate_legacy_table(inspection, table, connection.dialect)
        if table != "project" and "project" not in existing:
            issues.append("missing referenced project table")
        if not issues and table != "project":
            # These table names come from the frozen schema above, not database or caller input.
            orphan = connection.exec_driver_sql(
                f"SELECT 1 FROM {table} LEFT JOIN project ON project.id = {table}.project_id "
                "WHERE project.id IS NULL LIMIT 1"
            ).first()
            if orphan is not None:
                issues.append("existing rows violate foreign keys")
        if issues:
            raise RuntimeError(f"Incompatible legacy MEMORA table '{table}': {'; '.join(issues)}. Upgrade stopped.")
    return existing
