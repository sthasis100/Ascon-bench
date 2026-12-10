"""
===========================================================================
OUR OWN CODE - written by Team 4, University at Albany (INSuRE, Fall 2026)
for the project "Performance Benchmarking for Ascon Extensions (v1)".
This file is NOT part of the Ascon designers' repository (ascon-c).
---------------------------------------------------------------------------
run_all.py  -  the whole study, in the right order, with one command

WHAT IT DOES
  1. Records the machine in environment.json: the chip, its cores and
     caches, its rated speed, the power mode and power source, Windows,
     the compiler and the settings.
  2. Builds every benchmark program with exactly the same compiler flags.
  3. Checks that every program computes the right answer, and stops
     before timing anything if one does not.
  4. Measures code size ("execution size") at -O3 and -Os.
  5. Measures: every program, every size, 30 repetitions, in shuffled
     order, on core 2, while every other program on the computer is
     moved off core 2 and its twin (see machine.py). Every single
     repetition is saved; nothing is averaged here.
     Then every point with timing jitter of 5% or more is timed once
     more, straight away. The second timing is the one analyze.py uses;
     the first stays in raw_runs.csv (attempt 1), so nothing is thrown
     away.

WHY ONE SCRIPT
  Dozens of commands, always in the same order with the same flags.
  Typing them by hand every run is where mistakes creep in.

RUN (Command Prompt, in the project folder; best "as administrator", so
     that Windows' own programs can be moved off the measuring core too)
  python run_all.py            the real study       -> results
  python run_all.py --pilot    a quick trial run    -> results_pilot
                               (5 repetitions, 2 or 3 sizes per program;
                                it can never overwrite the real results)
===========================================================================
"""
import csv
import json
import os
import platform
import random
import shutil
import subprocess
import sys

from machine import KeepOtherProgramsOff, cpu_details, power_details

# ------------------------------------------------------------------ settings
PILOT = "--pilot" in sys.argv
if PILOT:
    RESULTS = "results_pilot"
    RUNS = 5                                  # timed repetitions per point
else:
    RESULTS = "results"
    RUNS = 30

BUILD = "build"
A = "ascon-c"                                 # the designers' code
CXOF = "variants/asconcxof128_opt64"          # made by make_variants.py (for AKDF)

# The SAME flags for every benchmark build. Never add -flto: it lets the
# compiler see inside the Ascon code and delete or move the work we time.
CFLAGS = ["-O3", "-march=native"]

# A point whose repetitions vary by this much or more (timing jitter: the
# standard deviation as a % of the mean) is timed once more. 5% is our own
# rule of thumb, not a published standard.
TIME_AGAIN_AT = 5.0

# Sizes in bytes. For AKDF: the length of the new key (the output).
if PILOT:
    LONG = [1, 16, 1536]
    SHORT = [1, 16]
    KDF = [16, 64]
else:
    LONG = [1, 8, 16, 32, 64, 128, 256, 512, 1024, 1536, 4096, 16384, 65536]
    SHORT = [1, 2, 4, 8, 16]                  # Ascon-PrfShort takes at most 16
    KDF = [16, 32, 64]

# Core 2 if the CPU has more than 2 logical processors: core 0 does most of
# Windows' work. During the timing, no other program may use core 2 or its
# twin (core 3 on our laptop): see machine.py.
CORE = 2
if os.cpu_count() is None or os.cpu_count() <= 2:
    CORE = 0

# The 4 benchmark programs: name, mode, Ascon folder, sizes.
TARGETS = [
    ("ascon_mac",      "AUTH", A + "/crypto_auth/asconmacv13/opt64",  LONG),
    ("ascon_prf",      "AUTH", A + "/crypto_auth/asconprfv13/opt64",  LONG),
    ("ascon_prfshort", "AUTH", A + "/crypto_auth/asconprfsv13/opt64", SHORT),
    ("akdf",           "AKDF", CXOF,                                  KDF),
]

