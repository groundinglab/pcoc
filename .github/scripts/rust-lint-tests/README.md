# D4 tests-first set: Rust lint in pcoc CI

Drafted by QA bot before Lauren's Ticket stamp, from ticket draft D4 r1 (TC-04 to TC-10) and the Chief of Staff clarifications of 31 Dec 2026.
Base: groundinglab/pcoc 5ae2ef2c4309d4eb8bb34c4a83b87c7cffbe32a4.
Location: .github/scripts/rust-lint-tests/, the directory named in TC-05 and TC-09 Setup.

Run from the repository root:

- Acceptance: python3 .github/scripts/rust-lint-tests/run.py (exit 0 only if every test passes)
- Fail-first at base: python3 .github/scripts/rust-lint-tests/run.py --base (exit 0 only if every new test fails on an assertion and every guard passes)
- Another tree: --repo DIR; subset: --only D4-T03,D4-T09

Needs python3 with PyYAML and tomllib (3.11+), git, bash, and the pinned Rust 1.99.0 toolchain with rustfmt and clippy.
Each result line ends with the failure cause: cause=assertion, or cause=crash|timeout|command-not-executable|fixture-error.
A missing .github/scripts/rust-lint.sh or rust-lint job is reported as an assertion, never as command-not-found.

Held-out must-reject cases are not in this directory.

Script tests call both modes explicitly, so they apply to phase 1 and phase 3. Workflow tests (D4-T05, D4-T07, D4-T08) check the final phase 3 tree, where rust-lint runs --mode enforce.

## AC-to-test map

