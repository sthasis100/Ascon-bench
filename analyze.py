"""
===========================================================================
OUR OWN CODE - written by Team 4, University at Albany (INSuRE, Fall 2026)
for the project "Performance Benchmarking for Ascon Extensions (v1)".
This file is NOT part of the Ascon designers' repository (ascon-c).
---------------------------------------------------------------------------
analyze.py  -  turn the raw measurements into statistics

THE METRICS (how each one is calculated)
  ticks per call    RDTSC ticks for one timed batch / calls in the batch.
                    The main result. RDTSC is the CPU's time-stamp counter:
                    it ticks at a fixed rate, so ticks are close to, but
                    not exactly, CPU cycles
  median            the middle value of the repetitions (30 in the real
                    study): the execution time we report
  mean, standard deviation, fastest, slowest
                    of the same repetitions
  timing jitter     how much the repetitions of one point vary: their
                    standard deviation as a % of their mean. run_all.py
                    times a point with 5% or more once more, straight away
                    (5% is our own rule of thumb, not a published
                    standard). For such a point the SECOND timing is used
                    here; the first stays in raw_runs.csv as attempt 1,
                    and its timing jitter is in first_jitter_pct.
  ns per call       ticks per call / nominal GHz - a conversion, not a
                    second clock
  ticks per byte   median ticks per call / size in bytes
  MB/s              size in bytes / median ns per call x 1000
  For AKDF, "size" is the length of the new key it makes (16, 32 or 64
  bytes); for the other three, it is the message length.

WHAT IT WRITES (in the results folder)
  summary.csv            per function and size: runs, mean, median,
                         standard deviation, fastest, slowest, timing
                         jitter, ticks per byte, ns, MB/s, and whether
                         the point was timed again (with the first
                         timing's jitter)
  raw_runs_detailed.csv  every single measurement: algorithm,
                         implementation, sizes, repetition, ticks, time,
                         attempt, and whether it is the one used

RUN (Command Prompt, in the project folder)
  python analyze.py                  the real results (results)
  python analyze.py results_pilot    the pilot's results
===========================================================================
"""
import json
import sys

import pandas as pd

from run_all import TARGETS    # the one place each program's Ascon folder is listed

RESULTS = "results"
if len(sys.argv) > 1:
    RESULTS = sys.argv[1]

raw = pd.read_csv(RESULTS + "/raw_runs.csv")

# Older results name the RDTSC counts "cycles"; we call them rdtsc_ticks.
raw = raw.rename(columns=lambda c: c.replace("cycles", "rdtsc_ticks"))
with open(RESULTS + "/environment.json") as f:
    ghz = json.load(f)["nominal_ghz"]

# Each program's Ascon folder, for raw_runs_detailed.csv.
folders = {}
for name, mode, folder, sizes in TARGETS:
    folders[name] = folder

# ------------------------------------------------ one value per measurement
# The size of a point is the message length - except for AKDF, where it is
# the length of the new key (the output).
raw["size"] = raw["msg_bytes"]
is_kdf = raw["mode"] == "akdf"
raw.loc[is_kdf, "size"] = raw.loc[is_kdf, "out_bytes"]
raw["rdtsc_ticks_per_call"] = raw["rdtsc_ticks"] / raw["reps"]
if ghz:
    raw["ns_per_call"] = raw["rdtsc_ticks_per_call"] / ghz

# Attempt 1 is the first timing. A point timed again (timing jitter of 5%
# or more) also has attempt 2, and that is the one we use. Older results
# have no attempt column: everything there is attempt 1.
if "attempt" not in raw.columns:
    raw["attempt"] = 1
last = raw.groupby(["target", "size"])["attempt"].transform("max")
raw["used"] = raw["attempt"] == last

# Every measurement, one row each, as our project plan asks for.
detail = raw.copy()
detail["algorithm"] = detail["target"]
detail["implementation"] = detail["target"].map(folders)
detail["repetition"] = detail["run"]
detail["used"] = detail["used"].map({True: "yes", False: "no"})
columns = ["algorithm", "implementation", "key_bytes", "msg_bytes",
           "out_bytes", "attempt", "used", "repetition", "reps", "rdtsc_ticks", "rdtsc_ticks_per_call"]
