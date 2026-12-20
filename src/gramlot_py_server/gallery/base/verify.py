"""Verify the Invoice model and portable queries without logging row values."""
import json

from kajenn_db.page import AsqueelPageDatabase

from .copy_dataset import specification
from .service import create_database


def verify():
    provider = create_database()
    counts = {}
    try:
        with provider.open() as mydb:
            if mydb.execute("SHOW transaction_read_only").fetchone()[0] != "on":
                raise RuntimeError("The Invoice database must be read only")
            pages = AsqueelPageDatabase(mydb)
            for name, table in specification()["tables"].items():
                fields = [column["name"] for column in table["columns"]]
                key = "invc." + name
                model = mydb.table(key)
                assert set(model.model.columns) == set(fields)
                assert not model.query(columns=",".join("$" + f for f in fields), where="1=0").fetch()
                counts[name] = model.query().count()
            key = "invc.customer"
            pkey = pages.pkey(key)
            caption = pages.caption_field(key)
            columns = [pkey, caption, "@state.name"]
            first = pages.query(key, columns, [], [pkey], 1).fetch()
            assert first and list(first[0]) == [pkey, caption, "_at_state_name"]
            identity = [[pkey, "exact", first[0][pkey]]]
            assert pages.query(key, columns, identity, [], 1).fetch() == first
            assert pages.query(key, [*columns, "_at_state_name"], identity, [], 1).fetch() == first
            for operator in ("startswith", "istartswith", "contains", "icontains"):
                condition = [caption, operator, first[0][caption][:1]]
                assert pages.query(key, columns, [*identity, condition], [], 1).fetch() == first
    finally:
        provider.close()
    return counts


if __name__ == "__main__":
    print(json.dumps(verify(), sort_keys=True))