# Official answer checks: name, Ascon folder, the designers' test program,
# the official answer file, extra compiler flags.
OFFICIAL = [
    ("Ascon-Mac", A + "/crypto_auth/asconmacv13/opt64", "genkat_auth.c",
     A + "/crypto_auth/asconmacv13/LWC_MAC_KAT_128_128.txt", []),
    ("Ascon-Prf", A + "/crypto_auth/asconprfv13/opt64", "genkat_auth.c",
     A + "/crypto_auth/asconprfv13/LWC_PRF_KAT_128_512.txt", []),
    # PrfShort refuses messages over 16 bytes, so its test program is told
    # to stop at 16 - exactly as the designers' own CMake build does.
    ("Ascon-PrfShort", A + "/crypto_auth/asconprfsv13/opt64", "genkat_auth.c",
     A + "/crypto_auth/asconprfsv13/LWC_PRFS_KAT_128_128.txt", ["-DMAX_MESSAGE_LENGTH=16"]),
    # Our fast CXOF128 (for AKDF) against CXOF128's official answers.
    ("Ascon-CXOF128 (opt64)", CXOF, "genkat_cxof.c",
     A + "/crypto_cxof/asconcxof128/LWC_CXOF_KAT_128_512.txt", []),
]

# AKDF is new, so NIST has no answer file for it yet. These are the answers
# our program must give, for each new key length. We confirmed every one
# independently, against a separate Python version built on the designers'
# own Python Ascon (pyascon).
OUR_ANSWERS = {
    "akdf": {16: "A6317D6160F7D50B83BCBDD2B3DCA01E",
             32: "D84C9BCE206AFB0A106B1DDC68A31FD46EA41731C9ABFA29BD3D887DE934762F",
             64: "14EDD318D0CF9F7D1B78F82CC72B476C045CC75E5516B2A427C28A3E4B2B69C2"
                 "D6735A467D558AAF8E54D18F0ED15AEE60933FDB26989172994364F7F7E3A211"},
}

# Code size is measured for each Ascon implementation we time
# (AKDF runs on our fast CXOF128).
SIZE_TARGETS = [
    ("Ascon-Mac", A + "/crypto_auth/asconmacv13/opt64"),
    ("Ascon-Prf", A + "/crypto_auth/asconprfv13/opt64"),
    ("Ascon-PrfShort", A + "/crypto_auth/asconprfsv13/opt64"),
    ("Ascon-CXOF128 (opt64)", CXOF),
]


# ------------------------------------------------------------------- helpers
def run(command, folder=None):
    """Run one command and return what it printed. If it fails, show its
    error message and stop the whole study."""
    result = subprocess.run(command, capture_output=True, text=True, cwd=folder)
    if result.returncode != 0:
        print("\nFAILED:", " ".join(command))
        print(result.stdout)
        print(result.stderr)
        sys.exit(1)
    return result.stdout


def c_files(folder):
    """The .c files of one Ascon folder."""
    files = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".c"):
            files.append(folder + "/" + name)
    return files


def empty_folder(path):
    """Make an empty folder for one job's files, and return its full path."""
    shutil.rmtree(path, ignore_errors=True)
    os.makedirs(path)
    return os.path.abspath(path)


def simple_name(text):
    """Turn a name like 'Ascon-CXOF128 (opt64)' into a folder name:
    every character that is not a letter or a digit becomes '_'."""
    name = ""
    for ch in text:
        if ch.isalnum():
            name = name + ch
        else:
            name = name + "_"
    return name


# ------------------------------------------------------ stage 1: the machine
def nominal_ghz(details):
    """The CPU's rated (nominal) speed in GHz, used ONLY to turn RDTSC ticks into
    nanoseconds and MB/s. The source that worked is recorded."""
    # 1. Windows records the rated speed in the registry (Intel and AMD).
    if details.get("rated_mhz"):
        return details["rated_mhz"] / 1000, "Windows registry"
    # 2. Intel CPU names end with it, for example "... CPU @ 1.90GHz".
    name = details.get("cpu", "")
    if "@" in name and name.endswith("GHz"):
        return float(name.split("@")[1].replace("GHz", "").strip()), "CPU name"
    return None, "unknown - results in RDTSC ticks only"


