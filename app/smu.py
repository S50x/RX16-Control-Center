"""CPU power limits and real CPU watts through PawnIO (replaces RyzenAdj + WinRing0 + inpoutx64 since 1.5.1).

PawnIO is a signed kernel driver that only runs signed modules. pawnio\\RyzenSMU.bin (official build,
PawnIO.Modules 0.2.12) only lets us talk to the SMU mailboxes and read the SMU power table - unlike
WinRing0/inpoutx64, which expose raw hardware access.
Needs PawnIO installed (winget install namazso.PawnIO) and admin rights. Without them every call returns None/False.

  python smu.py --test out.json     read, set 30 W, read back, restore (run elevated, with the app closed)
"""
import ctypes
import json
import os
import struct
import sys
import threading
import time
import winreg

BASE = os.path.dirname(os.path.abspath(__file__))
MODULE = os.path.join(BASE, "pawnio", "RyzenSMU.bin")

# CodeName indexes in RyzenSMU.p. The RX16's Ryzen 7 H 255 is family 19h model 75h: RyzenAdj calls it Hawk Point,
# RyzenSMU.p calls it Phoenix (23). Same mailboxes and message ids; the table version below is the real layout check.
SUPPORTED = (23, 30)
TABLE_VERSION = 0x4C0009        # layout verified on this RX16
TABLE_QWORDS = 0xB00 // 8
# MP1 mailbox and message ids for Hawk Point (same as RyzenAdj's nb_smu_ops.c / api.c)
MSG, RSP, ARGS = 0x3B10528, 0x3B10578, 0x3B10998
SET_STAPM, SET_FAST, SET_SLOW = 0x14, 0x15, 0x16
SMU_OK = 1

FIELDS = {   # name (as the UI expects it) -> offset in the power table
    "STAPM LIMIT": 0x00, "STAPM VALUE": 0x04, "PPT LIMIT FAST": 0x08, "PPT VALUE FAST": 0x0C,
    "PPT LIMIT SLOW": 0x10, "PPT VALUE SLOW": 0x14, "THM LIMIT CORE": 0x40, "THM VALUE CORE": 0x44,
}
CORE_POWER = [0x0804 + 4 * i for i in range(8)]   # per-core power, W
CHIP_POWER = 0x000C                               # whole-chip power, W


class SmuError(Exception):
    pass


