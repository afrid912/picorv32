#!/usr/bin/env python3
"""Generic hardware CI checks: filelist, lint, synth, sdc-syntax, sdc-rules, sdc-ports.

Run through ci/run_check.sh, which exports the settings from ci/ci_control.cfg.
Each check writes $CI_OUT/<check>.json, appends a table to $CI_OUT/summary.md
and exits 1 when any item FAILs (WARN and INFO do not fail).
"""
import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

ENV = os.environ
OUT = ENV.get("CI_OUT", "ci_out")
ICON = {"PASS": "✅", "FAIL": "❌", "WARN": "⚠️", "INFO": "ℹ️"}


def setting(name, default=""):
    return ENV.get(name, default).strip()


def flag(name, default="0"):
    return setting(name, default) == "1"


class Report:
    """Collects PASS/FAIL/WARN/INFO items for one check and writes JSON + markdown."""

    def __init__(self, check):
        self.check = check
        self.items = []
        self.data = {}

    def add(self, name, status, detail=""):
        self.items.append({"name": name, "status": status, "detail": str(detail)})

    def gate(self, name, ok, detail="", fail_status="FAIL", ok_detail=None):
        """PASS if ok, else fail_status. detail is shown on failure; ok_detail (if given) on pass."""
        if ok:
            self.add(name, "PASS", detail if ok_detail is None else ok_detail)
        else:
            self.add(name, fail_status, detail)
        return ok

    def finish(self):
        states = [i["status"] for i in self.items]
        status = "FAIL" if "FAIL" in states else ("WARN" if "WARN" in states else "PASS")
        os.makedirs(OUT, exist_ok=True)
        with open(os.path.join(OUT, self.check + ".json"), "w") as f:
            json.dump({"check": self.check, "status": status, "items": self.items,
                       "data": self.data}, f, indent=1)
        lines = ["", "### %s: %s %s" % (self.check, ICON[status], status), "",
                 "| Check | Result | Detail |", "|---|---|---|"]
        for i in self.items:
            detail = i["detail"].replace("|", "\\|").replace("\n", " ")
            lines.append("| %s | %s %s | %s |" % (i["name"], ICON[i["status"]], i["status"], detail))
        text = "\n".join(lines) + "\n"
        with open(os.path.join(OUT, "summary.md"), "a") as f:
            f.write(text)
        print(text)
        return 1 if status == "FAIL" else 0


def short(items, n=5):
    items = list(items)
    return ", ".join(items[:n]) + (" ... (+%d more)" % (len(items) - n) if len(items) > n else "")


# ---------------------------------------------------------------- filelist
def parse_filelist(path, res, root_rel=True, depth=0):
    """Resolve a filelist into res = {files, incdirs, defines, errors, warnings}."""
    if depth > 10:
        res["errors"].append("filelist nesting deeper than 10 at %s" % path)
        return
    if not os.path.isfile(path):
        res["errors"].append("filelist not found: %s" % path)
        return
    here = os.path.dirname(path)

    def where(p):
        p = os.path.expandvars(p)
        return os.path.normpath(p if os.path.isabs(p) or root_rel else os.path.join(here, p))

    tokens = []
    with open(path) as f:
        for line in f:
            line = re.sub(r"(//|#).*", "", line)
            tokens += line.split()
    it = iter(tokens)
    for t in it:
        if t.startswith("+incdir+"):
            res["incdirs"] += [where(d) for d in t[len("+incdir+"):].split("+") if d]
        elif t.startswith("+define+"):
            res["defines"] += [d for d in t[len("+define+"):].split("+") if d]
        elif t in ("-f", "-F"):
            sub = next(it, "")
            # -f: paths inside are root-relative; -F: relative to that filelist
            parse_filelist(where(sub), res, root_rel=(t == "-f"), depth=depth + 1)
        elif t == "-v":
            res["files"].append(where(next(it, "")))
        elif t.startswith("-I"):
            res["incdirs"].append(where(t[2:] or next(it, "")))
        elif t.startswith("-D"):
            res["defines"].append(t[2:] or next(it, ""))
        elif t.startswith("-") or t.startswith("+"):
            res["warnings"].append("unsupported filelist option %s in %s" % (t, path))
        else:
            res["files"].append(where(t))


def resolve_filelist():
    res = {"files": [], "incdirs": [], "defines": [], "errors": [], "warnings": []}
    parse_filelist(setting("FILELIST"), res)
    res["missing"] = [f for f in res["files"] if not os.path.isfile(f)]
    res["missing_incdirs"] = [d for d in res["incdirs"] if not os.path.isdir(d)]
    return res


