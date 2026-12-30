# LetheGo

**The backup is back. Did it bring the deleted record with it?**

by [XoniAdemi](https://github.com/XoniAdemi) · Python 3.11+ · MIT

An empty search result can mean three things. The deletion worked. The index is empty. Or somebody pointed the check at yesterday's export.

LetheGo runs a restore drill with three synthetic markers. One should disappear. One should stay. The third can only arrive after the restore.

## Break a restore locally

```sh
python3 drill.py miss-index
python3 drill.py stale
python3 drill.py clean
```

The first two commands intentionally exit 1. The last exits 0. Each creates temporary SQLite databases, backs up the data, deletes a marker, restores the backup and replays the deletion. The first skips replay for the search index. The second reads the old database. Only the last passes. Both sinks are represented by rows in this local drill.

## Run it against your own recovery exercise

Use an isolated environment and synthetic records. The CLI generates a plan and reads snapshots. Your existing workflow handles insertion, deletion, backup and recovery.

```sh
umask 077
python3 lethego.py plan --scope east --scope west --sink orders --sink search --pairs 2 > plan.csv
```

Each scope and pair has three random marker values. Repeated lines for different sinks describe the same records. Insert each record once at the source and let your normal pipeline carry it to the expected sinks. Start with a fresh plan for each run.

1. Seed `erase` and `keep` as separate synthetic records on the same route. Wait for both to reach every planned sink. Take a backup and capture the baseline.
2. Run your normal deletion for the erase record. Wait for the documented propagation interval. Capture the deleted state.
3. Restore the earlier backup in isolation. Run the normal recovery process, including deletion replay. Insert `fresh` only in the restored environment through its usual write path. Wait for propagation and capture the restored state.

Export each snapshot as `scope,sink,marker` CSV or provide a SQLite file containing a table or view called `lethego_markers` with those three TEXT columns. Project only marker data. Include all relevant partitions so a marker routed to the wrong place remains visible. For SQLite use `--sqlite restored.db` in place of `--csv examples/restored.csv`. The reader opens trusted snapshots in read-only mode.

Try the full command sequence on the bundled evidence first.

```sh
python3 lethego.py capture examples/plan.csv baseline --csv examples/baseline.csv > before.json
python3 lethego.py capture examples/plan.csv deleted --csv examples/deleted.csv > deleted.json
python3 lethego.py capture examples/plan.csv restored --csv examples/restored.csv > restored.json
python3 lethego.py check examples/plan.csv before.json deleted.json restored.json
```

The east search index has resurrected a record. West orders lost its surviving control. Replace `examples/restored.csv` with `examples/clean.csv` and repeat the final two commands for a clean pass.

## Interpret a hold

Count triples are ordered `[erase, keep, fresh]`. A pass requires presence patterns `[1,1,0]`, `[0,1,0]`, `[0,1,1]` in order. Any positive count means present, allowing multiple indexed copies. The tests try all 512 patterns for one location. Only one passes.

- `returned_on_restore` means the marker was observed, disappeared alongside a surviving control, then reappeared with the fresh marker.
- `survived_deletion` or `present_on_restore` means the marker is visible when it should be absent. Inspect the affected sink and its replay path.
- Missing controls, an incomplete baseline or a missing or premature restore marker make the drill unreliable. Confirm the snapshot source and propagation before repeating it.
- `misplaced` counts known markers outside their planned locations. Check partition routing.

Only `check` issues a verdict. Exit 0 means pass, 1 means hold and 2 indicates invalid evidence or an I/O problem. Stop on any nonzero result. Capture success means the snapshot was counted. It does not certify the outcome.

## Trust boundary

Plans contain at most 20,000 checks. Labels use ASCII letters, digits, dots, underscores and hyphens, start with a letter or digit and have at most 80 characters. A SHA-256 digest binds each capture to the ordered plan. It detects accidental mix-ups. Anyone able to edit the evidence could fabricate counts. Keep the files under your existing access controls and record the actual restore ID and timestamps separately.

The result covers observed synthetic paths only. Unlisted sinks, data hidden by access filters, other backups, transformed markers and physical erasure are outside its scope. It cannot establish legal compliance. Test representative paths using the same partitioning and visibility rules as the application.

The name comes from [Lethe, the river of forgetfulness](https://olli.gmu.edu/docstore/600docs/1009-651-DEEP%20ROOTS.%20Mythology%20Lesson%20VII%20Body%20and%20Soul%20Fall%202010t.pdf#page=71). The hard part is staying forgotten.

## Installation and testing

The single file `lethego.py` runs with the Python standard library. For a command on your PATH, use a virtual environment and run the following in this directory.

```sh
python3 -m pip install .
lethego --version
python3 -m unittest discover -s tests -v
```

CSV files must have exactly the named columns in any order. Use UTF-8, with an optional BOM. Values are case-sensitive printable strings of 1 to 512 characters without surrounding whitespace. More specific field limits above take precedence. Use controlled local exports, protect the reports and keep raw data out of source control. Run on a host with appropriate disk, memory and time limits. The program makes no network requests.