def library_path():
    """PawnIOLib.dll of the installed PawnIO, or None when it isn't installed."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO",
                            0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            folder = winreg.QueryValueEx(k, "InstallLocation")[0].strip('"')
    except OSError:
        folder = ""
    folder = folder or os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "PawnIO")
    path = os.path.join(folder, "PawnIOLib.dll")
    return path if os.path.isfile(path) else None


class Smu:
    def __init__(self):
        self.lock = threading.RLock()
        self.lib = self.handle = self.mutex = None
        self.error = None            # why it isn't working: "not_installed" or a message

    # ---------------------------------------------------------------- driver
    def _open(self):
        if self.handle:
            return
        path = library_path()
        if not path:
            raise SmuError("not_installed")
        if self.lib is None:
            lib = ctypes.WinDLL(path)
            u64p, size = ctypes.POINTER(ctypes.c_uint64), ctypes.c_size_t
            lib.pawnio_open.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
            lib.pawnio_load.argtypes = [ctypes.c_void_p, ctypes.c_char_p, size]
            lib.pawnio_execute.argtypes = [ctypes.c_void_p, ctypes.c_char_p, u64p, size, u64p, size, ctypes.POINTER(size)]
            lib.pawnio_close.argtypes = [ctypes.c_void_p]
            for f in (lib.pawnio_open, lib.pawnio_load, lib.pawnio_execute, lib.pawnio_close):
                f.restype = ctypes.c_int32
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.WaitForSingleObject.restype = ctypes.c_uint32
            k32.ReleaseMutex.argtypes = [ctypes.c_void_p]
            # shared by every tool that touches the AMD PCI registers (HWiNFO, LibreHardwareMonitor...)
            self.mutex = k32.CreateMutexW(None, 0, "Global\\Access_PCI")
            if not self.mutex:
                raise SmuError("Access_PCI mutex unavailable")
            self.k32, self.lib = k32, lib
        with open(MODULE, "rb") as f:
            blob = f.read()
        h = ctypes.c_void_p()
        self._check(self.lib.pawnio_open(ctypes.byref(h)), "pawnio_open")
        self.handle = h
        try:
            self._check(self.lib.pawnio_load(h, blob, len(blob)), "pawnio_load")
            with _Pci(self):
                code = self._call("ioctl_get_code_name", (), 1)[0]
                if code not in SUPPORTED:
                    raise SmuError(f"unsupported CPU (code {code})")
                version = self._call("ioctl_resolve_pm_table", (), 2)[0]
                if version != TABLE_VERSION:
                    raise SmuError(f"unsupported power table {version:x}")
        except Exception:
            self.close()
            raise

    def close(self):
        if self.handle:
            self.lib.pawnio_close(self.handle)
            self.handle = None

    @staticmethod
    def _check(hr, what):
        if hr < 0:
            raise SmuError(f"{what} failed (0x{hr & 0xFFFFFFFF:08X})")

    def _call(self, name, args=(), n_out=0):
        inp = (ctypes.c_uint64 * max(1, len(args)))(*args)
        out = (ctypes.c_uint64 * max(1, n_out))()
        got = ctypes.c_size_t()
        self._check(self.lib.pawnio_execute(self.handle, name.encode(), inp, len(args), out, n_out, ctypes.byref(got)), name)
        if got.value < n_out:
            raise SmuError(f"{name}: short answer")
        return list(out[:n_out])

    # ---------------------------------------------------------------- SMU
    def _table(self):
        with _Pci(self):
            for _ in range(3):
                self._call("ioctl_update_pm_table")
                raw = struct.pack(f"<{TABLE_QWORDS}Q", *self._call("ioctl_read_pm_table", (), TABLE_QWORDS))
                if struct.unpack_from("<f", raw, 0)[0] > 0:     # the first transfer after boot can be empty
                    return raw
                time.sleep(0.05)
        raise SmuError("empty power table")

    def _mp1(self, msg, value):
        """One message to the MP1 mailbox (the caller holds the PCI mutex for the whole exchange)."""
        write = lambda reg, v: self._call("ioctl_write_smu_register", (reg, v))
        write(RSP, 0)
        for i in range(6):
            write(ARGS + 4 * i, value if i == 0 else 0)
        write(MSG, msg)
        end = time.monotonic() + 1
        while time.monotonic() < end:
            rsp = self._call("ioctl_read_smu_register", (RSP,), 1)[0]
            if rsp:
                if rsp != SMU_OK:
                    raise SmuError(f"SMU rejected 0x{msg:x} (0x{rsp:x})")
                return
        raise SmuError(f"SMU timeout on 0x{msg:x}")

    def _run(self, fn):
        """Run fn with the driver open; on failure reopen once (sleep/resume, driver update)."""
        with self.lock:
            for attempt in (0, 1):
                try:
                    self._open()
                    result = fn()
                    self.error = None
                    return result
                except (SmuError, OSError) as e:
                    self.error = str(e)
                    self.close()
                    if self.error == "not_installed" or attempt:
                        return None

    # ---------------------------------------------------------------- public
    def read(self):
        """{'info': limits and values, 'cpu': cores W, 'chip': whole chip W, 'ms': read time} or None."""
        t = time.perf_counter()
        raw = self._run(self._table)
        if raw is None:
            return None
        f = lambda off: struct.unpack_from("<f", raw, off)[0]
        info = {k: round(f(o), 3) for k, o in FIELDS.items() if abs(f(o)) < 1e6}   # also drops nan/inf (invalid JSON)
        info["family"] = "Hawk Point"
        cores = [f(o) for o in CORE_POWER]
        good = all(0 <= c < 200 for c in cores)
        return {"info": info, "cpu": round(sum(cores), 1) if good else None, "chip": round(f(CHIP_POWER), 1),
                "ts": time.time(), "ms": round((time.perf_counter() - t) * 1000)}

    def set_limits(self, stapm, slow, fast):
        """Watts. True only when the SMU reports the new limits back."""
        def go():
            with _Pci(self):
                self._mp1(SET_STAPM, int(stapm * 1000))
                self._mp1(SET_SLOW, int(slow * 1000))
                self._mp1(SET_FAST, int(fast * 1000))
            return True
        if not self._run(go):
            return False
        for _ in range(5):
            r = self.read()
            if r and limits_match(r["info"], stapm, slow, fast):
                return True
            time.sleep(0.1)
        return False


def limits_match(info, stapm, slow, fast):
    return (abs(info.get("STAPM LIMIT", -1) - stapm) < 0.5 and abs(info.get("PPT LIMIT SLOW", -1) - slow) < 0.5
            and abs(info.get("PPT LIMIT FAST", -1) - fast) < 0.5)


class _Pci:
    """Holds Global\\Access_PCI (recursive for the same thread)."""
    def __init__(self, smu):
        self.s = smu

    def __enter__(self):
        if self.s.k32.WaitForSingleObject(self.s.mutex, 5000) not in (0, 0x80):   # 0x80 = abandoned, still ours
            raise SmuError("PCI bus busy")

    def __exit__(self, *_):
        self.s.k32.ReleaseMutex(self.s.mutex)


def _test(path):
    out, smu = {}, Smu()
    try:
        out["before"] = smu.read()
        out["reads_ms"] = [(smu.read() or {}).get("ms") for _ in range(10)]
        out["read_error"] = smu.error
        if out["before"]:
            i = out["before"]["info"]
            old = i["STAPM LIMIT"], i["PPT LIMIT SLOW"], i["PPT LIMIT FAST"]
            try:
                out["set_30W"] = smu.set_limits(30, 30, 35)
                out["set_error"] = smu.error
                out["during"] = smu.read()
            finally:
                out["restored"] = smu.set_limits(*old)
                out["after"] = smu.read()
    except Exception as e:
        out["exception"] = repr(e)
    finally:
        smu.close()
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1)


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--test":
    _test(sys.argv[2])