def check_filelist():
    r = Report("filelist")
    top = setting("DESIGN_TOP")
    fl = resolve_filelist()
    r.data = {k: fl[k] for k in ("files", "incdirs", "defines")}
    if not r.gate("Filelist readable", not fl["errors"], short(fl["errors"]) or setting("FILELIST")):
        return r.finish()
    r.gate("RTL files exist", fl["files"] and not fl["missing"],
           ("missing: " + short(fl["missing"])) if fl["missing"] else "%d files" % len(fl["files"]))
    r.gate("Include dirs exist", not fl["missing_incdirs"],
           short(fl["missing_incdirs"]) or "%d dirs" % len(fl["incdirs"]))
    for w in fl["warnings"]:
        r.add("Filelist option", "WARN", w)

    names = {}
    for f in fl["files"]:
        names.setdefault(os.path.basename(f), []).append(f)
    dups = [n for n, v in names.items() if len(v) > 1]
    r.gate("No duplicate file names", not dups,
           "same name in different dirs (flattening would overwrite): " + short(dups) if dups else "",
           fail_status="WARN")

    missing_inc, top_found = [], False
    for f in fl["files"]:
        if not os.path.isfile(f):
            continue
        text = open(f, errors="replace").read()
        if re.search(r"^\s*module\s+%s\b" % re.escape(top), text, re.M):
            top_found = True
        for inc in re.findall(r'^\s*`include\s+"([^"]+)"', text, re.M):
            cands = [os.path.join(os.path.dirname(f), inc)] + [os.path.join(d, inc) for d in fl["incdirs"]]
            if not any(os.path.isfile(c) for c in cands):
                missing_inc.append("%s (from %s)" % (inc, f))
    r.gate("`include files found", not missing_inc, short(missing_inc) or "all resolved")
    r.gate("Top module '%s' defined" % top, top_found, "" if top_found else "no 'module %s' in the filelist" % top)
    with open(os.path.join(OUT, "filelist.resolved.json"), "w") as f:
        json.dump(r.data, f, indent=1)
    return r.finish()


# ---------------------------------------------------------------- tools
def run_tool(cmd, log):
    with open(log, "w") as f:
        f.write("$ " + " ".join(shlex.quote(c) for c in cmd) + "\n")
        f.flush()
        p = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)
    return p.returncode, open(log, errors="replace").read()


def need_tool(r, exe):
    ok = shutil.which(exe) is not None
    r.gate("%s available" % exe, ok, shutil.which(exe) or "not on PATH (install it or load its module)")
    return ok


def yosys_read_cmds(fl):
    args = ["-D" + d for d in fl["defines"]] + ["-I" + d for d in fl["incdirs"]]
    return "read_verilog -sv %s %s" % (" ".join(args), " ".join(fl["files"]))


def check_lint():
    r = Report("lint")
    fl = resolve_filelist()
    if not r.gate("Filelist resolves", not fl["errors"] and not fl["missing"], "run the filelist check", ok_detail=""):
        return r.finish()
    if not need_tool(r, "verilator"):
        return r.finish()
    cmd = (["verilator", "--lint-only", "--top-module", setting("DESIGN_TOP")]
           + shlex.split(setting("VERILATOR_ARGS")) + ["-D" + d for d in fl["defines"]]
           + ["-I" + d for d in fl["incdirs"]] + fl["files"])
    log = os.path.join(OUT, "lint.log")
    rc, text = run_tool(cmd, log)
    errors = re.findall(r"^%Error(?:-(\w+))?:.*$", text, re.M)
    warns = re.findall(r"^%Warning-(\w+):", text, re.M)
    by_id = {}
    for w in warns:
        by_id[w] = by_id.get(w, 0) + 1
    r.data = {"returncode": rc, "errors": len(errors), "warnings_by_id": by_id}
    r.gate("Verilator lint: no errors", rc == 0 and not errors,
           "%d errors, exit %d, see %s" % (len(errors), rc, log) if (rc or errors) else "")
    if by_id:
        r.add("Lint warnings (one line per ID)", "WARN",
              ", ".join("%s x%d" % kv for kv in sorted(by_id.items(), key=lambda kv: -kv[1])))
    else:
        r.add("Lint warnings", "PASS", "none")
    return r.finish()


