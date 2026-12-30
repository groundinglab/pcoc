#!/usr/bin/env python3
"""D4 tests-first set: Rust lint in pcoc CI (.github/scripts/rust-lint.sh and the rust-lint job).

Drafted by QA bot from ticket draft D4 r1 (TC-04 to TC-10) before the Ticket stamp.
Usage:
  python3 run.py [--base] [--repo DIR] [--only ID[,ID...]]
    --base   fail-first mode: new tests are expected to FAIL on an assertion,
             guard tests are expected to PASS. Exit 0 only if every test meets that.
    --repo   repository under test (default: the repository that contains this directory)
    --only   run a subset, e.g. --only D4-T03,D4-T09
Result lines end with the failure cause: cause=assertion, or
cause=crash|timeout|command-not-executable|fixture-error.
Held-out cases are not in this directory.
"""
import copy, hashlib, json, os, re, shutil, subprocess, sys, tempfile

try:
    import yaml
except ImportError:
    yaml = None

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
PIN = "5ae2ef2c4309d4eb8bb34c4a83b87c7cffbe32a4"
BASE_CI_SHA = "b51675fa9caf578469b175ee6c9c7a49061a4bd87bbf9d813cfd2efa4d9acd83"
BASE_CHANGES_SHA = "acbdd6db9c1d332a9ff6d4fb33484f5848d2ccc3770f651097076473990dfa4c"
SCRIPT_REL = ".github/scripts/rust-lint.sh"
CI_REL = ".github/workflows/ci.yml"
CHANGES_REL = ".github/scripts/changes.sh"
UNITS = {
    "rust": "sdk/rust",
    "gate": "services/admission-gate",
    "claims": "services/admission-claims",
    "bari": "services/bari",
    "index": "services/index",
}
UNIT_KEYS = ["rust", "gate", "claims", "bari", "index"]
TOP_FIELDS = ["commit", "mode", "units", "totals", "status"]
UNIT_FIELDS = ["unit", "path", "rustc_version", "cargo_fmt_version", "cargo_clippy_version",
               "fmt_exit", "clippy_exit", "fmt_files", "clippy_warnings", "compiler_warnings",
               "errors", "status", "lint_counts"]
COUNT_FIELDS = ["fmt_files", "clippy_warnings", "compiler_warnings", "errors"]
UNIT_STATUSES = {"clean", "findings", "error", "not run", "skipped"}
CHECKOUT = "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1"
RUN_TIMEOUT = 1500
BT = chr(96)


class T:
    def __init__(self):
        self.fails = []
        self.cause = ""

    def fail(self, msg):
        self.fails.append(msg)

    def cause_(self, c):
        if not self.cause:
            self.cause = c


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run(cmd, cwd=None, env=None, timeout=RUN_TIMEOUT):
    try:
        p = subprocess.run(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, text=True, errors="replace")
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except FileNotFoundError:
        return 127, "", "command not found"


def git(repo, *args):
    return run(["git", "-C", repo] + list(args), timeout=300)


WORK = None
REPO = None


def tmpdir(prefix="t."):
    return tempfile.mkdtemp(prefix=prefix, dir=WORK)


def script_path():
    return os.path.join(REPO, SCRIPT_REL)


def need_script(t):
    if not os.path.isfile(script_path()):
        t.fail(f"{SCRIPT_REL} does not exist")
        return False
    return True


class Result:
    pass


def lint(t, args, env_extra=None, path_prefix=None):
    """Run rust-lint.sh from the repository root: rust-lint.sh --mode M --out DIR <selector>."""
    if not need_script(t):
        return None
    out = tmpdir("out.")
    summ = os.path.join(tmpdir("sum."), "summary.md")
    open(summ, "w").close()
    env = dict(os.environ)
    env.pop("GITHUB_STEP_SUMMARY", None)
    env["GITHUB_STEP_SUMMARY"] = summ
    if path_prefix:
        env["PATH"] = path_prefix + os.pathsep + env["PATH"]
    if env_extra:
        env.update(env_extra)
    rc, so, se = run(["bash", script_path(), args[0], args[1], "--out", out] + args[2:], cwd=REPO, env=env)
    r = Result()
    r.rc, r.out, r.err, r.outdir = rc, so, se, out
    r.summary = open(summ).read() if os.path.exists(summ) else ""
    r.report = None
    rp = os.path.join(out, "report.json")
    if os.path.isfile(rp):
        try:
            r.report = json.load(open(rp))
        except Exception as e:
            t.fail(f"report.json is not valid JSON: {e}")
    if isinstance(r.report, dict):
        label = " ".join(str(a) for a in args[:2]) + " " + " ".join(str(a) for a in args[2:3])
        for u in units_of(r.report):
            check_count_contract(t, u, label)
            if "--fixture" in args:
                fx = args[args.index("--fixture") + 1]
                want_unit = os.path.basename(os.path.normpath(fx))
                if u.get("unit") != want_unit:
                    t.fail(f"{label}: fixture unit is {u.get('unit')!r}, expected directory name {want_unit!r}")
                if u.get("path") != fx:
                    t.fail(f"{label}: fixture path in report.json is {u.get('path')!r}, expected the --fixture argument {fx!r}")
                for where, text in (("printed summary", r.out), ("GITHUB_STEP_SUMMARY", r.summary)):
                    rows = summary_rows(text)
                    if not rows or "path" not in rows[0] or "unit" not in rows[0]:
                        t.fail(f"{label}: {where} has no unit and path columns for the fixture")
                        continue
                    ui, pi = rows[0].index("unit"), rows[0].index("path")
                    match = [row[pi] for row in rows[1:] if max(ui, pi) < len(row) and row[ui] == u.get("unit")]
                    if match != [fx]:
                        t.fail(f"{label}: fixture path in {where} is {match!r}, expected the --fixture argument {fx!r}")
    if rc >= 128:
        t.cause_("crash")
    elif rc == 124:
        t.cause_("timeout")
    elif rc == 126:
        t.cause_("command-not-executable")
    return r


