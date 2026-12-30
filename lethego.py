"""Test a deletion through restore using paired synthetic markers."""
import argparse
import csv
import hashlib
import io
import json
import re
import secrets
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

PLAN = "run scope sink pair erase keep fresh"
PHASES = ("baseline", "deleted", "restored")
MAX_CHECKS = 20_000
SAFE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}")


class Invalid(ValueError):
    """Only static messages and record numbers should enter logs."""


def rows(path, schema):
    """Strict, order-independent column contract. Records start at one."""
    fields = schema.split()
    with open(path, encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        header = next(reader, [])
        if sorted(header) != sorted(fields):
            raise Invalid("expected exactly these columns: " + ", ".join(fields))
        indices = [header.index(name) for name in fields]
        for number, row in enumerate(reader, 1):
            if len(row) != len(fields) or any(
                not value or value.strip() != value or len(value) > 512
                or not value.isprintable() for value in row
            ):
                raise Invalid(f"invalid {fields[-1]} input at record {number}")
            yield number, tuple(row[i] for i in indices)


def arguments():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cmd = p.add_subparsers(dest="command", required=True)
    gen = cmd.add_parser("plan", help="emit CSV for an isolated drill")
    gen.add_argument("--scope", action="append", required=True)
    gen.add_argument("--sink", action="append", required=True)
    gen.add_argument("--pairs", type=int, default=1)
    cap = cmd.add_parser("capture", help="record counts from a single snapshot")
    cap.add_argument("plan")
    cap.add_argument("phase", choices=PHASES)
    source = cap.add_mutually_exclusive_group(required=True)
    source.add_argument("--csv")
    source.add_argument("--sqlite", help="snapshot containing lethego_markers")
    check = cmd.add_parser("check")
    check.add_argument("plan")
    for phase in PHASES:
        check.add_argument(phase)
    return p


def generate(args):
    n = len(args.scope) * len(args.sink) * args.pairs
    if not 1 <= n <= MAX_CHECKS:
        raise Invalid("plan must contain 1 to 20000 checks")
    for values in (args.scope, args.sink):
        if len(values) != len(set(values)) or any(not SAFE.fullmatch(v) for v in values):
            raise Invalid("use distinct simple labels for scopes and sinks")
    stream = io.StringIO()
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(PLAN.split())
    run_id = secrets.token_hex(16)
    for scope in args.scope:
        for number in range(1, args.pairs+1):
            erase, keep, fresh = (secrets.token_hex(16) for _ in range(3))
            for sink in args.sink:
                writer.writerow((run_id, scope, sink, number, erase, keep, fresh))
    return stream.getvalue()


def load_plan(path):
    plan, locations, pairs, tokens = [], set(), {}, {}
    for i, record in rows(path, PLAN):
        run_id, scope, sink, pair, erase, keep, fresh = record
        if i > MAX_CHECKS or any(not SAFE.fullmatch(v) for v in record):
            raise Invalid(f"invalid plan at record {i}")
        if (plan and plan[0][0] != run_id) or (scope, sink, pair) in locations:
            raise Invalid(f"mixed run or duplicate location at record {i}")
        locations.add((scope, sink, pair))
        owner = (scope, pair)
        markers = (erase, keep, fresh)
        if len(set(markers)) != 3 or pairs.setdefault(owner, markers) != markers:
            raise Invalid(f"invalid marker pair at record {i}")
        for token in markers:
            if tokens.setdefault(token, owner) != owner:
                raise Invalid(f"reused marker at record {i}")
        plan.append(record)
    if not plan:
        raise Invalid("empty plan")
    ident = hashlib.sha256(json.dumps(plan, separators=(",", ":")).encode()).hexdigest()
    return plan, ident


def scan(args):
    if args.csv is not None:
        for _, row in rows(args.csv, "scope sink marker"):
            yield row
    else:
        uri = Path(args.sqlite).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA query_only=ON")
            sql = "SELECT scope, sink, marker FROM lethego_markers"
            for row in db.execute(sql):
                if any(not isinstance(v, str) for v in row):
                    raise Invalid("expected three text labels per marker")
                yield row


def capture(args, plan, ident):
    expected = {}
    for i, (_, scope, sink, _, erase, keep, fresh) in enumerate(plan):
        expected[erase, scope, sink] = (i, 0)
        expected[keep, scope, sink] = (i, 1)
        expected[fresh, scope, sink] = (i, 2)
    markers = {row[0] for row in expected}
    counts = [[0, 0, 0] for _ in plan]
    unexpected = total = 0
    for scope, sink, token in scan(args):
        if any(not SAFE.fullmatch(v) for v in (scope, sink, token)):
            raise Invalid("expected simple marker labels")
        total += 1
        key = token, scope, sink
        if key in expected:
            i, side = expected[key]
            counts[i][side] += 1
        elif token in markers:
            unexpected += 1
    return dict(schema=1, plan_sha256=ident, phase=args.phase,
                counts=counts, misplaced=unexpected, scanned=total)


def strict_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise Invalid("duplicate capture field")
    return result


def natural(n):
    return type(n) is int and 0 <= n < 2**63


def read_capture(path, phase, ident, length):
    with open(path, "rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise Invalid("capture too large")
    data = json.loads(raw, object_pairs_hook=strict_object)
    if (type(data) is not dict or set(data) !=
            {"schema", "plan_sha256", "phase", "counts", "misplaced", "scanned"}
            or not natural(data["schema"]) or data["schema"] != 1
            or data["phase"] != phase or data["plan_sha256"] != ident
            or not natural(data["misplaced"]) or not natural(data["scanned"])):
        raise Invalid(f"invalid or mismatched {phase} capture")
    counts = data["counts"]
    if (type(counts) is not list or len(counts) != length or any(
            type(pair) is not list or len(pair) != 3 or not all(map(natural, pair))
            for pair in counts)):
        raise Invalid(f"invalid {phase} counts")
    if sum(map(sum, counts)) + data["misplaced"] > data["scanned"]:
        raise Invalid(f"impossible {phase} totals")
    return data


def check(args, plan, ident):
    evidence = [read_capture(getattr(args, p), p, ident, len(plan)) for p in PHASES]
    misplaced = {p: d["misplaced"] for p, d in zip(PHASES, evidence) if d["misplaced"]}
    findings, reasons = [], Counter()
    for i, (_, scope, sink, pair, _, _, _) in enumerate(plan):
        before, deleted, restored = [e["counts"][i] for e in evidence]
        issues = []
        if before[2] or deleted[2]:
            issues.append("premature_restore_marker")
        if not restored[2]:
            issues.append("restore_unconfirmed")
        if min(before[:2]) < 1:
            issues.append("baseline_incomplete")
        for phase, counts in (("deleted", deleted), ("restored", restored)):
            if not counts[1]:
                issues.append(f"{phase}_control_missing")
        if deleted[0]:
            issues.append("survived_deletion")
        if restored[0]:
            observed_gap = (min(before[:2]) and deleted[1] and not deleted[0]
                            and restored[2] and not before[2] and not deleted[2])
            issues.append("returned_on_restore" if observed_gap else "present_on_restore")
        if issues:
            reasons.update(issues)
            findings.append(dict(record=i+1, scope=scope, sink=sink, pair=pair,
                                 issues=issues, baseline=before, deleted=deleted,
                                 restored=restored))
    hold = bool(findings or misplaced)
    return dict(schema=1, plan_sha256=ident, checks=len(plan), findings=findings,
                reasons=reasons, misplaced=misplaced, status="hold" if hold else "pass"), int(hold)


def run(args):
    if args.command == "plan":
        return generate(args), 0
    plan, ident = load_plan(args.plan)
    if args.command == "capture":
        return capture(args, plan, ident), 0
    return check(args, plan, ident)


def main():
    parser = arguments()
    parser.add_argument("--version", action="version", version="%(prog)s 1.0.0")
    args = parser.parse_args()
    try:
        report, status = run(args)
        if isinstance(report, str):
            print(report, end="", flush=True)
            return status
        print(json.dumps(report, sort_keys=True, indent=2, allow_nan=False), flush=True)
        return status
    except Invalid as error:
        parser.error(str(error))
    except (OSError, csv.Error, ValueError, sqlite3.Error, OverflowError, RecursionError):
        parser.error("invalid or inaccessible input, database or output stream")


if __name__ == "__main__":
    raise SystemExit(main())