def check_synth():
    r = Report("synth")
    top = setting("DESIGN_TOP")
    fl = resolve_filelist()
    if not r.gate("Filelist resolves", not fl["errors"] and not fl["missing"], "run the filelist check", ok_detail=""):
        return r.finish()
    if not need_tool(r, "yosys"):
        return r.finish()
    stat_file = os.path.join(OUT, "synth_stat.json")
    ys = "\n".join([
        yosys_read_cmds(fl),
        "hierarchy -check -top %s" % top,
        "synth -top %s -flatten" % top,
        "check%s" % (" -assert" if flag("YOSYS_CHECK_ASSERT") else ""),
        "tee -q -o %s stat -json" % stat_file,
    ]) + "\n"
    script = os.path.join(OUT, "synth.ys")
    open(script, "w").write(ys)
    log = os.path.join(OUT, "synth.log")
    rc, text = run_tool(["yosys", "-q", "-l", log + ".full", "-s", script], log)
    if not r.gate("Yosys generic synthesis completes", rc == 0,
                  "exit %d, see %s.full" % (rc, log) if rc else "top=%s" % top):
        return r.finish()

    raw = open(stat_file).read()
    stat = json.loads(raw[raw.index("{"):raw.rindex("}") + 1])
    d = stat.get("design") or next(iter(stat.get("modules", {}).values()), {})
    by_type = d.get("num_cells_by_type", {})
    cells = int(d.get("num_cells", 0))
    flops = sum(n for t, n in by_type.items() if "DFF" in t.upper())
    latches = sum(n for t, n in by_type.items() if "DLATCH" in t.upper() or t.startswith("$_SR_"))
    qor = {"top": top, "cells": cells, "flops": flops, "latches": latches}
    r.data = qor
    with open(os.path.join(OUT, "synth_qor.json"), "w") as f:
        json.dump(qor, f, indent=1)
    r.add("Generic cells / flops", "INFO", "%d cells, %d flops" % (cells, flops))
    r.gate("No latches inferred", latches == 0, "%d latches" % latches if latches else "",
           fail_status="FAIL" if flag("FAIL_ON_LATCHES", "1") else "WARN")
    ywarn = sorted(set(re.findall(r"^Warning: (.{0,80})", open(log + ".full", errors="replace").read(), re.M)))
    r.gate("Yosys warnings", not ywarn, "%d unique: %s" % (len(ywarn), short(ywarn, 3)) if ywarn else "none",
           fail_status="WARN")

    base_file = setting("QOR_BASELINE")
    if not os.path.isfile(base_file):
        r.add("QoR vs baseline", "WARN",
              "no baseline at %s; to accept these numbers, add %s/synth_qor.json there by PR" % (base_file, OUT))
        return r.finish()
    base = json.load(open(base_file))
    limit = float(setting("QOR_MAX_CELL_GROWTH_PCT", "5"))
    growth = 100.0 * (cells - base["cells"]) / max(base["cells"], 1)
    r.gate("Cell count vs baseline", growth <= limit,
           "%d -> %d (%+.1f%%, limit +%g%%)" % (base["cells"], cells, growth, limit))
    if flops < base.get("flops", flops):
        r.add("Flop count vs baseline", "WARN",
              "%d -> %d: flops removed (intended, or deleted by optimization?)" % (base["flops"], flops))
    else:
        r.add("Flop count vs baseline", "PASS", "%d -> %d" % (base.get("flops", flops), flops))
    return r.finish()


# ---------------------------------------------------------------- SDC
def sdc_files():
    return setting("SDC_FILES").split()