def materialise(name):
    d = os.path.join(tmpdir("fx."), name)
    shutil.copytree(os.path.join(FIX, "crates", name), d)
    return d


def fixture_args(mode, name):
    return ["--mode", mode, "--fixture", materialise(name)]


def expect_exit(t, r, want, label=""):
    if r.rc != want:
        t.fail(f"{label + ': ' if label else ''}expected exit {want}, got exit {r.rc}")


def need_report(t, r, label=""):
    if r is None:
        return None
    pre = (label + ": ") if label else ""
    if r.report is None:
        t.fail(pre + "report.json not written to the --out directory")
        return None
    rep = r.report
    if not isinstance(rep, dict):
        t.fail(pre + "report.json is not a JSON object")
        return None
    for f in TOP_FIELDS:
        if f not in rep:
            t.fail(pre + f"report.json missing field: {f}")
    return rep


def units_of(rep):
    u = rep.get("units")
    return [x for x in u if isinstance(x, dict)] if isinstance(u, list) else []


def unit_key(u):
    return str(u.get("unit", ""))


def check_repo_units(t, rep, label):
    for u in units_of(rep):
        k = u.get("unit")
        if not isinstance(k, str) or k not in UNITS:
            t.fail(f"{label}: unit {k!r} is not exactly a changes.sh key in {UNIT_KEYS}")
        elif u.get("path") != UNITS[k]:
            t.fail(f"{label}: unit {k!r} path is {u.get('path')!r}, expected {UNITS[k]!r}")
        check_unit_shape(t, u, label)


def check_null_counts(t, u, label):
    for f in COUNT_FIELDS:
        if f not in u:
            t.fail(f"{label}: unit {u.get('unit')!r} missing {f}, expected null")
        elif u[f] is not None:
            t.fail(f"{label}: unit {u.get('unit')!r} status {u.get('status')!r} has {f} {u[f]!r}, expected null")


def check_unit_shape(t, u, label=""):
    pre = (label + ": ") if label else ""
    for f in UNIT_FIELDS:
        if f not in u:
            t.fail(pre + f"unit entry missing field: {f}")
    if "status" in u and (not isinstance(u["status"], str) or u["status"] not in UNIT_STATUSES):
        t.fail(pre + f"unit status {u['status']!r} not in {sorted(UNIT_STATUSES)}")
    if "lint_counts" in u and not isinstance(u["lint_counts"], dict):
        t.fail(pre + "lint_counts is not an object")


def is_count(v):
    return type(v) is int and v >= 0


def check_count_contract(t, u, label):
    """CoS clarification 6, corrected: statuses and counts per unit."""
    pre = f"{label}: unit {u.get('unit')!r}"
    st = u.get("status")
    if not isinstance(st, str) or st not in UNIT_STATUSES:
        t.fail(f"{pre} status {st!r} not in {sorted(UNIT_STATUSES)}")
        return
    missing = [f for f in COUNT_FIELDS if f not in u]
    if missing:
        t.fail(f"{pre} missing count fields {missing}")
        return
    if st in ("clean", "findings"):
        for f in COUNT_FIELDS:
            if not is_count(u[f]):
                t.fail(f"{pre} status {st!r} has {f} {u[f]!r}, expected a non-negative integer")
    elif st in ("not run", "skipped"):
        check_null_counts(t, u, label)
    elif st == "error":
        if not is_count(u["errors"]) or u["errors"] < 1:
            t.fail(f"{pre} status 'error' has errors {u['errors']!r}, expected an integer of 1 or more")
        for f in COUNT_FIELDS:
            if f != "errors" and u[f] is not None and not is_count(u[f]):
                t.fail(f"{pre} status 'error' has {f} {u[f]!r}, expected null or a non-negative integer")
    # A step whose exit code is explicitly null did not run, so its counts are null.
    if "fmt_exit" in u and u["fmt_exit"] is None and u["fmt_files"] is not None:
        t.fail(f"{pre} fmt_exit is null but fmt_files is {u['fmt_files']!r}, expected null")
    if "clippy_exit" in u and u["clippy_exit"] is None:
        for f in ("clippy_warnings", "compiler_warnings"):
            if u[f] is not None:
                t.fail(f"{pre} clippy_exit is null but {f} is {u[f]!r}, expected null")
    # Each step that did run reports integer counts.
    if is_count(u.get("fmt_exit")) and u["fmt_exit"] == 0 and not is_count(u["fmt_files"]):
        t.fail(f"{pre} fmt ran and exited 0 but fmt_files is {u['fmt_files']!r}, expected an integer")


def check_totals(t, rep, label=""):
    pre = (label + ": ") if label else ""
    tot = rep.get("totals")
    if not isinstance(tot, dict):
        t.fail(pre + "totals is not an object")
        return
    for f in COUNT_FIELDS:
        vals = [u.get(f) for u in units_of(rep)]
        if any(v is None for v in vals):
            continue
        want = sum(v for v in vals if isinstance(v, int))
        if tot.get(f) != want:
            t.fail(pre + f"totals.{f} is {tot.get(f)!r}, sum of units is {want}")


def check_commit(t, rep, label=""):
    head = git(REPO, "rev-parse", "HEAD")[1].strip()
    if rep.get("commit") != head:
        t.fail(f"{label + ': ' if label else ''}commit is {rep.get('commit')!r}, git rev-parse HEAD is {head!r}")


def summary_rows(text):
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            rows.append([c.strip().strip(BT).strip() for c in s.strip("|").split("|")])
    return rows


