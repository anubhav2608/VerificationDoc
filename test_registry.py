from datetime import date

from models import Declaration
from registry import Registry, verhoeff_valid


def test_registry():
    reg = Registry()
    reg.seed(n=50)

    ident = reg.db.execute("SELECT id_number FROM identity LIMIT 1").fetchone()[0]
    cert = reg.db.execute("SELECT certificate_no FROM degree LIMIT 1").fetchone()[0]

    # every seeded ID passes the checksum; a tampered digit fails it
    assert all(verhoeff_valid(r[0]) for r in reg.db.execute("SELECT id_number FROM identity"))
    tampered = ident[:-1] + str((int(ident[-1]) + 1) % 10)
    assert not verhoeff_valid(tampered)

    assert reg.lookup_identity(ident) is not None
    assert reg.lookup_identity("000000000000") is None
    assert reg.lookup_degree(cert) is not None

    decl = Declaration(case_id="C-001", full_name="Test Person", dob=date(1990, 1, 1), id_number=ident)
    assert decl.id_number == ident
    print("ok:", len(list(reg.db.execute("SELECT 1 FROM identity"))), "identity rows,",
          len(list(reg.db.execute("SELECT 1 FROM degree"))), "degree rows")


if __name__ == "__main__":
    test_registry()
