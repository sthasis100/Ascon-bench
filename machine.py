"""
===========================================================================
OUR OWN CODE - written by Team 4, University at Albany (INSuRE, Fall 2026)
for the project "Performance Benchmarking for Ascon Extensions (v1)".
This file is NOT part of the Ascon designers' repository (ascon-c).
---------------------------------------------------------------------------
machine.py  -  facts about the computer, and keeping its core free

run_all.py uses the three parts of this file:

  cpu_details(core)
      The chip and its caches, read from the operating system, so they are
      recorded in environment.json automatically: the CPU name and vendor,
      its rated speed, the number of physical cores and logical processors,
      the size of every cache (L1 data, L1 instructions, L2, L3), and which
      logical processors share the core we measure on.

  power_details()
      The Windows power plan, the power mode (Best power efficiency,
      Balanced or Best performance), and whether the laptop is on the
      charger. The power mode changes how fast the CPU runs, so every run
      that is compared must use the same one.

  KeepOtherProgramsOff(cores)
      While the functions are timed, every other program on the computer is
      moved off the measuring core and its twin (the other logical
      processor of the same physical core), so they cannot run there. When
      the timing is finished, every program gets its old cores back.
      This is "best effort", and we record exactly how well it worked:
        - Without administrator rights, Windows only lets us move our own
          user's programs. Run the Command Prompt "as administrator" to
          move the system's programs too: then we also switch on Windows'
          "debug privilege" for this script, which is what lets an
          administrator change the background services. It is switched
          off again when the timing is finished.
        - A few protected Windows processes can never be moved, even by an
          administrator, and hardware interrupts are handled by Windows
          itself. These are counted, not hidden.
        - Programs that start while we are timing are not moved.
        - If the window is closed in the middle of the timing, the moved
          programs keep their reduced cores until they are restarted (or
          the computer is).
      It works on Windows only; elsewhere it does nothing and says so.
===========================================================================
"""
import os
import platform
import sys


# ------------------------------------------------------------ the chip
def cpu_details(core):
    """Facts about the CPU and its caches, as a dictionary."""
    if sys.platform == "win32":
        return windows_details(core)
    return linux_details(core)


def describe_caches(caches):
    """Turn {(level, kind): [size_bytes, count, shared_by, line_bytes]} into
    a dictionary for environment.json, in the order L1d, L1i, L2, L3."""
    result = {}
    for level, kind in sorted(caches, key=lambda k: (k[0], k[1] != "data")):
        size, count, shared_by, line = caches[(level, kind)]
        name = "L" + str(level)
        if kind != "unified":
            name = name + "_" + kind                 # L1_data, L1_instruction
        result[name] = {
            "size_kb_each": size // 1024,
            "how_many": count,
            "total_kb": size * count // 1024,
            "shared_by_logical_processors": shared_by,
            "line_bytes": line,
        }
    return result


