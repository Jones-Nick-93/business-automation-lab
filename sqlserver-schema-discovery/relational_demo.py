#!/usr/bin/env python3
"""Reproducible relational database demo using fabricated service orders."""

import argparse
import csv
import json
import sqlite3
from pathlib import Path


SCHEMA = """
PRAGMA foreign_keys = ON;
CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, customer_id INTEGER NOT NULL REFERENCES customers(id),
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0)
);
CREATE TABLE payments (
    id INTEGER PRIMARY KEY, order_id INTEGER UNIQUE NOT NULL REFERENCES orders(id),
    amount_cents INTEGER NOT NULL CHECK(amount_cents > 0)
);
CREATE INDEX orders_customer ON orders(customer_id);
CREATE VIEW order_balances AS
SELECT o.id, o.customer_id, o.amount_cents,
       COALESCE(p.amount_cents, 0) AS paid_cents,
       o.amount_cents - COALESCE(p.amount_cents, 0) AS outstanding_cents
FROM orders o LEFT JOIN payments p ON p.order_id = o.id;
"""

TABLES = {
    "customers": ("id", "name"),
    "orders": ("id", "customer_id", "amount_cents"),
    "payments": ("id", "order_id", "amount_cents"),
}


def write_csv(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        writer.writerows(rows)


def import_files(conn, directory):
    inserted = duplicates = 0
    rejects = []
    with conn:
        for table, columns in TABLES.items():
            with (directory / f"{table}.csv").open(newline="", encoding="utf-8") as handle:
                for line, raw in enumerate(csv.DictReader(handle), 2):
                    try:
                        row = tuple(raw[c] if c == "name" else int(raw[c]) for c in columns)
                        existing = conn.execute(f"SELECT * FROM {table} WHERE id = ?", (row[0],)).fetchone()
                        if existing is not None:
                            if existing != row:
                                raise ValueError("conflicting primary key")
                            duplicates += 1
                            continue
                        if table == "payments":
                            order = conn.execute("SELECT amount_cents FROM orders WHERE id = ?", (row[1],)).fetchone()
                            if not order or row[2] != order[0]:
                                raise ValueError("payment must match an existing order in full")
                        conn.execute(f"INSERT INTO {table} VALUES ({','.join('?' for _ in row)})", row)
                        inserted += 1
                    except (ValueError, sqlite3.IntegrityError) as exc:
                        rejects.append((table, line, raw["id"], str(exc)))
    return {"inserted": inserted, "duplicates": duplicates, "rejects": rejects}


def build(output):
    output.mkdir(parents=True, exist_ok=False)
    customers = [(i, f"Customer {i:03}") for i in range(1, 121)]
    orders = [(i, (i - 1) % 120 + 1, 10000 + i * 25) for i in range(1, 601)]
    payments = [(i, i, 10000 + i * 25) for i in range(1, 481)]
    inputs = (customers, orders + [orders[0], (1, 1, 999), (601, 999, 1000)],
              payments + [(481, 481, 100)])
    for (table, columns), rows in zip(TABLES.items(), inputs):
        write_csv(output / f"{table}.csv", columns, rows)
    (output / "schema.sql").write_text(SCHEMA, encoding="utf-8")
    with sqlite3.connect(output / "service_orders.sqlite3") as conn:
        conn.executescript(SCHEMA)
        first = import_files(conn, output)
        counts = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in TABLES}
        summary = conn.execute("SELECT SUM(amount_cents), SUM(paid_cents), SUM(outstanding_cents), SUM(outstanding_cents > 0) FROM order_balances").fetchone()
        balances = conn.execute("SELECT * FROM order_balances ORDER BY id").fetchall()
        second = import_files(conn, output)
        try:
            with conn:
                conn.execute("INSERT INTO customers VALUES (999, 'Rollback probe')")
                raise RuntimeError("intentional rollback test")
        except RuntimeError:
            pass
        checks = {
            "expected_counts": counts == {"customers": 120, "orders": 600, "payments": 480},
            "first_import": first["inserted"] == 1200 and first["duplicates"] == 1,
            "invalid_records_quarantined": len(first["rejects"]) == 3,
            "replay_no_inserts": second["inserted"] == 0 and second["duplicates"] == 1201,
            "replay_same_exceptions": first["rejects"] == second["rejects"],
            "replay_same_balances": balances == conn.execute("SELECT * FROM order_balances ORDER BY id").fetchall(),
            "amounts_reconcile": summary == (sum(r[2] for r in orders), sum(r[2] for r in payments),
                                               sum(r[2] for r in orders[480:]), 120),
            "foreign_keys": not conn.execute("PRAGMA foreign_key_check").fetchall(),
            "integrity": conn.execute("PRAGMA integrity_check").fetchone() == ("ok",),
            "transaction_rollback": conn.execute("SELECT COUNT(*) FROM customers WHERE id=999").fetchone() == (0,),
        }
    write_csv(output / "order_balances.csv", ("id", "customer_id", "amount_cents", "paid_cents", "outstanding_cents"), balances)
    write_csv(output / "exceptions.csv", ("table", "line", "id", "reason"), first["rejects"])
    receipt = {"passed": all(checks.values()), "checks": checks, "counts": counts,
               "first_import": first, "replay": second,
               "billed_cents": summary[0], "paid_cents": summary[1],
               "outstanding_cents": summary[2], "open_orders": summary[3]}
    (output / "receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    if not receipt["passed"]:
        raise RuntimeError("Database demo checks failed")
    print(f"{sum(checks.values())}/{len(checks)} checks passed; {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)