def check_summary(t, r, rep, label=""):
    pre = (label + ": ") if label else ""
    printed = summary_rows(r.out)
    appended = summary_rows(r.summary)
    if not printed:
        t.fail(pre + "no Markdown table printed to stdout")
    if not appended:
        t.fail(pre + "no Markdown table appended to GITHUB_STEP_SUMMARY")
    if printed and appended and printed != appended:
        t.fail(pre + "printed table and GITHUB_STEP_SUMMARY table differ")
    rows = appended or printed
    if not rows:
        return
    header = rows[0]
    want_header = ["unit", "path", "status"] + COUNT_FIELDS
    if header != want_header:
        t.fail(pre + f"summary table columns are {header}, expected {want_header}")
    cols = {}
    for f in want_header:
        if f not in header:
            t.fail(pre + f"summary table has no {f} column")
        else:
            cols[f] = header.index(f)
    data = [row for row in rows[1:] if not all(re.fullmatch(r":?-+:?", c) for c in row)]
    for u in units_of(rep):
        name = str(u.get("unit", ""))
        if "unit" not in cols:
            break
        ui = cols["unit"]
        match = [row for row in data if ui < len(row) and row[ui] == name]
        if not match:
            t.fail(pre + f"summary table has no row for unit {name!r}")
            continue
        if len(match) != 1:
            t.fail(pre + f"summary table has {len(match)} rows for unit {name!r}, expected one")
            continue
        row = match[0]
        for f, i in cols.items():
            if i >= len(row):
                t.fail(pre + f"summary row for unit {name!r} has no {f} cell")
                continue
            cell = row[i]
            v = u.get(f)
            if v is None:
                if cell not in ("", "-", "null", "n/a", "not run"):
                    t.fail(pre + f"summary {f} for unit {name!r} is {cell!r}, report.json has null")
            elif cell != str(v):
                t.fail(pre + f"summary {f} for unit {name!r} is {cell!r}, report.json has {v}")


def one_unit(t, rep, label=""):
    us = units_of(rep)
    if len(us) != 1:
        t.fail(f"{label + ': ' if label else ''}expected exactly one unit in a --fixture run, got {len(us)}")
        return None
    check_unit_shape(t, us[0], label)
    return us[0]


def expect_counts(t, u, label, **want):
    if u is None:
        return
    for f, v in want.items():
        if u.get(f) != v:
            t.fail(f"{label}: {f} is {u.get(f)!r}, expected {v}")


def expect_status(t, rep, want, label=""):
    if rep.get("status") != want:
        t.fail(f"{label + ': ' if label else ''}overall status is {rep.get('status')!r}, expected {want!r}")


def fixture_run(t, mode, name):
    label = f"{mode} {name}"
    r = lint(t, fixture_args(mode, name))
    if r is None:
        return None, None, None
    rep = need_report(t, r, label)
    u = None
    if rep is not None:
        if rep.get("mode") != mode:
            t.fail(f"{label}: report mode is {rep.get('mode')!r}, expected {mode!r}")
        check_commit(t, rep, label)
        u = one_unit(t, rep, label)
        if u is not None:
            want_unit_status = {"f-clean": "clean", "f-fmt": "findings", "f-clippy": "findings", "f-error": "error"}[name]
            if u.get("status") != want_unit_status:
                t.fail(f"{label}: unit status is {u.get('status')!r}, expected {want_unit_status!r}")
            for f in ("fmt_files", "clippy_warnings", "compiler_warnings", "errors"):
                if not is_count(u.get(f)):
                    t.fail(f"{label}: {f} is {u.get(f)!r}, expected an integer because both lint steps ran")
        check_totals(t, rep, label)
        check_summary(t, r, rep, label)
    return r, rep, u


def load_yaml(path):
    with open(path) as f:
        return yaml.safe_load(f)


def ci_doc(repo=None):
    return load_yaml(os.path.join(repo or REPO, CI_REL))


def base_ci_doc():
    return load_yaml(os.path.join(FIX, "base", "ci.yml"))


def norm(x):
    if isinstance(x, dict):
        return {("on" if k is True else str(k)): norm(v) for k, v in x.items()}
    if isinstance(x, list):
        return [norm(v) for v in x]
    if isinstance(x, bool) or x is None:
        return x
    return str(x)


def steps_of(job):
    return [s for s in (job.get("steps") or []) if isinstance(s, dict)]


def job_steps_text(job):
    return "\n".join(str(s.get("run", "")) for s in steps_of(job))


def job_env(job):
    env = dict(job.get("env") or {})
    for s in steps_of(job):
        env.update(s.get("env") or {})
    return {str(k): str(v) for k, v in env.items()}


def lint_invocations(job):
    return [l.strip() for l in job_steps_text(job).splitlines()
            if "rust-lint.sh" in l and not l.strip().startswith("#")]


# ------------------------------------------------------------------ guards
def tree_snapshot(repo):
    st = git(repo, "status", "--porcelain", "--untracked-files=all")[1]
    files = {}
    for root, dirs, names in os.walk(repo):
        if ".git" in dirs:
            dirs.remove(".git")
        dirs[:] = [d for d in dirs if d != "target"]
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, repo)
            try:
                files[rel] = sha256(p)
            except OSError:
                pass
    return st, files


def make_changes_repo():
    d = os.path.join(tmpdir("chg."), "repo")
    rc, _, err = run(["git", "clone", "-q", "--no-hardlinks", REPO, d], timeout=300)
    if rc != 0:
        raise RuntimeError("clone failed: " + err)
    if git(d, "checkout", "-q", "--detach", PIN)[0] != 0:
        raise RuntimeError("pin not in clone")
    git(d, "config", "user.name", "QA fixture")
    git(d, "config", "user.email", "qa-fixture")
    return d


CHANGES_CASES = [
    ("services/admission-claims/", ["claims"]),
    ("sdk/rust/", ["rust", "gate"]),
    ("services/bari/", ["bari", "index"]),
    (".github/", UNIT_KEYS),
    ("sdk/csharp/", []),
    ("README.md", []),
]


