# Hardware CI checks

Automatic checks that GitHub runs when RTL or SDC files change. The same checks run by hand:

```bash
ci/run_check.sh all          # or: rtl | sdc | filelist lint synth sdc-syntax sdc-rules sdc-ports
```

Results: `ci_out/summary.md` (table), `ci_out/<check>.json` (for scripts), tool logs in `ci_out/`.
Exit code 0 = pass (warnings allowed), 1 = a check failed.

## Files

| File | Role |
|---|---|
| `ci/ci_control.cfg` | **The only file to edit** for a design: top, filelist, SDC files, rule limits |
| `ci/files.f` | RTL filelist |
| `ci/run_check.sh` | Entry point: reads the control file, runs the checks |
| `ci/lib/checks.py` | The checks (Python 3, no extra packages) |
| `ci/lib/sdc_stub.tcl` | Reads SDC in plain `tclsh` with stub SDC commands (no license) |
| `ci/baseline/<top>_synth.json` | Known-good QoR numbers; change only by PR |
| `.github/workflows/rtl-check.yml` | WHEN: RTL/filelist changed → filelist, lint, synth |
| `.github/workflows/sdc-check.yml` | WHEN: SDC changed → sdc-syntax, sdc-rules, sdc-ports |
| `.github/workflows/nightly.yml` | WHEN: every night → both of the above |

## What each check proves

| Check | Tool | Fails on |
|---|---|---|
| filelist | none | filelist/RTL/incdir missing, `` `include `` not found, top module not defined |
| lint | Verilator | lint errors (warnings listed once per ID) |
| synth | Yosys | synthesis error, `check` problems, latches, cell count above baseline + limit |
| sdc-syntax | tclsh | Tcl errors, unknown commands, options not in the SDC standard |
| sdc-rules | tclsh | no `set_units`/clock, period out of range, duplicate clocks, missing IO delays, undefined clocks |
| sdc-ports | Yosys | `get_ports` names not in the RTL, clock not on an input port (unconstrained IO = warning) |

Not proven here: that Genus/Innovus accept the SDC with real libraries, and real timing.
That needs a licensed run on our own servers (self-hosted runner, private repo).

## Use for another design

1. Edit `ci/ci_control.cfg` (top, filelist, SDC files, limits) and `ci/files.f`.
2. Run `ci/run_check.sh all` locally.
3. After the first good `synth` run, copy `ci_out/synth_qor.json` to `ci/baseline/<top>_synth.json` in a PR.
