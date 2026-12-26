"""Mock registry: a swappable stand-in for government / university databases.

The agent only calls lookup_identity() and lookup_degree(). Replace this module
with real API clients (e.g. DigiLocker, university verification) and nothing
else changes. All records are synthetic.
"""
from __future__ import annotations

import random
import sqlite3
from datetime import date, timedelta
from typing import Optional

from models import DegreeRecord, IdentityRecord

# ---------- Verhoeff checksum (used by Aadhaar-style IDs) ----------
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_valid(number: str) -> bool:
    if not number.isdigit():
        return False
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(partial: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(partial)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


def make_synthetic_id(rng: random.Random) -> str:
    partial = str(rng.randint(2, 9)) + "".join(str(rng.randint(0, 9)) for _ in range(10))
    return partial + verhoeff_check_digit(partial)


# ---------- Registry ----------
FIRST = ["Aarav", "Diya", "Rohan", "Meera", "Kabir", "Ananya", "Vihaan", "Ishita", "Arjun", "Naina"]
LAST = ["Sharma", "Verma", "Iyer", "Nair", "Gupta", "Reddy", "Mehta", "Singh", "Das", "Kulkarni"]
UNIS = ["Northfield Institute of Technology", "Riverbend University", "Lakeshore College of Commerce"]
DEGREES = ["B.E. Electronics", "B.Com", "MBA Marketing", "B.Sc Computer Science"]


class Registry:
    def __init__(self, db_path: str = ":memory:"):
        self.db = sqlite3.connect(db_path, check_same_thread=False)  # read-only after seed(); the web UI serves from many threads
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS identity (
                id_number TEXT PRIMARY KEY, full_name TEXT, dob TEXT,
                father_name TEXT, status TEXT);
            CREATE TABLE IF NOT EXISTS degree (
                certificate_no TEXT PRIMARY KEY, full_name TEXT, degree TEXT,
                university TEXT, graduation_year INTEGER, status TEXT);
        """)

    def seed(self, n: int = 50, seed: int = 42) -> None:
        rng = random.Random(seed)
        for i in range(n):
            name = f"{rng.choice(FIRST)} {rng.choice(LAST)}"
            dob = date(1985, 1, 1) + timedelta(days=rng.randint(0, 365 * 15))
            id_no = make_synthetic_id(rng)
            self.db.execute("INSERT OR IGNORE INTO identity VALUES (?,?,?,?,?)",
                            (id_no, name, dob.isoformat(),
                             f"{rng.choice(FIRST)} {name.split()[1]}", "active"))
            grad = dob.year + rng.randint(21, 24)
            self.db.execute("INSERT OR IGNORE INTO degree VALUES (?,?,?,?,?,?)",
                            (f"CERT-{grad}-{i:05d}", name, rng.choice(DEGREES),
                             rng.choice(UNIS), grad, "valid"))
        self.db.commit()

    def lookup_identity(self, id_number: str) -> Optional[IdentityRecord]:
        row = self.db.execute("SELECT * FROM identity WHERE id_number=?", (id_number,)).fetchone()
        return IdentityRecord(**dict(row)) if row else None

    def lookup_degree(self, certificate_no: str) -> Optional[DegreeRecord]:
        row = self.db.execute("SELECT * FROM degree WHERE certificate_no=?", (certificate_no,)).fetchone()
        return DegreeRecord(**dict(row)) if row else None