def windows_details(core):
    import ctypes
    import winreg
    details = {}
    # 1. The name, vendor, identifier and rated speed, from the registry.
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
        for field, value_name in [("cpu", "ProcessorNameString"),
                                  ("cpu_vendor", "VendorIdentifier"),
                                  ("cpu_identifier", "Identifier"),
                                  ("rated_mhz", "~MHz")]:
            try:
                value = winreg.QueryValueEx(key, value_name)[0]
                details[field] = value.strip() if isinstance(value, str) else value
            except OSError:
                pass
    except OSError:
        pass

    # 2. Cores and caches, from GetLogicalProcessorInformation.
    class CacheDescriptor(ctypes.Structure):
        _fields_ = [("Level", ctypes.c_ubyte), ("Associativity", ctypes.c_ubyte),
                    ("LineSize", ctypes.c_ushort), ("Size", ctypes.c_uint32),
                    ("Type", ctypes.c_int)]

    class Union(ctypes.Union):
        _fields_ = [("Flags", ctypes.c_ubyte), ("NodeNumber", ctypes.c_uint32),
                    ("Cache", CacheDescriptor), ("Reserved", ctypes.c_ulonglong * 2)]

    class Info(ctypes.Structure):
        _fields_ = [("ProcessorMask", ctypes.c_size_t), ("Relationship", ctypes.c_int),
                    ("u", Union)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    get_info = kernel32.GetLogicalProcessorInformation
    get_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    get_info.restype = ctypes.c_int
    length = ctypes.c_uint32(0)
    get_info(None, ctypes.byref(length))            # asks how much room it needs
    count = length.value // ctypes.sizeof(Info)
    if count == 0:
        details["cache_note"] = "Windows did not report the cores and caches"
        return details
    table = (Info * count)()
    if not get_info(table, ctypes.byref(length)):
        details["cache_note"] = "Windows did not report the cores and caches"
        return details

    kinds = {0: "unified", 1: "instruction", 2: "data", 3: "trace"}
    physical_cores = 0
    packages = 0
    all_logical = 0
    twins = []
    caches = {}
    for entry in table:
        mask = entry.ProcessorMask
        if entry.Relationship == 0:                  # one physical core
            physical_cores = physical_cores + 1
            all_logical = all_logical | mask
            if (mask >> core) & 1:
                twins = [i for i in range(64) if (mask >> i) & 1]
        elif entry.Relationship == 3:                # one CPU package (chip)
            packages = packages + 1
        elif entry.Relationship == 2:                # one cache
            c = entry.u.Cache
            key = (c.Level, kinds.get(c.Type, str(c.Type)))
            shared_by = bin(mask).count("1")
            if key not in caches:
                caches[key] = [c.Size, 0, shared_by, c.LineSize]
            caches[key][1] = caches[key][1] + 1
    details["chips"] = packages
    details["physical_cores"] = physical_cores
    details["logical_processors"] = bin(all_logical).count("1")
    details["logical_processors_per_core"] = details["logical_processors"] // max(physical_cores, 1)
    details["measuring_core_and_its_twin"] = twins or [core]
    details["caches"] = describe_caches(caches)
    return details


def linux_details(core):
    """The same facts on Linux (used only when testing the scripts there)."""
    details = {"cpu": platform.processor() or "unknown"}
    try:
        with open("/proc/cpuinfo") as f:
            for line in f:
                if line.startswith("model name"):
                    details["cpu"] = line.split(":", 1)[1].strip()
                elif line.startswith("vendor_id"):
                    details["cpu_vendor"] = line.split(":", 1)[1].strip()
    except OSError:
        pass
    base = "/sys/devices/system/cpu/"
    logical = [n for n in os.listdir(base) if n.startswith("cpu") and n[3:].isdigit()]
    cores = set()
    for n in logical:
        try:
            with open(base + n + "/topology/thread_siblings_list") as f:
                cores.add(f.read().strip())
        except OSError:
            pass
    details["physical_cores"] = len(cores) or None
    details["logical_processors"] = len(logical)
    try:
        with open(base + "cpu" + str(core) + "/topology/thread_siblings_list") as f:
            details["measuring_core_and_its_twin"] = parse_list(f.read().strip())
    except OSError:
        details["measuring_core_and_its_twin"] = [core]
    caches = {}
    seen = set()
    for n in logical:
        folder = base + n + "/cache/"
        if not os.path.isdir(folder):
            continue
        for index in os.listdir(folder):
            if not index.startswith("index"):
                continue
            try:
                def read(name):
                    with open(folder + index + "/" + name) as f:
                        return f.read().strip()
                level = int(read("level"))
                kind = read("type").lower()
                shared = read("shared_cpu_list")
                size = int(read("size").rstrip("K")) * 1024
                line = int(read("coherency_line_size"))
            except (OSError, ValueError):
                continue
            if (level, kind, shared) in seen:
                continue
            seen.add((level, kind, shared))
            key = (level, kind)
            if key not in caches:
                caches[key] = [size, 0, len(parse_list(shared)), line]
            caches[key][1] = caches[key][1] + 1
    if caches:
        details["caches"] = describe_caches(caches)
    return details


def parse_list(text):
    """'2-3,6' -> [2, 3, 6]"""
    numbers = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            numbers.extend(range(int(a), int(b) + 1))
        elif part:
            numbers.append(int(part))
    return numbers


# ----------------------------------------------------------- power settings
POWER_MODES = {                     # Windows' power-mode slider (Settings > Power)
    "961cc777-2547-4f9d-8174-7d86181b8a7a": "Best power efficiency",
    "00000000-0000-0000-0000-000000000000": "Balanced",
    "3af9b8d9-7c97-431d-ad78-34a8bfea439f": "Balanced",
    "ded574b5-45a0-4f42-8737-46345c09c238": "Best performance",
}


def power_details():
    """The power plan, the power mode and the power source, as a dictionary."""
    if sys.platform != "win32":
        return {"note": "only recorded on Windows"}
    import ctypes
    import subprocess
    from ctypes import wintypes
    details = {}
    # 1. The power plan, for example "Balanced".
    try:
        text = subprocess.run(["powercfg", "/getactivescheme"], capture_output=True,
                              text=True).stdout.strip()
        if "(" in text and text.endswith(")"):
            details["power_plan"] = text[text.rindex("(") + 1:-1]
    except OSError:
        pass

    # 2. The power mode set with the slider in Settings.
    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_ubyte * 8)]
    try:
        get_mode = ctypes.WinDLL("powrprof").PowerGetEffectiveOverlayScheme
        get_mode.argtypes = [ctypes.POINTER(GUID)]
        get_mode.restype = wintypes.DWORD
        g = GUID()
        if get_mode(ctypes.byref(g)) == 0:
            mode_id = "%08x-%04x-%04x-%02x%02x-%02x%02x%02x%02x%02x%02x" % (
                (g.Data1, g.Data2, g.Data3) + tuple(g.Data4))
            details["power_mode"] = POWER_MODES.get(mode_id, "unknown")
            details["power_mode_id"] = mode_id
    except (OSError, AttributeError):
        pass

    # 3. Charger or battery.
    class Status(ctypes.Structure):
        _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                    ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                    ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]
    s = Status()
    if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        details["power_source"] = {0: "battery", 1: "charger"}.get(s.ACLineStatus, "unknown")
        if s.BatteryLifePercent <= 100:
            details["battery_percent"] = s.BatteryLifePercent
    return details