if ghz:
    columns.append("ns_per_call")
detail[columns].to_csv(RESULTS + "/raw_runs_detailed.csv", index=False)

# ------------------------------------------------------------------ summary
used = raw[raw["used"]]
groups = used.groupby(["target", "size"])["rdtsc_ticks_per_call"]
summary = groups.agg(["count", "mean", "median", "std", "min", "max"]).reset_index()
summary = summary.rename(columns={"count": "runs", "mean": "rdtsc_ticks_mean",
                                  "median": "rdtsc_ticks_median", "std": "rdtsc_ticks_std",
                                  "min": "rdtsc_ticks_min", "max": "rdtsc_ticks_max"})
summary["jitter_pct"] = summary["rdtsc_ticks_std"] / summary["rdtsc_ticks_mean"] * 100
summary["rdtsc_ticks_per_byte_median"] = summary["rdtsc_ticks_median"] / summary["size"]
if ghz:
    summary["ns_median"] = summary["rdtsc_ticks_median"] / ghz
    summary["MBps_median"] = summary["size"] / summary["ns_median"] * 1000
# The points that were timed again, and how much the first timing varied.
first = raw[raw["attempt"] == 1].groupby(["target", "size"])["rdtsc_ticks_per_call"]
first = (first.std() / first.mean() * 100).rename("first_jitter_pct").reset_index()
summary = summary.merge(first, on=["target", "size"], how="left")
timed_again = raw.groupby(["target", "size"])["attempt"].max().rename("timed_again").reset_index()
timed_again["timed_again"] = timed_again["timed_again"].map(lambda a: "yes" if a > 1 else "no")
summary = summary.merge(timed_again, on=["target", "size"], how="left")
summary.loc[summary["timed_again"] == "no", "first_jitter_pct"] = None
summary.to_csv(RESULTS + "/summary.csv", index=False)

# ----------------------------------------------------------------- headline
worst = summary.loc[summary["jitter_pct"].idxmax()]
print(len(raw), "measurements ->", len(summary), "summary rows ("
      + str(raw["target"].nunique()) + " functions)")
again = summary[summary["timed_again"] == "yes"]
print(len(again), "point(s) were timed again because the first timing had timing jitter of 5% or more"
      + (":" if len(again) > 0 else ""))
for i in range(len(again)):
    row = again.iloc[i]
    print(f"   {row['target']:15} {int(row['size']):>6} bytes   first {row['first_jitter_pct']:6.2f}%"
          f"   used (second) {row['jitter_pct']:6.2f}%")
print("clock: RDTSC; nominal frequency", ghz, "GHz, used only to convert ticks to ns and MB/s")
print(f"timing jitter: median {summary['jitter_pct'].median():.2f}%, worst {worst['jitter_pct']:.2f}% "
      f"({worst['target']} at {int(worst['size'])} bytes)")
jittery = summary[summary["jitter_pct"] >= 5]
print(len(jittery), "of", len(summary), "points have timing jitter of 5% or more"
      + (" (even after being timed again) - look at these:" if len(jittery) > 0 else ""))
for i in range(len(jittery)):
    row = jittery.iloc[i]
    print(f"   {row['target']:15} {int(row['size']):>6} bytes   {row['jitter_pct']:6.2f}%")
print("\nmedian ticks per call, smallest and largest size:")
for name in folders:
    part = summary[summary["target"] == name].sort_values("size")
    if len(part) == 0:
        continue
    first = part.iloc[0]
    last = part.iloc[-1]
    print(f"   {name:15} {first['rdtsc_ticks_median']:10.1f} at {int(first['size']):>6} bytes"
          f"   {last['rdtsc_ticks_median']:12.1f} at {int(last['size']):>6} bytes")
print("\nwrote", RESULTS + "/summary.csv and raw_runs_detailed.csv")