def changes_outputs(d, path):
    base = git(d, "rev-parse", "HEAD")[1].strip()
    target = os.path.join(d, path, "qa-d4-probe.txt") if path.endswith("/") else os.path.join(d, path)
    with open(target, "a") as f:
        f.write("qa d4 path probe\n")
    git(d, "add", "-A")
    rc, _, err = git(d, "commit", "-q", "-m", "qa d4 path probe")
    if rc != 0:
        raise RuntimeError("commit failed: " + err)
    rc, out, err = run(["bash", os.path.join(d, CHANGES_REL), base, "HEAD"], cwd=d, timeout=120)
    git(d, "reset", "-q", "--hard", base)
    kv = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    return rc, kv, out


def selected(kv):
    return [k for k in UNIT_KEYS if kv.get(k) == "true"]


def t_D4_G01(t):
    p = os.path.join(REPO, CHANGES_REL)
    if sha256(p) != BASE_CHANGES_SHA:
        t.fail(f"{CHANGES_REL} sha256 {sha256(p)} differs from the pin {BASE_CHANGES_SHA}")
    d = make_changes_repo()
    for path, want in CHANGES_CASES:
        rc, kv, out = changes_outputs(d, path)
        got = selected(kv)
        if rc != 0:
            t.fail(f"changes.sh exited {rc} for {path}")
        if got != want:
            t.fail(f"change under {path}: in-scope keys true = {got}, expected {want}")


def t_D4_G02(t):
    cur = norm(ci_doc())
    base = norm(base_ci_doc())
    for k in base:
        if k != "jobs" and cur.get(k) != base[k]:
            t.fail(f"ci.yml top-level '{k}' changed from the pin")
    for k in cur:
        if k not in base:
            t.fail(f"ci.yml top-level '{k}' added")
    bj, cj = base["jobs"], cur.get("jobs", {})
    for name, job in bj.items():
        if name not in cj:
            t.fail(f"existing job '{name}' removed")
            continue
        if name == "ci-ok":
            b2, c2 = copy.deepcopy(job), copy.deepcopy(cj[name])
            bn = list(b2.get("needs", []))
            cn = [n for n in c2.get("needs", []) if n != "rust-lint"]
            if bn != cn:
                t.fail(f"ci-ok.needs changed beyond adding rust-lint: {cn} vs pin {bn}")
            b2.pop("needs", None)
            c2.pop("needs", None)
            if b2 != c2:
                t.fail("ci-ok changed beyond adding rust-lint to needs")
        elif cj[name] != job:
            t.fail(f"existing job '{name}' changed from the pin")
    for name in cj:
        if name not in bj and name != "rust-lint":
            t.fail(f"unexpected new job '{name}'")
    for name, job in cj.items():
        if job.get("runs-on") != ["self-hosted", "linux", "pcoc-heavy"]:
            t.fail(f"job '{name}' runner labels are {job.get('runs-on')!r}")


def ci_ok_scripts(doc):
    guard = agg = None
    for s in steps_of(doc["jobs"]["ci-ok"]):
        if s.get("name") == "missing-job guard (needs == every other job)":
            guard = s.get("run", "")
        if s.get("name") == "aggregate":
            agg = s.get("run", "")
    return guard, agg


def extract_py(run_text):
    m = re.search(r"python3 - <<'PY'\n(.*?)\n\s*PY\s*$", run_text or "", re.S)
    if not m:
        return None
    lines = m.group(1).splitlines()
    ind = min(len(l) - len(l.lstrip()) for l in lines if l.strip())
    return "\n".join(l[ind:] for l in lines) + "\n"


def run_ci_ok(t, doc, results, repo=None):
    guard, agg = ci_ok_scripts(doc)
    if extract_py(guard) is None or extract_py(agg) is None:
        t.fail("ci-ok guard or aggregate step not found")
        return None, None
    env = dict(os.environ)
    env["NEEDS"] = json.dumps({k: {"result": v} for k, v in results.items()})
    env["FORK_PR"] = "false"
    g = run(["python3", "-c", extract_py(guard)], cwd=repo or REPO, env=env, timeout=60)
    a = run(["python3", "-c", extract_py(agg)], cwd=repo or REPO, env=env, timeout=60)
    return g, a


def all_success(doc):
    return {n: "success" for n in doc["jobs"] if n != "ci-ok"}


def t_D4_G03(t):
    doc = ci_doc()
    base = base_ci_doc()
    if extract_py(ci_ok_scripts(doc)[0]) != extract_py(ci_ok_scripts(base)[0]):
        t.fail("ci-ok missing-job guard script changed from the pin")
    if extract_py(ci_ok_scripts(doc)[1]) != extract_py(ci_ok_scripts(base)[1]):
        t.fail("ci-ok aggregate script changed from the pin")
    g, a = run_ci_ok(t, doc, all_success(doc))
    if g and g[0] != 0:
        t.fail(f"all success: guard exited {g[0]}: {g[2].strip()}")
    if a and a[0] != 0:
        t.fail(f"all success: aggregate exited {a[0]}: {a[2].strip()}")
    cases = [("services", "failure", True), ("sdk", "cancelled", True),
             ("desktop", "failure", False), ("retired-term", "failure", False),
             ("docs", "skipped", False), ("gitleaks", "skipped", True),
             ("changes", "skipped", True)]
    for job, result, want_fail in cases:
        res = all_success(doc)
        res[job] = result
        g, a = run_ci_ok(t, doc, res)
        if a is None:
            continue
        failed = a[0] != 0
        if failed != want_fail:
            t.fail(f"{job}={result}: aggregate {'failed' if failed else 'passed'}, expected {'fail' if want_fail else 'pass'}")
    res = all_success(doc)
    res.pop("docs", None)
    g, a = run_ci_ok(t, doc, res)
    if g and g[0] == 0:
        t.fail("missing-job guard passed with docs missing from needs")