def set_debug_privilege(on):
    """Switch Windows' "debug privilege" on or off for this script. Only an
    administrator has it; with it switched on, an administrator may change
    the background services. Returns True if it worked."""
    import ctypes
    from ctypes import wintypes

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class LuidAndAttributes(ctypes.Structure):
        _fields_ = [("Luid", LUID), ("Attributes", wintypes.DWORD)]

    class TokenPrivileges(ctypes.Structure):
        _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Privileges", LuidAndAttributes * 1)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                        ctypes.POINTER(wintypes.HANDLE)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    advapi.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR,
                                             ctypes.POINTER(LUID)]
    advapi.LookupPrivilegeValueW.restype = wintypes.BOOL
    advapi.AdjustTokenPrivileges.argtypes = [wintypes.HANDLE, wintypes.BOOL,
                                             ctypes.POINTER(TokenPrivileges), wintypes.DWORD,
                                             ctypes.c_void_p, ctypes.c_void_p]
    advapi.AdjustTokenPrivileges.restype = wintypes.BOOL

    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0020 | 0x0008,  # adjust + query
                                   ctypes.byref(token)):
        return False
    luid = LUID()
    if not advapi.LookupPrivilegeValueW(None, "SeDebugPrivilege", ctypes.byref(luid)):
        kernel.CloseHandle(token)
        return False
    wanted = TokenPrivileges()
    wanted.PrivilegeCount = 1
    wanted.Privileges[0].Luid = luid
    wanted.Privileges[0].Attributes = 0x2 if on else 0          # 0x2 = switched on
    ctypes.set_last_error(0)
    ok = advapi.AdjustTokenPrivileges(token, False, ctypes.byref(wanted), 0, None, None)
    error = ctypes.get_last_error()       # 1300: this user does not have the privilege
    kernel.CloseHandle(token)
    return bool(ok) and error == 0


