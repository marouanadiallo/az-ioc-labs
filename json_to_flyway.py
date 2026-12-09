#!/usr/bin/env python3
"""
Generate an Oracle Flyway migration that inserts reference data from a JSON file.
Each row is inserted only if it does not already exist (based on the match key).

Examples:
  # Simple reference table
  python json_to_flyway.py countries.json \
      --table REF_COUNTRY \
      --keys code,label,active \
      --match-key code \
      --sequence SEQ_REF_COUNTRY \
      --extra CREATED_BY=SYSTEM --extra-sql CREATED_AT=SYSTIMESTAMP \
      --map label=LABEL_EN \
      --output V1_5__insert_ref_country.sql

  # Child table linked to a parent table
  python json_to_flyway.py cities.json \
      --table REF_CITY \
      --keys code,label \
      --parent country=GN:COUNTRY_ID:REF_COUNTRY:CODE \
      --match-key code,country \
      --output V1_6__insert_ref_city.sql

  python json_to_flyway.py table-ref/responseConfidentiality.json \
  --table IS_REF_MESSAGE_CONFIDENTIALITY_RMC \
  --keys code,name,sortOrder --match-key code \
  --sequence IS_RMC_S --id-column RMC_ID \
  --extra-sql RMC_CREATED_AT=CURRENT_TIMESTAMP --extra RMC_CREATED_BY=SYSTEM_USER \
  --extra-sql RMC_UPDATED_AT=CURRENT_TIMESTAMP --extra RMC_UPDATED_BY=SYSTEM_USER \
  --map name=RMC_LABEL_EN,code=RMC_CODE,sortOrder=RMC_SORT_ORDER \
  --parent RCH_CODE=EUROPOL:RCH_ID:IS_REF_CHANNEL_RCH:RCH_CODE:RCH_ID \
  --root data --output V1.1.47__INSERT_REF_CONFIDENTIALITY.sql
"""
import argparse
import json
import re
import sys
from datetime import datetime


def to_column(key: str, mapping: dict) -> str:
    """countryCode -> COUNTRY_CODE (unless explicitly mapped)."""
    if key in mapping:
        return mapping[key]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", key.split(".")[-1]).upper()


def get_value(item: dict, path: str):
    """Support nested keys: 'country.code'. Returns None if missing."""
    for part in path.split("."):
        if not isinstance(item, dict) or part not in item:
            return None
        item = item[part]
    return item