# ------------------------------------------------------------------ new tests
def t_D4_T01(t):
    if not need_script(t):
        return
    cases = [("f-fmt", {"fmt_files": 1, "clippy_warnings": 0}),
             ("f-clippy", {"fmt_files": 0, "clippy_warnings": 1}),
             ("f-clean", {"fmt_files": 0, "clippy_warnings": 0, "compiler_warnings": 0, "errors": 0})]
    for name, want in cases:
        r, rep, u = fixture_run(t, "report", name)
        if r is None:
            continue
        expect_exit(t, r, 0, f"report {name}")
        expect_counts(t, u, f"report {name}", **want)
        if rep is not None:
            expect_status(t, rep, "complete", f"report {name}")
        if name == "f-clippy" and u is not None and isinstance(u.get("lint_counts"), dict):
            got = u["lint_counts"].get("clippy::needless_return")
            if got != 1:
                t.fail(f"report f-clippy: lint_counts['clippy::needless_return'] is {got!r}, expected 1")


def t_D4_T02(t):
    r, rep, u = fixture_run(t, "report", "f-error")
    if r is None:
        return
    expect_exit(t, r, 1, "report f-error")
    if rep is not None:
        expect_status(t, rep, "incomplete", "report f-error")
    if u is not None:
        if not isinstance(u.get("errors"), int) or u.get("errors") < 1:
            t.fail(f"report f-error: errors is {u.get('errors')!r}, expected at least 1 recorded error")
        if u.get("status") != "error":
            t.fail(f"report f-error: unit status is {u.get('status')!r}, expected 'error'")


def enforce_bad(t, name, want):
    r, rep, u = fixture_run(t, "enforce", name)
    if r is None:
        return
    expect_exit(t, r, 1, f"enforce {name}")
    expect_counts(t, u, f"enforce {name}", **want)


def t_D4_T03(t):
    enforce_bad(t, "f-fmt", {"fmt_files": 1, "clippy_warnings": 0})


def t_D4_T04(t):
    enforce_bad(t, "f-clippy", {"clippy_warnings": 1, "fmt_files": 0})


def rust_lint_job(t):
    doc = ci_doc()
    job = (doc.get("jobs") or {}).get("rust-lint")
    if job is None:
        t.fail("ci.yml has no rust-lint job")
    return doc, job


def t_D4_T05(t):
    if need_script(t):
        r, rep, u = fixture_run(t, "enforce", "f-clean")
        if r is not None:
            expect_exit(t, r, 0, "enforce f-clean")
            expect_counts(t, u, "enforce f-clean", fmt_files=0, clippy_warnings=0, compiler_warnings=0, errors=0)
    doc, job = rust_lint_job(t)
    if job is None:
        return
    inv = lint_invocations(job)
    if not inv:
        t.fail("rust-lint job does not call rust-lint.sh")
    else:
        if not any(re.search(r"--mode[ =]enforce\b", l) for l in inv):
            t.fail(f"rust-lint job does not call the script with --mode enforce: {inv}")
        if any(re.search(r"--mode[ =]report\b", l) for l in inv):
            t.fail("rust-lint job still calls the script in report mode (the final tree must enforce)")
    if job.get("runs-on") != ["self-hosted", "linux", "pcoc-heavy"]:
        t.fail(f"rust-lint runner labels are {job.get('runs-on')!r}, expected [self-hosted, linux, pcoc-heavy]")
    needs = job.get("needs")
    needs = [needs] if isinstance(needs, str) else (needs or [])
    if "changes" not in needs:
        t.fail(f"rust-lint needs is {needs!r}, expected changes")
    if str(job.get("timeout-minutes")) != "25":
        t.fail(f"rust-lint timeout-minutes is {job.get('timeout-minutes')!r}, expected 25")
    ifs = str(job.get("if", ""))
    if "github.event.pull_request.head.repo.full_name == github.repository" not in ifs:
        t.fail("rust-lint if lacks the fork-PR refusal used by the other jobs")
    if "github.event_name != 'push'" not in ifs:
        t.fail("rust-lint if does not skip on push")
    for k in UNIT_KEYS:
        if f"needs.changes.outputs.{k} == 'true'" not in ifs:
            t.fail(f"rust-lint if does not run on changes output {k}")
    if str(job.get("continue-on-error", "false")).lower() != "false":
        t.fail("rust-lint uses continue-on-error")
    for s in steps_of(job):
        if str(s.get("continue-on-error", "false")).lower() != "false":
            t.fail("a rust-lint step uses continue-on-error")
    co = [s for s in steps_of(job) if str(s.get("uses", "")).startswith("actions/checkout@")]
    if not co:
        t.fail("rust-lint has no actions/checkout step")
    for s in co:
        if s.get("uses") != CHECKOUT:
            t.fail(f"rust-lint checkout is {s.get('uses')!r}, expected the pinned {CHECKOUT}")
        if str((s.get("with") or {}).get("persist-credentials")).lower() != "false":
            t.fail("rust-lint checkout does not set persist-credentials: false")
    if "sparse-checkout" in job_steps_text(job):
        t.fail("rust-lint uses a sparse checkout; TC-08 says a full checkout")
    env = job_env(job)
    if env.get("RUSTUP_AUTO_INSTALL") != "0":
        t.fail(f"RUSTUP_AUTO_INSTALL is {env.get('RUSTUP_AUTO_INSTALL')!r} on rust-lint, expected 0")
    if "rust-lint" not in (doc["jobs"]["ci-ok"].get("needs") or []):
        t.fail("rust-lint is absent from ci-ok.needs")


def t_D4_T06(t):
    r = lint(t, ["--mode", "enforce", "--all"])
    if r is None:
        return
    expect_exit(t, r, 0, "enforce --all")
    rep = need_report(t, r, "enforce --all")
    if rep is None:
        return
    check_commit(t, rep, "enforce --all")
    expect_status(t, rep, "complete", "enforce --all")
    got = sorted(unit_key(u) for u in units_of(rep))
    if got != sorted(UNIT_KEYS):
        t.fail(f"--all units are {got}, expected {sorted(UNIT_KEYS)}")
    check_repo_units(t, rep, "enforce --all")
    for u in units_of(rep):
        check_unit_shape(t, u, "enforce --all")
        k = unit_key(u)
        expect_counts(t, u, f"enforce --all {k}", fmt_files=0, clippy_warnings=0, compiler_warnings=0, errors=0)
        if u.get("status") != "clean":
            t.fail(f"enforce --all {k}: unit status is {u.get('status')!r}, expected 'clean'")
        if not str(u.get("rustc_version", "")).startswith("rustc 1.99.0"):
            t.fail(f"enforce --all {k}: rustc_version is {u.get('rustc_version')!r}, expected rustc 1.99.0")
    check_totals(t, rep, "enforce --all")
    check_summary(t, r, rep, "enforce --all")