def machine():
    print("STAGE 1  the machine")
    os.makedirs(BUILD, exist_ok=True)
    os.makedirs(RESULTS, exist_ok=True)
    details = cpu_details(CORE)
    ghz, source = nominal_ghz(details)
    env = {
        "cpu": details.get("cpu", "unknown"),
        "cpu_vendor": details.get("cpu_vendor"),
        "cpu_identifier": details.get("cpu_identifier"),
        "chips": details.get("chips"),
        "physical_cores": details.get("physical_cores"),
        "logical_processors": details.get("logical_processors"),
        "logical_processors_per_core": details.get("logical_processors_per_core"),
        "caches": details.get("caches", details.get("cache_note")),
        "nominal_ghz": ghz,
        "nominal_ghz_source": source,
        "os": platform.system() + " " + platform.release() + " (" + platform.version() + ")",
        "compiler": run(["gcc", "--version"]).splitlines()[0],
        "cflags": " ".join(CFLAGS),
        "ascon_commit": run(["git", "-C", A, "rev-parse", "HEAD"]).strip(),
        "runs_per_point": RUNS,
        "pinned_core": CORE,
        "measuring_core_and_its_twin": details.get("measuring_core_and_its_twin", [CORE]),
        "power": power_details(),
        "time_again_at_jitter_pct": TIME_AGAIN_AT,
        "pilot": PILOT,
    }
    save_environment(env)
    for name in env:
        if name == "power" and isinstance(env[name], dict):
            print("   power")
            for key in env[name]:
                print("     ", key.ljust(16), env[name][key])
        elif name == "caches" and isinstance(env[name], dict):
            print("   caches")
            for cache in env[name]:
                c = env[name][cache]
                print("     ", cache.ljust(16), str(c["size_kb_each"]).rjust(6), "KB x",
                      str(c["how_many"]).rjust(2), " (each shared by",
                      c["shared_by_logical_processors"], "logical processors)")
        else:
            print("  ", name.ljust(28), env[name])
    return env


def save_environment(env):
    with open(RESULTS + "/environment.json", "w") as f:
        json.dump(env, f, indent=2)


# ------------------------------------------------- stage 2: build programs
def build_programs():
    print("\nSTAGE 2  building", len(TARGETS), "benchmark programs, all with", " ".join(CFLAGS))
    for name, mode, folder, sizes in TARGETS:
        exe = BUILD + "/bench_" + name + ".exe"
        run(["gcc"] + CFLAGS + ["-I" + folder] + c_files(folder)
            + ["-I" + A + "/tests", "-DMODE_" + mode, "src/bench.c", "-o", exe])
        print("   built", name.ljust(15), ("MODE_" + mode).ljust(10), "from", folder)


# ---------------------------------------------------- stage 3: correctness
def same_content(file1, file2):
    """True if two answer files hold the same text. Python reads both as
    text, so the line-ending style does not matter (Windows programs end
    lines with \\r\\n, the official files with \\n)."""
    with open(file1) as f:
        text1 = f.read()
    with open(file2) as f:
        text2 = f.read()
    return text1 == text2


def check_official(name, folder, generator, answers, extra):
    """Build the designers' test program with OUR flags against one Ascon
    folder, run it, and compare its answer file with the official one."""
    work = empty_folder(BUILD + "/kat_" + simple_name(name))
    exe = work + "/genkat.exe"
    run(["gcc"] + CFLAGS + ["-I" + folder] + c_files(folder) + ["-I" + A + "/tests"]
        + extra + [A + "/tests/" + generator, "-o", exe])
    run([exe], folder=work)
    file_name = os.path.basename(answers)
    if same_content(work + "/" + file_name, answers):
        return True, file_name + ": identical"
    return False, file_name + ": DIFFERENT"


