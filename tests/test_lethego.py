import itertools
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

import lethego as lg

ROOT = Path(__file__).resolve().parents[1]
EX = ROOT / "examples"


class Restore(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.plan = EX/"plan.csv"

    def execute(self, *args):
        return lg.run(lg.arguments().parse_args(list(map(str, args))))

    def verify(self, phase="restored", modified=None):
        paths = [EX / f"{p}.json" for p in lg.PHASES]
        if modified is not None:
            target = self.folder / "edited"
            target.write_text(json.dumps(modified))
            paths[lg.PHASES.index(phase)] = target
        return self.execute("check", self.plan, *paths)

    def test_cli_drill(self):
        result = subprocess.run([sys.executable, "lethego.py", "check", self.plan,
                                 *[EX/f"{p}.json" for p in lg.PHASES]], cwd=ROOT,
                                text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("test-red", result.stdout)
        self.assertEqual(json.loads(result.stdout)["reasons"],
                         {"returned_on_restore": 1, "restored_control_missing": 1})

    def test_pass(self):
        data, _ = self.execute("capture", self.plan, "restored", "--csv", EX/"clean.csv")
        self.assertEqual(self.verify(modified=data)[1], 0)

    def test_replayed_deleted_data(self):
        data, _ = self.execute("capture", self.plan, "restored", "--csv", EX/"deleted.csv")
        self.assertEqual(self.verify(modified=data)[0]["reasons"], {"restore_unconfirmed": 3})

    def test_empty_sink(self):
        path = self.folder/"empty"
        path.write_text("scope,sink,marker\n")
        data, _ = self.execute("capture", self.plan, "deleted", "--csv", path)
        self.assertEqual(self.verify("deleted",data)[0]["reasons"]["deleted_control_missing"], 3)

    def test_misplaced(self):
        path = self.folder/"mixed"
        path.write_text((EX/"clean.csv").read_text() + "west,orders,test-red\n")
        data, _ = self.execute("capture", self.plan, "restored", "--csv", path)
        report, code = self.verify(modified=data)
        self.assertEqual(code, 1)
        self.assertEqual(report["misplaced"], {"restored": 1})

    def test_schema_and_identity(self):
        valid = json.loads((EX/"deleted.json").read_text())
        for k,v in [("schema", True), ("plan_sha256", "other"), ("phase", "baseline"),
                    ("scanned", 0), ("counts", [[0, 1, False]]*3), ("misplaced", -1)]:
            with self.assertRaises(lg.Invalid):
                self.verify("deleted", {**valid, k:v})

    def test_sqlite(self):
        path = self.folder/"db with #.db"
        db = sqlite3.connect(path)
        db.execute("CREATE TABLE lethego_markers (scope TEXT, sink TEXT, marker TEXT)")
        for _, row in lg.rows(EX/"restored.csv", "scope sink marker"):
            db.execute("INSERT INTO lethego_markers VALUES(?,?,?)", row)
        db.commit()
        db.close()
        initial = path.read_bytes()
        data, _ = self.execute("capture", self.plan, "restored", "--sqlite", path)
        self.assertEqual(data, json.loads((EX/"restored.json").read_text()))
        self.assertEqual(path.read_bytes(), initial)

    def test_generated_plan(self):
        result, _ = self.execute("plan", "--scope", "a", "--scope", "b",
                                 "--sink", "x", "--sink", "y", "--pairs", "3")
        path = self.folder/"plan"
        path.write_text(result)
        plan, _ = lg.load_plan(path)
        self.assertEqual(len(plan),12)
        self.assertEqual(len({v for row in plan for v in row[-3:]}), 18)
        path.write_text(result + result.splitlines()[1] + "\n")
        with self.assertRaises(lg.Invalid):
            lg.load_plan(path)

    def test_all_presence_patterns(self):
        path = self.folder / "plan"
        path.write_text("run,scope,sink,pair,erase,keep,fresh\nr,s,t,p,a,b,c\n")
        _, ident = lg.load_plan(path)
        files = [self.folder / phase for phase in lg.PHASES]
        passes = []
        for bits in itertools.product([0,1], repeat=9):
            for i, file in enumerate(files):
                data = dict(schema=1, phase=lg.PHASES[i], plan_sha256=ident,
                            counts=[bits[i*3:i*3+3]], scanned=3, misplaced=0)
                file.write_text(json.dumps(data))
            if self.execute("check", path, *files)[1] == 0:
                passes.append(bits)
        self.assertEqual(passes, [(1,1,0, 0,1,0, 0,1,1)])

    def test_real_backup(self):
        from drill import run_drill
        self.assertEqual(run_drill("clean")[1], 0)
        self.assertEqual(run_drill("miss-index")[0]["reasons"], {"returned_on_restore": 1})
        self.assertEqual(run_drill("stale")[0]["reasons"], {"restore_unconfirmed": 2})