def t_D4_T07(t):
    have = need_script(t)
    d = make_changes_repo()
    for path, want in CHANGES_CASES:
        rc, kv, out = changes_outputs(d, path)
        got = selected(kv)
        if got != want:
            t.fail(f"change under {path}: changes.sh in-scope keys true = {got}, expected {want} (path filter changed)")
        if not have or not want:
            continue
        cf = os.path.join(tmpdir("cf."), "changes.txt")
        with open(cf, "w") as f:
            f.write(out)
        r = lint(t, ["--mode", "report", "--changes", cf])
        if r is None:
            continue
        rep = need_report(t, r, f"--changes {path}")
        if rep is None:
            continue
        check_repo_units(t, rep, f"--changes {path}")
        ran = sorted(unit_key(u) for u in units_of(rep) if u.get("status") not in ("skipped", "not run"))
        if ran != sorted(want):
            t.fail(f"--changes for {path}: units checked = {ran}, expected {sorted(want)}")
        check_summary(t, r, rep, f"--changes {path}")
    if not have:
        return
    doc, job = rust_lint_job(t)
    if job is None:
        return
    text = job_steps_text(job) + json.dumps(job_env(job))
    inv = lint_invocations(job)
    if not any("--changes" in l for l in inv):
        t.fail(f"rust-lint job does not call the script with --changes: {inv}")
    for k in UNIT_KEYS:
        if f"needs.changes.outputs.{k}" not in text:
            t.fail(f"rust-lint job does not pass changes output {k}")


def t_D4_T14(t):
    if not need_script(t):
        return
    d = make_changes_repo()
    for path in ("sdk/csharp/", "README.md"):
        rc, kv, out = changes_outputs(d, path)
        if rc != 0 or selected(kv) != []:
            t.fail(f"change under {path}: changes.sh exit {rc}, in-scope keys true = {selected(kv)}, expected none")
            continue
        cf = os.path.join(tmpdir("cf."), "changes.txt")
        with open(cf, "w") as f:
            f.write(out)
        for mode in ("report", "enforce"):
            label = f"{mode} --changes {path}"
            r = lint(t, ["--mode", mode, "--changes", cf])
            if r is None:
                return
            expect_exit(t, r, 0, label)
            rep = need_report(t, r, label)
            if rep is None:
                continue
            check_commit(t, rep, label)
            expect_status(t, rep, "skipped", label)
            if isinstance(rep.get("units"), list) and len(rep["units"]) != len(UNIT_KEYS):
                t.fail(f"{label}: report lists {len(rep['units'])} units, expected 5")
            got = sorted(unit_key(u) for u in units_of(rep))
            if got != sorted(UNIT_KEYS):
                t.fail(f"{label}: units are {got}, expected {sorted(UNIT_KEYS)}")
            check_repo_units(t, rep, label)
            for u in units_of(rep):
                if u.get("status") != "skipped":
                    t.fail(f"{label}: unit {u.get('unit')!r} status is {u.get('status')!r}, expected 'skipped'")
            check_summary(t, r, rep, label)


def t_D4_T08(t):
    doc, job = rust_lint_job(t)
    if job is None:
        return
    if "rust-lint" not in (doc["jobs"]["ci-ok"].get("needs") or []):
        t.fail("rust-lint is absent from ci-ok.needs")
    m = copy.deepcopy(doc)
    m["jobs"]["ci-ok"]["needs"] = [n for n in m["jobs"]["ci-ok"]["needs"] if n != "rust-lint"]
    d = tmpdir("wf.")
    os.makedirs(os.path.join(d, ".github", "workflows"))
    with open(os.path.join(d, CI_REL), "w") as f:
        yaml.safe_dump(m, f, sort_keys=False)
    # NEEDS is toJSON(needs) of ci-ok, so it holds exactly the jobs listed in ci-ok.needs
    res = {n: "success" for n in m["jobs"]["ci-ok"]["needs"]}
    g, a = run_ci_ok(t, m, res, repo=d)
    if g and g[0] == 0:
        t.fail("missing-job guard passed with rust-lint absent from ci-ok.needs")
    res = all_success(doc)
    res["rust-lint"] = "failure"
    g, a = run_ci_ok(t, doc, res)
    if a and a[0] == 0:
        t.fail("ci-ok aggregate passed with rust-lint=failure")
    res = all_success(doc)
    res["rust-lint"] = "skipped"
    g, a = run_ci_ok(t, doc, res)
    if a and a[0] != 0:
        t.fail(f"ci-ok aggregate failed with rust-lint=skipped: {a[2].strip()}")
    if g and g[0] != 0:
        t.fail(f"missing-job guard failed with rust-lint skipped: {g[2].strip()}")


def t_D4_T09(t):
    if not need_script(t):
        return
    r = lint(t, ["--mode", "bogus", "--fixture", materialise("f-clean")])
    if r is not None:
        expect_exit(t, r, 2, "unknown mode")
    r = lint(t, ["--mode", "enforce"])
    if r is not None:
        expect_exit(t, r, 2, "no unit selector")


def parse_toolchain(path):
    if not os.path.isfile(path):
        return None
    import tomllib
    with open(path, "rb") as f:
        d = tomllib.load(f)
    return d.get("toolchain", {}) or {}


EXISTING_TOOLCHAINS = ["sdk/rust/rust-toolchain.toml", "services/admission-gate/rust-toolchain.toml",
                       "apps/desktop/rust-toolchain.toml", "apps/desktop-windows/rust-toolchain.toml"]