def check_our_answers():
    """Run AKDF in verify mode (nothing is timed) and compare every result
    with OUR_ANSWERS above."""
    wrong = []
    count = 0
    for name in OUR_ANSWERS:
        expected = OUR_ANSWERS[name]
        size_list = []
        for size in expected:
            size_list.append(str(size))
        exe = os.path.abspath(BUILD + "/bench_" + name + ".exe")
        output = run([exe, name, "0", ",".join(size_list)])
        got = {}
        for line in output.splitlines()[1:]:           # skip the header line
            parts = line.split(",")
            got[int(parts[2])] = parts[3]
        for size in expected:
            count = count + 1
            if got.get(size) != expected[size]:
                wrong.append(name + " at " + str(size))
    if len(wrong) == 0:
        return True, "all " + str(count) + " answers match"
    return False, "DIFFERENT: " + ", ".join(wrong)


def correctness():
    print("\nSTAGE 3  correctness - nothing is timed unless every check passes")
    checks = []
    for name, folder, generator, answers, extra in OFFICIAL:
        ok, detail = check_official(name, folder, generator, answers, extra)
        checks.append((name, ok, detail))
    ok, detail = check_our_answers()
    checks.append(("AKDF", ok, detail))

    all_passed = True
    with open(RESULTS + "/kat_results.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["check", "result", "detail"])
        for name, ok, detail in checks:
            if ok:
                word = "PASS"
            else:
                word = "FAIL"
                all_passed = False
            print("  ", word, "", name.ljust(32), detail)
            writer.writerow([name, word, detail])
    if not all_passed:
        print("\nSTOP: a correctness check failed. Nothing has been timed.")
        sys.exit(1)


# ------------------------------------------------------ stage 4: code size
def code_size():
    """Bytes of machine code ("execution size") for each implementation,
    read with 'size', the way the designers' own benchmark script does.
    -O3 is the code we time; -Os is what a small device would use."""
    print("\nSTAGE 4  code size (bytes of machine code)")
    rows = []
    for name, folder in SIZE_TARGETS:
        sizes = []
        for option in ["-O3", "-Os"]:
            work = empty_folder(BUILD + "/size_" + simple_name(name) + option)
            objects = []
            for source in c_files(folder):
                obj = work + "/" + os.path.basename(source).replace(".c", ".o")
                run(["gcc", option, "-march=native", "-I" + folder, "-I" + A + "/tests",
                     "-c", source, "-o", obj])
                objects.append(obj)
            run(["ar", "rcs", work + "/lib.a"] + objects)
            output = run(["size", "-t", work + "/lib.a"])
            for line in output.splitlines():
                if "TOTALS" in line:
                    sizes.append(int(line.split()[0]))    # the "text" column
        rows.append([name, sizes[0], sizes[1]])
        print("  ", name.ljust(30), "-O3", str(sizes[0]).rjust(6), "bytes   -Os",
              str(sizes[1]).rjust(6), "bytes")
    with open(RESULTS + "/code_size.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["function", "text_bytes_O3", "text_bytes_Os"])
        writer.writerows(rows)


# -------------------------------------------------------- stage 5: measure
def measure(env):
    # Shuffled order: a laptop warms up and slows down during a run. In a
    # fixed order the last program would always get the slowest machine.
    # The seed (7) makes the shuffled order the same every time.
    jobs = list(TARGETS)
    random.seed(7)
    random.shuffle(jobs)
    print("\nSTAGE 5  measuring:", RUNS, "repetitions per point, pinned to core", CORE)
    # Every other program on the computer is moved off the measuring core
    # and its twin while we time, and gets its cores back afterwards.
    with KeepOtherProgramsOff(env["measuring_core_and_its_twin"]) as keep:
        print("   other programs kept off cores", keep.report["cores_kept_free"], ":",
              keep.report.get("processes_moved_off", 0), "moved,",
              keep.report.get("processes_already_off", 0), "already off,",
              keep.report.get("processes_that_could_not_be_moved", 0), "could not be moved",
              keep.report.get("result", ""))
        if keep.report.get("run_as_administrator") is False:
            print("   (not run as administrator: Windows' own programs could not be moved)")
        elif keep.report.get("run_as_administrator"):
            print("   (run as administrator; debug privilege switched on:",
                  keep.report.get("debug_privilege_on"), ")")
        rows, header = time_all(jobs)
        for row in rows:
            row.append("1")                          # attempt 1
        again = time_again(rows, header)
    header = header + ["attempt"]
    print("   every moved program got its cores back:",
          keep.report.get("processes_given_their_cores_back", 0), "of",
          keep.report.get("processes_moved_off", 0),
          "(the rest had closed)" if keep.report.get("processes_that_had_already_closed") else "")
    env["other_programs_during_timing"] = keep.report
    env["points_timed_again"] = again
    save_environment(env)
    with open(RESULTS + "/raw_runs.csv", "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(rows)
    print("\nwrote", len(rows), "measurements to", RESULTS + "/raw_runs.csv")


def jitter_of_points(rows, header):
    """The timing jitter of every point: {(name, msg bytes, out bytes): %}."""
    col = {name: i for i, name in enumerate(header)}
    per_call = {}
    for row in rows:
        point = (row[col["target"]], row[col["msg_bytes"]], row[col["out_bytes"]])
        per_call.setdefault(point, []).append(int(row[col["rdtsc_ticks"] if "rdtsc_ticks" in col else col["cycles"]]) / int(row[col["reps"]]))
    jitter = {}
    for point, values in per_call.items():
        if len(values) < 2:
            continue
        mean = sum(values) / len(values)
        std = (sum((v - mean) ** 2 for v in values) / (len(values) - 1)) ** 0.5
        jitter[point] = std / mean * 100
    return jitter


def time_again(rows, header):
    """Time once more every point with timing jitter of TIME_AGAIN_AT % or
    more. The new rows are added to rows as attempt 2. Returns what was
    timed again, for environment.json."""
    first = jitter_of_points(rows, header)
    jittery = [p for p in first if first[p] >= TIME_AGAIN_AT]
    if not jittery:
        print("   no point has timing jitter of", TIME_AGAIN_AT, "% or more: nothing to time again")
        return []
    print("   timing again", len(jittery), "point(s) with timing jitter of", TIME_AGAIN_AT, "% or more")
    jobs = []
    for name, mode, folder, sizes in TARGETS:
        again_sizes = []
        for target, msg, out in jittery:
            if target == name:
                # The size we pass is the message length, or for AKDF the
                # length of the new key.
                again_sizes.append(int(out) if mode == "AKDF" else int(msg))
        if again_sizes:
            jobs.append((name, mode, folder, sorted(again_sizes)))
    new_rows, new_header = time_all(jobs)
    second = jitter_of_points(new_rows, new_header)
    for row in new_rows:
        row.append("2")                              # attempt 2
        rows.append(row)
    report = []
    for point in sorted(jittery):
        target, msg, out = point
        report.append({"target": target, "msg_bytes": int(msg), "out_bytes": int(out),
                       "first_jitter_pct": round(first[point], 2),
                       "second_jitter_pct": round(second.get(point, float("nan")), 2)})
        print("     ", target.ljust(15), ("out " + out if target == "akdf" else msg).rjust(8),
              "bytes:", "%.2f%%" % first[point], "->", "%.2f%%" % second.get(point, float("nan")))
    return report


def time_all(jobs):
    """Run each benchmark program once, with all its sizes."""
    header = None
    rows = []
    for name, mode, folder, sizes in jobs:
        size_list = []
        for size in sizes:
            size_list.append(str(size))
        exe = os.path.abspath(BUILD + "/bench_" + name + ".exe")
        result = subprocess.run([exe, name, str(RUNS), ",".join(size_list), str(CORE)],
                                capture_output=True, text=True)
        if result.returncode != 0:
            print("\nFAILED:", name)
            print(result.stderr)
            sys.exit(1)
        lines = result.stdout.strip().splitlines()
        header = lines[0].split(",")
        for line in lines[1:]:
            rows.append(line.split(","))
        print("  ", name.ljust(15), str(len(lines) - 1).rjust(4), "rows  ", result.stderr.strip())
    return rows, header


if __name__ == "__main__":
    if not os.path.isdir(CXOF):
        print(CXOF, "is missing. Run  python make_variants.py  first.")
        sys.exit(1)
    if PILOT:
        print("*** PILOT RUN: 5 repetitions, 2 or 3 sizes per program, saved in results_pilot ***\n")
    env = machine()
    build_programs()
    correctness()
    code_size()
    measure(env)
