"""Exercise an actual SQLite backup, deletion, restore and tombstone replay."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile

import lethego


def run_drill(mode):
    """All writes target newly created databases under a temporary directory."""
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        plan = folder / "plan.csv"
        archive = folder / "backup.db"
        current = folder / "live.db"
        clone = folder / "restored.db"
        args = lethego.arguments().parse_args
        plan.write_text(lethego.generate(args(["plan", "--scope", "east", "--sink",
                                               "orders", "--sink", "search"])))
        records, _ = lethego.load_plan(plan)
        erase, keep, fresh = records[0][-3:]

        def snapshot(phase, db):
            report, _ = lethego.run(args(["capture", str(plan), phase, "--sqlite", str(db)]))
            (folder / phase).write_text(json.dumps(report))

        def insert(db, marker):
            db.executemany("INSERT INTO lethego_markers VALUES('east', ?, ?)",
                           [(sink, marker) for sink in ("orders", "search")])
            db.commit()

        with closing(sqlite3.connect(current)) as db:
            db.execute("CREATE TABLE lethego_markers(scope TEXT, sink TEXT, marker TEXT)")
            insert(db, erase)
            insert(db, keep)
            with closing(sqlite3.connect(archive)) as backup:
                db.backup(backup)
            snapshot("baseline", current)
            db.execute("DELETE FROM lethego_markers WHERE marker=?", (erase,))
            db.commit()
            snapshot("deleted", current)

        with closing(sqlite3.connect(clone)) as db:
            with closing(sqlite3.connect(archive)) as backup:
                backup.backup(db)
            # The intentionally broken path forgets to update the search index.
            sinks = ("orders",) if mode == "miss-index" else ("orders", "search")
            for sink in sinks:
                db.execute("DELETE FROM lethego_markers WHERE marker=? AND sink=?", (erase, sink))
            insert(db, fresh)
            snapshot("restored", current if mode == "stale" else clone)

        return lethego.run(args(["check", str(plan), *[str(folder/p) for p in lethego.PHASES]]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("clean", "miss-index", "stale"))
    report, status = run_drill(parser.parse_args().mode)
    print(json.dumps(report, indent=2))
    raise SystemExit(status)