def sdc_facts():
    """Run the Tcl stub and parse its facts."""
    stub = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sdc_stub.tcl")
    p = subprocess.run(["tclsh", stub] + sdc_files(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       universal_newlines=True)
    f = {"ok": [], "errors": [], "units": {}, "clocks": [], "gclocks": [], "delays": [], "refs": [],
         "cmds": [], "badopts": [], "unknown": [], "stub_rc": p.returncode, "stub_out": p.stdout}
    for line in p.stdout.splitlines():
        k, *a = line.split("\t")
        if k == "OK":
            f["ok"].append(a[0])
        elif k == "ERROR":
            f["errors"].append("%s:%s: %s" % (a[0], a[1], a[2] if len(a) > 2 else ""))
        elif k == "UNITS":
            f["units"][a[0]] = a[1]
        elif k == "CLOCK":
            f["clocks"].append({"name": a[0], "period": float(a[1]), "sources": a[2].split() if len(a) > 2 else []})
        elif k == "GCLOCK":
            f["gclocks"].append(a[0])
        elif k == "DELAY":
            f["delays"].append({"dir": a[0], "clock": a[1], "value": float(a[2]),
                                "targets": a[3].split() if len(a) > 3 else []})
        elif k == "REF":
            f["refs"].append((a[0], a[1]))
        elif k == "CMD":
            f["cmds"].append(a[0])
        elif k == "BADOPT":
            f["badopts"].append("%s %s" % (a[0], a[1]))
        elif k == "UNKNOWN":
            f["unknown"].append(a[0])
    return f


def check_sdc_syntax():
    r = Report("sdc-syntax")
    files = sdc_files()
    if not r.gate("SDC files listed", bool(files), "SDC_FILES is empty in the control file", ok_detail=""):
        return r.finish()
    missing = [s for s in files if not os.path.isfile(s)]
    if not r.gate("SDC files exist", not missing, short(missing) or short(files)):
        return r.finish()
    if not need_tool(r, "tclsh"):
        return r.finish()
    f = sdc_facts()
    r.gate("Valid Tcl, no command errors", not f["errors"] and f["stub_rc"] == 0,
           short(f["errors"], 3) or "%d file(s) read" % len(f["ok"]))
    r.gate("Only known SDC commands", not f["unknown"], "unknown: " + short(sorted(set(f["unknown"]))), ok_detail="")
    bad_status = "WARN" if setting("SDC_UNKNOWN_OPTION", "fail") == "warn" else "FAIL"
    r.gate("Only standard SDC options", not f["badopts"],
           "not in SDC standard (tools may reject): " + short(sorted(set(f["badopts"]))), fail_status=bad_status,
           ok_detail="")
    r.data = {k: f[k] for k in ("units", "clocks", "delays", "cmds")}
    return r.finish()


def check_sdc_rules():
    r = Report("sdc-rules")
    f = sdc_facts()
    if f["errors"]:
        r.add("SDC readable", "FAIL", "fix sdc-syntax first: " + short(f["errors"], 2))
        return r.finish()
    must = lambda name: "FAIL" if flag(name) else "WARN"

    unit = f["units"].get("time")
    want = setting("SDC_TIME_UNIT", "ns")
    if unit is None:
        r.add("set_units -time declared", must("REQUIRE_SET_UNITS"), "missing; tool default units will be used")
    else:
        r.gate("set_units -time %s" % want, unit == want, "found %s" % unit)

    clocks = f["clocks"]
    names = [c["name"] for c in clocks] + f["gclocks"]
    if not r.gate("At least one create_clock", bool(clocks), "no clock: every path would be unconstrained",
               ok_detail=", ".join(names)):
        return r.finish()
    dup = sorted({n for n in names if names.count(n) > 1})
    r.gate("Clock names unique", not dup, short(dup))
    lo, hi = float(setting("CLOCK_PERIOD_MIN", "0")), float(setting("CLOCK_PERIOD_MAX", "1e9"))
    for c in clocks:
        r.gate("Clock '%s' period in [%g, %g] %s" % (c["name"], lo, hi, want), lo <= c["period"] <= hi,
               "%g %s" % (c["period"], unit or "?"))
        if not c["sources"]:
            r.add("Clock '%s' source" % c["name"], "INFO", "virtual clock (no source object)")

    for d, req in (("in", "REQUIRE_INPUT_DELAY"), ("out", "REQUIRE_OUTPUT_DELAY")):
        cmd = "set_%sput_delay" % d
        have = [x for x in f["delays"] if x["dir"] == d]
        r.gate("%s present" % cmd, bool(have), "missing: %sputs are unconstrained" % d, fail_status=must(req),
               ok_detail="%d command(s)" % len(have))
        for x in have:
            period = next((c["period"] for c in clocks if c["name"] == x["clock"]), None)
            if not x["clock"]:
                r.add("%s %g clock" % (cmd, x["value"]), "FAIL", "no -clock given")
            elif x["clock"] not in names:
                r.add("%s %g clock" % (cmd, x["value"]), "FAIL", "clock '%s' is not defined" % x["clock"])
            elif period is not None and x["value"] >= period:
                r.add("%s %g vs period" % (cmd, x["value"]), "WARN",
                      "delay >= clock period %g: nothing left for logic" % period)

    clock_ports = {s for c in clocks for s in c["sources"] if s.startswith("port:")}
    for x in f["delays"]:
        if x["dir"] == "in" and "@all_inputs" in x["targets"]:
            excluded = {t[1:] for t in x["targets"] if t.startswith("!")}
            left = clock_ports - excluded
            if left:
                r.add("Input delay on clock port", "WARN",
                      "[all_inputs] includes %s; tools ignore it (Genus SDC-201), better: "
                      "remove_from_collection [all_inputs] [get_ports <clk>]" % short(p[5:] for p in left))

    for kind, pat in f["refs"]:
        if kind == "clock" and not any(fnmatch.fnmatchcase(n, pat) for n in names):
            r.add("get_clocks %s" % pat, "FAIL", "matches no defined clock")

    has_unc = "set_clock_uncertainty" in f["cmds"]
    r.gate("set_clock_uncertainty present", has_unc, "none (fine for flow tests, needed before sign-off)",
           fail_status=must("REQUIRE_CLOCK_UNCERTAINTY"), ok_detail="")
    return r.finish()


def design_ports(r):
    """Elaborate the top with Yosys (no synthesis) and return {port: direction}."""
    fl = resolve_filelist()
    if not r.gate("Filelist resolves", not fl["errors"] and not fl["missing"], "run the filelist check", ok_detail=""):
        return None
    if not need_tool(r, "yosys"):
        return None
    top = setting("DESIGN_TOP")
    jfile = os.path.join(OUT, "ports.json")
    ys = "%s\nhierarchy -check -top %s\nproc\nwrite_json %s\n" % (yosys_read_cmds(fl), top, jfile)
    script = os.path.join(OUT, "ports.ys")
    open(script, "w").write(ys)
    log = os.path.join(OUT, "ports.log")
    rc, _ = run_tool(["yosys", "-q", "-l", log + ".full", "-s", script], log)
    if not r.gate("Design elaborates (Yosys)", rc == 0, "exit %d, see %s.full" % (rc, log) if rc else "top=" + top):
        return None
    mods = json.load(open(jfile))["modules"]
    mod = mods.get(top) or next((m for n, m in mods.items() if m.get("attributes", {}).get("top")), None)
    if mod is None:
        r.add("Top module in netlist", "FAIL", top)
        return None
    return {n: p["direction"] for n, p in mod["ports"].items()}


def port_matches(pat, ports):
    base = re.sub(r"\[[^\]]*\]$", "", pat)
    return [p for p in ports if fnmatch.fnmatchcase(p, base) or fnmatch.fnmatchcase(p, pat)]


def check_sdc_ports():
    r = Report("sdc-ports")
    f = sdc_facts()
    if f["errors"]:
        r.add("SDC readable", "FAIL", "fix sdc-syntax first: " + short(f["errors"], 2))
        return r.finish()
    ports = design_ports(r)
    if ports is None:
        return r.finish()
    r.add("Top ports", "INFO", "%d inputs, %d outputs" % (
        sum(d == "input" for d in ports.values()), sum(d == "output" for d in ports.values())))

    bad = sorted({p for k, p in f["refs"] if k == "port" and not port_matches(p, ports)})
    r.gate("get_ports objects exist in RTL", not bad, "not found: " + short(bad), ok_detail="")
    for c in f["clocks"]:
        for s in c["sources"]:
            if s.startswith("port:"):
                hit = port_matches(s[5:], ports)
                r.gate("Clock '%s' on an input port" % c["name"],
                       bool(hit) and all(ports[h] == "input" for h in hit), s[5:])

    clock_ports = {h for c in f["clocks"] for s in c["sources"] if s.startswith("port:")
                   for h in port_matches(s[5:], ports)}
    for d, dirname in (("in", "input"), ("out", "output")):
        covered = set()
        for x in f["delays"]:
            if x["dir"] != d:
                continue
            excl = {h for t in x["targets"] if t.startswith("!port:") for h in port_matches(t[6:], ports)}
            for t in x["targets"]:
                if t == "@all_%sputs" % d:
                    covered |= {p for p, pd in ports.items() if pd == dirname} - excl
                elif t.startswith("port:"):
                    covered |= set(port_matches(t[5:], ports))
        todo = sorted(p for p, pd in ports.items() if pd == dirname and p not in covered and p not in clock_ports)
        r.gate("All %ss have set_%sput_delay" % (dirname, d), not todo,
               "unconstrained: " + short(todo), fail_status="WARN",
               ok_detail="")
    return r.finish()


CHECKS = {"filelist": check_filelist, "lint": check_lint, "synth": check_synth,
          "sdc-syntax": check_sdc_syntax, "sdc-rules": check_sdc_rules, "sdc-ports": check_sdc_ports}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in CHECKS:
        sys.exit("usage: checks.py {%s}" % "|".join(CHECKS))
    os.makedirs(OUT, exist_ok=True)
    sys.exit(CHECKS[sys.argv[1]]())