def t_D4_T10(t):
    root = parse_toolchain(os.path.join(REPO, "rust-toolchain.toml"))
    if root is None:
        t.fail("root rust-toolchain.toml does not exist")
    else:
        if str(root.get("channel")) != "1.99.0":
            t.fail(f"root rust-toolchain.toml channel is {root.get('channel')!r}, expected 1.99.0")
        if root.get("profile") != "minimal":
            t.fail(f"root rust-toolchain.toml profile is {root.get('profile')!r}, expected minimal")
        for c in ("rustfmt", "clippy"):
            if c not in (root.get("components") or []):
                t.fail(f"root rust-toolchain.toml components lack {c}")
    for rel in EXISTING_TOOLCHAINS:
        cur = parse_toolchain(os.path.join(REPO, rel))
        base = parse_toolchain(os.path.join(FIX, "base", rel))
        if cur is None:
            t.fail(f"{rel} removed")
            continue
        for key in set(base) | set(cur):
            if key != "components" and cur.get(key) != base.get(key):
                t.fail(f"{rel} {key} changed from {base.get(key)!r} to {cur.get(key)!r}")
        for c in ("rustfmt", "clippy"):
            if c not in (cur.get("components") or []):
                t.fail(f"{rel} components lack {c}")
    env = dict(os.environ)
    env["RUSTUP_AUTO_INSTALL"] = "0"
    for k in UNIT_KEYS:
        d = os.path.join(REPO, UNITS[k])
        rc, so, se = run(["rustup", "show", "active-toolchain"], cwd=d, env=env, timeout=60)
        if not so.startswith("1.99.0"):
            t.fail(f"{UNITS[k]} resolves toolchain {so.strip()!r}, expected 1.99.0")
        for tool in ("rustfmt", "clippy-driver"):
            rc, so2, se2 = run(["rustup", "which", "--toolchain", "1.99.0", tool], cwd=d, env=env, timeout=60)
            if rc != 0:
                t.fail(f"{UNITS[k]}: {tool} not installed for 1.99.0")
    doc = ci_doc()
    job = (doc.get("jobs") or {}).get("rust-lint")
    if job is None:
        t.fail("ci.yml has no rust-lint job (cannot check for a toolchain installation step)")
    else:
        text = job_steps_text(job) + " ".join(str(s.get("uses", "")) for s in steps_of(job))
        if re.search(r"rustup\s+(toolchain\s+install|component\s+add|install)|rust-toolchain@|setup-rust", text):
            t.fail("rust-lint job has a toolchain installation step (the recommended setup has none)")


def missing_component_path(which):
    d = tmpdir("path.")
    real_cargo = shutil.which("cargo")
    wrapper = """#!/usr/bin/env bash
# QA test PATH: the real cargo, except that cargo WHICH --version fails as for an uninstalled component.
sub=""
for a in "$@"; do
  case "$a" in +*) ;; *) sub="$a"; break ;; esac
done
if [ "$sub" = "WHICH" ]; then
  for a in "$@"; do
    if [ "$a" = "--version" ] || [ "$a" = "-V" ]; then
      echo "WHICH: 'WHICH' is not installed for the toolchain '1.99.0-x86_64-unknown-linux-gnu'" >&2
      exit 1
    fi
  done
fi
exec "REAL" "$@"
""".replace("WHICH", which).replace("REAL", real_cargo)
    with open(os.path.join(d, "cargo"), "w") as f:
        f.write(wrapper)
    os.chmod(os.path.join(d, "cargo"), 0o755)
    return d


def t_D4_T11(t):
    if not need_script(t):
        return
    for comp in ("fmt", "clippy"):
        pp = missing_component_path(comp)
        for mode in ("report", "enforce"):
            label = f"missing {comp}, {mode} mode"
            r = lint(t, fixture_args(mode, "f-clean"), path_prefix=pp)
            if r is None:
                continue
            expect_exit(t, r, 4, label)
            rep = need_report(t, r, label)
            if rep is None:
                continue
            expect_status(t, rep, "incomplete", label)
            one_unit(t, rep, label)
            for x in units_of(rep):
                if x.get("status") not in ("not run", "skipped", "error"):
                    t.fail(f"{label}: unit status is {x.get('status')!r}, expected a status for a unit that could not be checked")
                check_null_counts(t, x, label)
            check_summary(t, r, rep, label)


def t_D4_T12(t):
    if not need_script(t):
        return
    before = tree_snapshot(REPO)
    runs = []
    for mode in ("report", "enforce"):
        for fx in ("f-clean", "f-fmt"):
            runs.append((f"{mode} fixture {fx}", fixture_args(mode, fx), None))
        runs.append((f"{mode} --all", ["--mode", mode, "--all"], None))
    troot = tmpdir("target.")
    runs.append(("enforce --all with PCOC_TARGET_ROOT", ["--mode", "enforce", "--all"], {"PCOC_TARGET_ROOT": troot}))
    for label, args, envx in runs:
        r = lint(t, args, env_extra=envx)
        if r is None:
            return
        need_report(t, r, label)
        after = tree_snapshot(REPO)
        if after[0] != before[0]:
            t.fail(f"{label}: git status --porcelain changed: {after[0].strip()!r}")
        changed = sorted(k for k in set(before[1]) | set(after[1]) if before[1].get(k) != after[1].get(k))
        if changed:
            t.fail(f"{label}: files changed or added in the tree: {changed[:10]}")
        if "report.json" not in os.listdir(r.outdir):
            t.fail(f"{label}: report.json not in the --out directory")
    probe = os.path.join(REPO, "README.md")
    snap = tree_snapshot(REPO)
    orig = open(probe, "rb").read()
    try:
        with open(probe, "ab") as f:
            f.write(b"\n")
        s2 = tree_snapshot(REPO)
        detected = s2[0] != snap[0] or s2[1].get("README.md") != snap[1].get("README.md")
    finally:
        with open(probe, "wb") as f:
            f.write(orig)
    if not detected:
        t.fail("self-check: a changed tracked file was not detected by the comparison")
    if tree_snapshot(REPO)[1].get("README.md") != before[1].get("README.md"):
        t.cause_("fixture-error")
        t.fail("self-check: README.md not restored")