| Test | AC | Kind | At base |
|---|---|---|---|
| D4-G01 | AC5 | guard: .github/scripts/changes.sh sha256 equals the pin; path mapping for claims, sdk/rust, bari, .github, sdk/csharp, root README | PASS (guard) |
| D4-G02 | AC5 | guard: triggers, permissions, concurrency, env and every existing job unchanged from the pin, except rust-lint added to ci-ok.needs; every job on [self-hosted, linux, pcoc-heavy]; no unexpected new job | PASS (guard) |
| D4-G03 | AC5 | guard: ci-ok guard and aggregate scripts unchanged; all success passes; services failure, sdk cancelled, gitleaks skipped, changes skipped fail; desktop and retired-term failure and docs skipped pass; docs missing from needs fails the guard | PASS (guard) |
| D4-T01 | AC1 | must-pass: report mode on F-fmt, F-clippy, F-clean exits 0; counts as AC1 oracle; status complete; lint_counts clippy::needless_return 1 for F-clippy; report fields, totals, commit, JSON and summary agree; summary columns unit, path, status, fmt_files, clippy_warnings, compiler_warnings, errors agree with JSON; status and counts follow clarification 6; fixture unit equals the fixture directory name and fixture path equals the --fixture argument verbatim in JSON and both summaries | fail on assertion |
| D4-T02 | AC1 | must-reject: report mode on F-error exits 1, status incomplete, errors >= 1, unit status error; summary columns unit, path, status, fmt_files, clippy_warnings, compiler_warnings, errors agree with JSON; status and counts follow clarification 6; fixture unit equals the fixture directory name and fixture path equals the --fixture argument verbatim in JSON and both summaries | fail on assertion |
| D4-T03 | AC2 | must-reject: enforce mode on F-fmt exits 1, fmt_files 1, clippy_warnings 0; summary columns unit, path, status, fmt_files, clippy_warnings, compiler_warnings, errors agree with JSON; status and counts follow clarification 6; fixture unit equals the fixture directory name and fixture path equals the --fixture argument verbatim in JSON and both summaries | fail on assertion |
| D4-T04 | AC2 | must-reject: enforce mode on F-clippy exits 1, clippy_warnings 1, fmt_files 0; summary columns unit, path, status, fmt_files, clippy_warnings, compiler_warnings, errors agree with JSON; status and counts follow clarification 6; fixture unit equals the fixture directory name and fixture path equals the --fixture argument verbatim in JSON and both summaries | fail on assertion |
| D4-T05 | AC2, AC5 | must-pass: enforce F-clean exits 0 with zero counts; rust-lint job calls the script with --mode enforce; needs changes; timeout 25; fork refusal; skip on push; runs if any of rust, gate, claims, bari, index is true; pinned checkout with persist-credentials false; no sparse checkout; no continue-on-error; RUSTUP_AUTO_INSTALL 0; runner labels; in ci-ok.needs; summary columns unit, path, status, fmt_files, clippy_warnings, compiler_warnings, errors agree with JSON; status and counts follow clarification 6; fixture unit equals the fixture directory name and fixture path equals the --fixture argument verbatim in JSON and both summaries | fail on assertion |
| D4-T06 | AC3 | must-pass: enforce --all exits 0; five units clean with zero counts; rustc 1.99.0; each unit is exactly its changes.sh key and each path is exactly its repo path; summary columns agree with JSON; status and counts follow clarification 6 | fail on assertion |
| D4-T07 | AC5 | must-pass: --changes selects claims; rust and gate; bari and index; all five; and the job passes the five outputs and calls --changes. csharp-only and README-only select none (checked through changes.sh); each unit is exactly its changes.sh key and each path is exactly its repo path; summary columns agree with JSON; skipped or not-run units have null counts; status and counts follow clarification 6 | fail on assertion |
| D4-T08 | AC5 | must-reject: rust-lint absent from ci-ok.needs fails the missing-job guard; rust-lint failure fails the aggregate; rust-lint skipped passes | fail on assertion |
| D4-T09 | AC5 | must-reject: unknown mode exits 2; no unit selector exits 2 | fail on assertion |
| D4-T10 | AC6 | must-pass: root rust-toolchain.toml 1.99.0 minimal with rustfmt and clippy; four existing files keep channel, profile and targets and list both components; each in-scope unit resolves 1.99.0 with both components; no toolchain install step in rust-lint | fail on assertion |
| D4-T11 | AC6 | must-reject: PATH where cargo fmt --version, or separately cargo clippy --version, fails; both modes exit 4, status incomplete, unit status not run, skipped or error; all four counts null in JSON and in the summary; status and counts follow clarification 6; fixture unit equals the fixture directory name and fixture path equals the --fixture argument verbatim in JSON and both summaries | fail on assertion |
| D4-T12 | AC7 | must-reject: both modes on fixtures and --all, with and without PCOC_TARGET_ROOT, leave git status and file hashes unchanged; report in --out; self-check that a changed tracked file is detected; status and counts follow clarification 6; fixture unit equals the fixture directory name and fixture path equals the --fixture argument verbatim in JSON and both summaries | fail on assertion |
| D4-T13 | AC4 | manual review (White Hat, final diff): formatting commit separate; suppressions narrow, one lint, non-empty reason; lockfiles unchanged. Not automated: TC-08 says do not add a standing CI checker for suppression reasons. The phase 2 record lists every existing crate-wide allow, including sdk/rust/pcoc-gossip/src/lib.rs, with keep or remove and a reason | manual |
| D4-T14 | AC5 | must-pass: csharp-only and README-only changes, both modes, --changes exits 0 with overall status skipped; report and summary list all five units as skipped, with exact unit and path and null counts; status and counts follow clarification 6 | fail on assertion |

## Report checks shared by tests

- For --all and --changes, unit must equal the changes.sh key (rust, gate, claims, bari, index) and path must equal that unit's repo path.
- For --fixture DIR, unit must equal the fixture directory name and path must equal the --fixture argument exactly as passed, in report.json, the printed summary and GITHUB_STEP_SUMMARY (clarification 6a).
- The summary has one row per unit with columns unit, path, status, fmt_files, clippy_warnings, compiler_warnings, errors.
- Unit status is exactly clean, findings, error, "not run" or skipped (corrected clarification 6). clean and findings units carry integer counts, including zero. "not run" and skipped units carry null in all four counts. An error unit has errors of 1 or more; each other count is null or an integer. A step with a null exit code must report null counts.

## Fixtures

- fixtures/crates/f-clean, f-fmt, f-clippy, f-error: the TC-09 fixture templates, standalone crates, edition 2021, empty [workspace], generated Cargo.lock. Copied to a temporary directory before each run.
- fixtures/base/: ci.yml, changes.sh and the four existing rust-toolchain.toml files at the pin, the AC5 and AC6 oracles.

F-clippy confirmed with the pinned Clippy 0.1.99: clippy::needless_return, "unneeded return statement", raised for both the lib and lib test targets and so deduplicated to 1.
