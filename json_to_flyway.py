"""Génère une migration Flyway (INSERT Oracle) depuis le JSON des organisations.

Usage : python json_to_flyway.py organisations.json V1_5__insert_addressability.sql
"""
import json
import sys
from pathlib import Path

TABLE = "IS_ADDRESSABILITY_ADD"
SEQUENCE = "IS_ADD_S"
AUDIT_USER = "FLYWAY"

# champ JSON -> colonne Oracle (à aligner sur l'entité)
STRINGS = {
    "key": "ADD_KEY",
    "title": "ADD_TITLE",
    "shortName": "ADD_SHORT_NAME",
    "organizationType": "ADD_ORGANIZATION_TYPE",
}
BOOLEANS = {
    "isAddressable": "ADD_ADDRESSABLE",
    "isOE": "ADD_OE",
    "isOse": "ADD_OSE",
    "isPrimary": "ADD_PRIMARY",
    "isSendable": "ADD_SENDABLE",
    "isFolder": "ADD_FOLDER",
    "isEuropolOrganization": "ADD_EUROPOL_ORGANIZATION",
}


def text(value):
    if value is None or value == "":
        return "NULL"
    escaped = str(value).replace("'", "''")
    # évite que Flyway prenne ${...} pour un placeholder
    return "'" + escaped.replace("${", "$' || '{") + "'"


def collect(items, nodes, parents, parent=None):
    """Aplatit l'arbre. Un enfant peut être une clé (string) ou un objet imbriqué."""
    for item in items or []:
        key = item if isinstance(item, str) else item.get("key")
        if not key:
            sys.exit(f"Erreur : organisation sans 'key' : {item}")
        if parent:
            if parents.setdefault(key, parent) != parent:
                sys.exit(f"Erreur : '{key}' a deux parents : {parents[key]} et {parent}")
        if isinstance(item, dict):
            if key in nodes:
                fields = [*STRINGS, *BOOLEANS]
                if any(nodes[key].get(f) != item.get(f) for f in fields):
                    sys.exit(f"Erreur : clé '{key}' en double avec des valeurs différentes")
            nodes.setdefault(key, item)
            collect(item.get("children"), nodes, parents, key)


def parents_first(nodes, parents):
    """Ordonne les lignes pour que chaque parent soit inséré avant ses enfants."""
    missing = [k for k in parents if k not in nodes]
    if missing:
        sys.exit(f"Erreur : enfants absents du JSON : {', '.join(missing)}")
    ordered = {}
    for key in nodes:
        chain = []
        while key and key not in ordered:
            if key in chain:
                sys.exit(f"Erreur : cycle parent/enfant sur '{key}'")
            chain.append(key)
            key = parents.get(key)
        ordered.update(dict.fromkeys(reversed(chain)))
    return list(ordered)


def insert(node, parent):
    parent_id = f"(SELECT ADD_ID FROM {TABLE} WHERE ADD_KEY = {text(parent)})" if parent else "NULL"
    row = {"ADD_ID": f"{SEQUENCE}.NEXTVAL"}
    row |= {col: text(node.get(field)) for field, col in STRINGS.items()}
    row |= {col: "1" if node.get(field) is True else "0" for field, col in BOOLEANS.items()}
    row |= {
        "ADD_PARENT_ID": parent_id,
        "ADD_CREATED_AT": "SYSTIMESTAMP",
        "ADD_CREATED_BY": text(AUDIT_USER),
    }
    return f"INSERT INTO {TABLE} ({', '.join(row)})\nVALUES ({', '.join(row.values())});\n"


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    source, target = map(Path, sys.argv[1:])
    content = json.loads(source.read_text(encoding="utf-8-sig"))

    nodes, parents = {}, {}
    collect(content["data"], nodes, parents)
    ordered = parents_first(nodes, parents)

    sql = "\n".join(insert(nodes[k], parents.get(k)) for k in ordered)
    target.write_text(sql, encoding="utf-8")
    print(f"{len(ordered)} INSERT générés dans {target}")


if __name__ == "__main__":
    main()