TESTS = [
    ("D4-G01", "guard", "AC5", t_D4_G01),
    ("D4-G02", "guard", "AC5", t_D4_G02),
    ("D4-G03", "guard", "AC5", t_D4_G03),
    ("D4-T01", "ff", "AC1", t_D4_T01),
    ("D4-T02", "ff", "AC1", t_D4_T02),
    ("D4-T03", "ff", "AC2", t_D4_T03),
    ("D4-T04", "ff", "AC2", t_D4_T04),
    ("D4-T05", "ff", "AC2,AC5", t_D4_T05),
    ("D4-T06", "ff", "AC3", t_D4_T06),
    ("D4-T07", "ff", "AC5", t_D4_T07),
    ("D4-T08", "ff", "AC5", t_D4_T08),
    ("D4-T09", "ff", "AC5", t_D4_T09),
    ("D4-T10", "ff", "AC6", t_D4_T10),
    ("D4-T11", "ff", "AC6", t_D4_T11),
    ("D4-T12", "ff", "AC7", t_D4_T12),
    ("D4-T14", "ff", "AC5", t_D4_T14),
]


def main():
    global WORK, REPO
    args = sys.argv[1:]
    base_mode = False
    only = None
    repo = None
    i = 0
    while i < len(args):
        if args[i] == "--base":
            base_mode = True
        elif args[i] == "--repo" and i + 1 < len(args):
            repo = args[i + 1]
            i += 1
        elif args[i] == "--only" and i + 1 < len(args):
            only = set(args[i + 1].split(","))
            i += 1
        else:
            print(__doc__)
            return 2
        i += 1
    if yaml is None:
        print("runner needs python3 with PyYAML", file=sys.stderr)
        return 2
    for tool in ("git", "bash", "cargo", "rustup", "python3"):
        if shutil.which(tool) is None:
            print(f"runner needs {tool}", file=sys.stderr)
            return 2
    REPO = os.path.abspath(repo) if repo else os.path.abspath(os.path.join(HERE, "..", "..", ".."))
    rc, top, _ = git(REPO, "rev-parse", "--show-toplevel")
    if rc != 0:
        print(f"not a git repository: {REPO}", file=sys.stderr)
        return 2
    REPO = top.strip()
    if sha256(os.path.join(FIX, "base", "ci.yml")) != BASE_CI_SHA or sha256(os.path.join(FIX, "base", "changes.sh")) != BASE_CHANGES_SHA:
        print("pinned base copies have changed", file=sys.stderr)
        return 2
    rc, so, se = run(["cargo", "+1.99.0", "clippy", "--version"], timeout=60)
    rc2, _, _ = run(["cargo", "+1.99.0", "fmt", "--version"], timeout=60)
    if rc != 0 or rc2 != 0:
        print("runner needs the pinned Rust 1.99.0 toolchain with clippy and rustfmt", file=sys.stderr)
        return 2
    WORK = tempfile.mkdtemp(prefix="d4-rust-lint-tests.")
    try:
        head = git(REPO, "rev-parse", "HEAD")[1].strip()
        branch = git(REPO, "branch", "--show-current")[1].strip()
        print(f"repository under test: {REPO}")
        print(f"HEAD {head} branch {branch or '(detached)'}")
        sp = script_path()
        print(f"script under test: {sp} " + ("sha256 " + sha256(sp) if os.path.isfile(sp) else "(absent)"))
        print(f"ci.yml sha256 {sha256(os.path.join(REPO, CI_REL))}")
        print("toolchain: " + run(["rustc", "+1.99.0", "--version"])[1].strip() + "; "
              + run(["cargo", "+1.99.0", "fmt", "--version"])[1].strip() + "; " + so.strip())
        print("mode: " + ("fail-first at base" if base_mode else "acceptance"))
        ff_ok = ff_total = guard_pass = guard_total = npass = nbad = 0
        for tid, kind, ac, fn in TESTS:
            if only and tid not in only:
                continue
            t = T()
            try:
                fn(t)
            except Exception as e:
                t.cause_("fixture-error")
                t.fails.append(f"runner exception: {type(e).__name__}: {e}")
            result = "PASS" if not t.fails and not t.cause else "FAIL"
            reason = ""
            if result == "FAIL":
                reason = "cause=" + (t.cause or "assertion")
                if t.fails:
                    reason += "; " + "; ".join(t.fails)
            if base_mode:
                if kind == "guard":
                    guard_total += 1
                    if result == "PASS":
                        guard_pass += 1
                        verdict = "GUARD-OK"
                    else:
                        verdict = "GUARD-BROKEN"
                        nbad += 1
                else:
                    ff_total += 1
                    if result == "FAIL" and not t.cause:
                        ff_ok += 1
                        verdict = "FAIL-FIRST-OK"
                    elif result == "FAIL":
                        verdict = "FAIL-FIRST-BAD-CAUSE"
                        nbad += 1
                    else:
                        verdict = "UNEXPECTED-PASS-AT-BASE"
                        nbad += 1
            else:
                if result == "PASS":
                    npass += 1
                    verdict = "OK"
                else:
                    verdict = "NOT-OK"
                    nbad += 1
            print(f"{result:<4} {tid:<7} {kind:<5} {ac:<7} {verdict:<24} {reason}")
        if base_mode:
            print(f"SUMMARY fail-first: {ff_ok}/{ff_total} new tests failed on an assertion; guards passed {guard_pass}/{guard_total}; problems {nbad}")
        else:
            print(f"SUMMARY acceptance: {npass} passed; problems {nbad}")
        return 0 if nbad == 0 else 1
    finally:
        shutil.rmtree(WORK, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
