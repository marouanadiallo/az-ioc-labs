#!/usr/bin/env python3
"""
Génère une migration Flyway (Oracle) d'insertion de données de référence depuis un JSON.
Chaque ligne n'est insérée que si elle n'existe pas déjà (clé de comparaison).

Exemple :
  python json_to_flyway.py pays.json \
      --table REF_PAYS \
      --keys code,libelle,actif \
      --match-key code \
      --map libelle=LIBELLE_FR \
      --output V1_5__insert_ref_pays.sql
"""
import argparse
import json
import re
import sys
from datetime import datetime


def to_column(key: str, mapping: dict) -> str:
    """codePays -> CODE_PAYS (sauf mapping explicite)."""
    if key in mapping:
        return mapping[key]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", key.split(".")[-1]).upper()


def get_value(item: dict, path: str):
    """Supporte les clés imbriquées : 'pays.code'."""
    for part in path.split("."):
        if not isinstance(item, dict) or part not in item:
            return None
        item = item[part]
    return item


def to_sql(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):          # avant int (bool hérite de int)
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return "'" + str(value).replace("'", "''") + "'"


def condition(col: str, val: str) -> str:
    return f"{col} IS NULL" if val == "NULL" else f"{col} = {val}"


def main():
    p = argparse.ArgumentParser(description="JSON -> migration Flyway Oracle (insert if not exists)")
    p.add_argument("input", help="Fichier JSON (liste d'objets)")
    p.add_argument("--table", required=True, help="Table cible (ex: SCHEMA.REF_PAYS)")
    p.add_argument("--keys", required=True, help="Clés JSON à extraire, séparées par des virgules")
    p.add_argument("--match-key", required=True, help="Clé(s) de comparaison (composite possible : a,b)")
    p.add_argument("--map", action="append", default=[], help="Mapping clé=COLONNE (répétable)")
    p.add_argument("--root", help="Chemin vers la liste si le JSON est un objet (ex: data.items)")
    p.add_argument("--output", help="Fichier .sql (défaut : stdout)")
    args = p.parse_args()

    with open(args.input, encoding="utf-8") as f:
        data = json.load(f)
    if args.root:
        data = get_value(data, args.root)
    if not isinstance(data, list):
        sys.exit("Le JSON doit être une liste (utilise --root si besoin).")

    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    match_keys = [k.strip() for k in args.match_key.split(",") if k.strip()]
    missing = [k for k in match_keys if k not in keys]
    if missing:
        sys.exit(f"--match-key doit faire partie de --keys : {missing}")
    mapping = dict(m.split("=", 1) for m in args.map)

    cols = [to_column(k, mapping) for k in keys]
    lines = [
        f"-- Généré le {datetime.now():%Y-%m-%d %H:%M} depuis {args.input}",
        f"-- Table : {args.table} | Comparaison sur : {', '.join(match_keys)}",
        "",
    ]

    for i, item in enumerate(data):
        values = {k: to_sql(get_value(item, k)) for k in keys}
        if any(values[k] == "NULL" for k in match_keys):
            print(f"[WARN] élément {i} ignoré : clé de comparaison nulle", file=sys.stderr)
            continue
        where = " AND ".join(condition(to_column(k, mapping), values[k]) for k in match_keys)
        lines.append(
            f"INSERT INTO {args.table} ({', '.join(cols)})\n"
            f"SELECT {', '.join(values[k] for k in keys)} FROM DUAL\n"
            f"WHERE NOT EXISTS (SELECT 1 FROM {args.table} WHERE {where});\n"
        )

    sql = "\n".join(lines)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(sql)
        print(f"{len(data)} éléments -> {args.output}", file=sys.stderr)
    else:
        print(sql)


if __name__ == "__main__":
    main()