# ------------------------------------------ keeping the core free (Windows)
class KeepOtherProgramsOff:
    """Use as:   with KeepOtherProgramsOff([2, 3]) as keep:  ...time...
    Afterwards, keep.report says what happened."""

    def __init__(self, cores):
        self.cores = list(cores)
        self.moved = []                 # (process id, its old cores)
        self.report = {"cores_kept_free": self.cores}

    def __enter__(self):
        if sys.platform != "win32":
            self.report["result"] = "not done: this only works on Windows"
            return self
        import ctypes
        from ctypes import wintypes
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.k.OpenProcess.restype = wintypes.HANDLE
        self.k.GetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_size_t),
                                                  ctypes.POINTER(ctypes.c_size_t)]
        self.k.GetProcessAffinityMask.restype = wintypes.BOOL
        self.k.SetProcessAffinityMask.argtypes = [wintypes.HANDLE, ctypes.c_size_t]
        self.k.SetProcessAffinityMask.restype = wintypes.BOOL
        self.k.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k.K32EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                                            ctypes.POINTER(wintypes.DWORD)]
        self.k.K32EnumProcesses.restype = wintypes.BOOL
        self.ctypes = ctypes
        self.wintypes = wintypes
        self.debug = set_debug_privilege(True)    # works only as administrator

        # Every running process.
        size = 4096
        while True:
            pids = (wintypes.DWORD * size)()
            used = wintypes.DWORD(0)
            self.k.K32EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(used))
            n = used.value // ctypes.sizeof(wintypes.DWORD)
            if n < size:
                break
            size = size * 2

        free = 0
        for c in self.cores:
            free = free | (1 << c)
        me = os.getpid()                # this script: its children (the
        already_off = 0                 # benchmark programs) must keep core 2
        could_not = 0
        for i in range(n):
            pid = pids[i]
            if pid == 0 or pid == me:
                continue
            old = self.affinity(pid)
            if old is None:
                could_not = could_not + 1
                continue
            if old & free == 0:
                already_off = already_off + 1
                continue
            new = old & ~free
            if new == 0 or not self.set_affinity(pid, new):
                could_not = could_not + 1
                continue
            self.moved.append((pid, old))
        try:
            admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            admin = False
        self.report.update({
            "run_as_administrator": admin,
            "debug_privilege_on": self.debug,
            "processes_seen": n,
            "processes_moved_off": len(self.moved),
            "processes_already_off": already_off,
            "processes_that_could_not_be_moved": could_not,
            "not_covered": "hardware interrupts, protected Windows processes, "
                           "and programs started during the timing",
        })
        return self

    def affinity(self, pid):
        """The cores a process may use, or None if Windows does not let us see it."""
        handle = self.k.OpenProcess(0x1000 | 0x0200, False, pid)   # query + set
        if not handle:
            return None
        process_mask = self.ctypes.c_size_t(0)
        system_mask = self.ctypes.c_size_t(0)
        ok = self.k.GetProcessAffinityMask(handle, self.ctypes.byref(process_mask),
                                           self.ctypes.byref(system_mask))
        self.k.CloseHandle(handle)
        if not ok:
            return None
        return process_mask.value

    def set_affinity(self, pid, mask):
        handle = self.k.OpenProcess(0x1000 | 0x0200, False, pid)
        if not handle:
            return False
        ok = self.k.SetProcessAffinityMask(handle, mask)
        self.k.CloseHandle(handle)
        return bool(ok)

    def __exit__(self, *problem):
        # Give every program its old cores back, even if the timing failed.
        if self.moved:
            restored = 0
            for pid, old in self.moved:
                if self.set_affinity(pid, old):
                    restored = restored + 1
            self.report["processes_given_their_cores_back"] = restored
            self.report["processes_that_had_already_closed"] = len(self.moved) - restored
        if getattr(self, "debug", False):
            set_debug_privilege(False)
        return False