def to_sql(value) -> str:
    """Convert a JSON value to an Oracle SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):          # must be checked before int (bool is a subclass of int)
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return "'" + str(value).replace("'", "''") + "'"


def condition(col: str, val: str) -> str:
    return f"{col} IS NULL" if val == "NULL" else f"{col} = {val}"


def main():
    p = argparse.ArgumentParser(
        description="JSON -> Oracle Flyway migration (insert if not exists)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("input", help="JSON file (list of objects)")
    p.add_argument("--table", required=True, help="Target table (e.g. SCHEMA.REF_COUNTRY)")
    p.add_argument("--keys", required=True, help="Comma-separated JSON keys to extract")
    p.add_argument("--match-key", required=True,
                   help="Key(s) used to check existence (composite allowed: a,b)")
    p.add_argument("--map", action="append", default=[],
                   help="Explicit mapping key=COLUMN (repeatable)")
    p.add_argument("--parent", action="append", default=[],
                   help="Parent link: key[=default]:FK_COLUMN:PARENT_TABLE:MATCH_COLUMN[:ID_COLUMN] "
                        "or =VALUE:... for a fixed value (repeatable, ID_COLUMN defaults to ID)")
    p.add_argument("--extra", action="append", default=[],
                   help="Extra column with a literal value: COLUMN=VALUE (repeatable, "
                        "strings are quoted, numbers kept as is, e.g. CREATED_BY=SYSTEM)")
    p.add_argument("--extra-sql", action="append", default=[],
                   help="Extra column with a raw SQL expression: COLUMN=EXPR (repeatable, "
                        "e.g. CREATED_AT=SYSTIMESTAMP)")
    p.add_argument("--sequence", help="Sequence used to generate the ID (e.g. SEQ_REF_COUNTRY)")
    p.add_argument("--id-column", default="ID", help="ID column filled by --sequence (default: ID)")
    p.add_argument("--root", help="Path to the list when the JSON root is an object (e.g. data.items)")
    p.add_argument("--output", help="Output .sql file (default: stdout)")
    args = p.parse_args()

    with open(args.input, encoding="utf-8") as f:
        data = json.load(f)
    if args.root:
        data = get_value(data, args.root)
    if not isinstance(data, list):
        sys.exit("JSON must be a list (use --root if needed).")

    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    # --map accepts "a=COL_A" repeated or "a=COL_A,b=COL_B" in one go
    mapping = dict(pair.split("=", 1) for m in args.map for pair in m.split(",") if "=" in pair)

    # Parent links: JSON key -> (parent table, match column, id column, default value)
    parents = {}
    for spec in args.parent:
        parts = spec.split(":")
        if len(parts) not in (4, 5):
            sys.exit(f"Invalid --parent: {spec}")
        key_spec, fk_col, p_table, p_match = parts[:4]
        p_id = parts[4] if len(parts) == 5 else "ID"
        # "key", "key=default" or "=value" (fixed value, no JSON key)
        key, _, default = key_spec.partition("=")
        key = key or fk_col
        parents[key] = (p_table, p_match, p_id, default or None)
        mapping[key] = fk_col
        if key not in keys:
            keys.append(key)

    match_keys = [k.strip() for k in args.match_key.split(",") if k.strip()]
    # Match keys may be given as JSON keys or as column names (e.g. RMC_CODE -> code)
    by_column = {to_column(k, mapping): k for k in keys}
    match_keys = [k if k in keys else by_column.get(k, k) for k in match_keys]
    missing = [k for k in match_keys if k not in keys]
    if missing:
        sys.exit(f"--match-key must be part of --keys or --parent: {missing}")

    def value_of(item, key):
        """SQL value for a key; parent keys become a subquery resolving the parent ID."""
        val = get_value(item, key)
        if key in parents and val is None:
            val = parents[key][3]            # default / fixed value
        raw = to_sql(val)
        if key in parents and raw != "NULL":
            p_table, p_match, p_id, _ = parents[key]
            return f"(SELECT {p_id} FROM {p_table} WHERE {p_match} = {raw})"
        return raw

    cols = [to_column(k, mapping) for k in keys]
    # ID generated by the sequence; NEXTVAL is only consumed when a row is actually inserted
    id_cols = [args.id_column] if args.sequence else []
    id_vals = [f"{args.sequence}.NEXTVAL"] if args.sequence else []

    # Extra columns: same value for every row
    def literal(v: str) -> str:
        try:
            float(v)
            return v
        except ValueError:
            return to_sql(v)

    extras = []
    for spec, raw in [(s, False) for s in args.extra] + [(s, True) for s in args.extra_sql]:
        if "=" not in spec:
            sys.exit(f"Invalid extra column (expected COLUMN=VALUE): {spec}")
        col, val = spec.split("=", 1)
        extras.append((col.strip(), val if raw else literal(val)))
    id_cols += [c for c, _ in extras]
    id_vals += [v for _, v in extras]
    lines = [
        f"-- Generated on {datetime.now():%Y-%m-%d %H:%M} from {args.input}",
        f"-- Table: {args.table} | Match on: {', '.join(match_keys)}",
        "",
    ]

    count = 0
    for i, item in enumerate(data):
        values = {k: value_of(item, k) for k in keys}
        if any(values[k] == "NULL" for k in match_keys):
            print(f"[WARN] item {i} skipped: null match key", file=sys.stderr)
            continue
        where = " AND ".join(condition(to_column(k, mapping), values[k]) for k in match_keys)
        # INSERT ... SELECT FROM DUAL allows a WHERE clause (not possible with VALUES)
        lines.append(
            f"INSERT INTO {args.table} ({', '.join(id_cols + cols)})\n"
            f"SELECT {', '.join(id_vals + [values[k] for k in keys])} FROM DUAL\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {args.table} WHERE {where});\n"
        )
        count += 1

    sql = "\n".join(lines)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(sql)
        print(f"{count} statements -> {args.output}", file=sys.stderr)
    else:
        print(sql)


if __name__ == "__main__":
    main()
