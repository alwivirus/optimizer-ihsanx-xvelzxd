# -*- coding: utf-8 -*-
"""
IHSANNX1 // PERFORMANCE ENGINE - backend
=========================================

Mesin deteksi hardware (GPU / CPU / RAM / layar DPI-aware), optimizer Windows yang
aman dan dapat dibalik, serta sistem backup & restore berbasis
``backup/restore_point.json``.

Prinsip keamanan yang dipegang di seluruh file ini:
  * Tidak ada tweak yang dijalankan sebelum nilai aslinya tercatat di restore point.
    Jika backup gagal ditulis, tweak DIBATALKAN.
  * Menonaktifkan sebuah modul = mengembalikan nilai ASLI dari backup (bukan menulis
    nilai "default" hasil tebakan).
  * Prioritas proses maksimal HIGH_PRIORITY_CLASS. REALTIME ditolak secara eksplisit.
  * Semua akses Registry / subprocess / file / proses dibungkus try-except dan
    dilaporkan ke log UI, sehingga aplikasi tidak pernah force-close
    (termasuk tanpa emulator dan tanpa hak Administrator).
"""
from __future__ import annotations

import base64
import codecs
import csv
import ctypes
import datetime
import hashlib
import io
import json
import os
import platform
import re
import shutil
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

try:  # winreg hanya ada di Windows
    import winreg  # type: ignore
except ImportError:  # pragma: no cover - non-Windows
    winreg = None  # type: ignore

import psutil

# ============================================================================
# KONSTANTA
# ============================================================================
APP_NAME = "IHSANNX1XVELZZXD"
APP_VERSION = "1.6.0"
IS_WINDOWS = os.name == "nt"

# Konfigurasi LicenseSeat API (HWID Lock 1 Perangkat)
LICENSESEAT_API_BASE = "https://licenseseat.com/api/v1"
LICENSESEAT_PRODUCT_SLUG = "optimize-ihsanx1xvelzxf"
LICENSESEAT_API_KEY = "pk_live_Jabr134mw6XM8NVRBWLMc9gP3JReUq63N"

# Pemetaan merek mouse (VID USB & kata kunci nama perangkat) -> proses software mouse yang AKTIF berjalan
MOUSE_BRAND_PROFILES = [
    {"brand": "HYPERX", "vids": ("0951", "03F0"), "hints": ("hyperx", "pulsefire"),
     "sw_name": "HyperX NGENUITY", "procs": ("ngenuity2.exe", "ngenuity2helper.exe")},
    {"brand": "LOGITECH", "vids": ("046D",), "hints": ("logitech", "g pro", "g102", "g203", "g304", "g305", "g402", "g502", "superlight", "lightspeed"),
     "sw_name": "Logitech G HUB", "procs": ("lghub.exe", "lghub_agent.exe", "lghub_system_tray.exe", "logioptionsplus_agent.exe", "lcore.exe")},
    {"brand": "RAZER", "vids": ("1532",), "hints": ("razer", "viper", "deathadder", "basilisk", "orochi", "cobra"),
     "sw_name": "Razer Synapse", "procs": ("razer synapse 3.exe", "razer synapse.exe", "razerappengine.exe")},
    {"brand": "STEELSERIES", "vids": ("1038",), "hints": ("steelseries", "rival", "aerox", "prime", "sensei"),
     "sw_name": "SteelSeries GG", "procs": ("steelseriesgg.exe", "steelseriesengine.exe")},
    {"brand": "CORSAIR", "vids": ("1B1C",), "hints": ("corsair", "harpoon", "katar", "sabre", "dark core", "scimitar"),
     "sw_name": "Corsair iCUE", "procs": ("icue.exe",)},
    {"brand": "GLORIOUS", "vids": (), "hints": ("glorious", "model o", "model d", "model i"),
     "sw_name": "Glorious Core", "procs": ("glorious core.exe", "gloriouscore.exe")},
    {"brand": "PULSAR", "vids": ("3367",), "hints": ("pulsar", "xlite"),
     "sw_name": "Pulsar Fusion", "procs": ("pulsar fusion.exe", "pulsarfusion.exe")},
    {"brand": "FANTECH", "vids": (), "hints": ("fantech", "helios", "aria", "kanata", "crypto", "venom", "thor", "raigor"),
     "sw_name": "Fantech Software", "procs": ("fantech.exe", "helios.exe", "aria.exe")},
    {"brand": "REXUS", "vids": (), "hints": ("rexus", "daxa", "xierra", "arion"),
     "sw_name": "Rexus / Daxa Software", "procs": ("rexus.exe", "daxa.exe")},
    {"brand": "VORTEX", "vids": (), "hints": ("vortex", "noir"),
     "sw_name": "VortexSeries / Noir Software", "procs": ("vortexseries.exe", "noir.exe")},
    {"brand": "ATK_VXE", "vids": (), "hints": ("vxe", "vgn", "atk", "dragonfly"),
     "sw_name": "ATK / VXE / VGN Hub", "procs": ("vgn hub.exe", "atk v hub.exe", "vxehub.exe")},
    {"brand": "LAMZU_AJAZZ", "vids": (), "hints": ("lamzu", "ajazz", "attack shark", "kysona", "delux", "mchose", "zaopin"),
     "sw_name": "Mouse Driver Software", "procs": ("attack shark.exe", "ajazz.exe", "lamzu.exe")},
    {"brand": "BLOODY", "vids": ("09DA",), "hints": ("bloody", "a4tech"),
     "sw_name": "A4Tech Bloody", "procs": ("bloody7.exe", "bloody6.exe")},
    {"brand": "ASUS", "vids": ("0B05",), "hints": ("rog ", "asus", "gladius", "keris", "harpe"),
     "sw_name": "ASUS Armoury Crate", "procs": ("armourycrate.exe", "armourycrate.usersessionhelper.exe")},
    {"brand": "MSI", "vids": ("1462",), "hints": ("msi ", "clutch gm"),
     "sw_name": "MSI Center", "procs": ("msi.centralserver.exe", "dc_v2.exe")},
    {"brand": "ZOWIE", "vids": ("260D",), "hints": ("zowie", "benq"),
     "sw_name": "Zowie (Driverless)", "procs": ()},
    {"brand": "HP", "vids": ("03F0",), "hints": ("hp ", "omen", "hewlett"),
     "sw_name": "OMEN Gaming Hub", "procs": ("omencommandcenterbackground.exe", "hp.omen.omeninstallmonitor.exe")},
]
UNIVERSAL_MOUSE_SOFTWARE = [
    ("X-Mouse Button Control", ("xmousebuttoncontrol.exe",)),
]

if getattr(sys, "frozen", False):
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
    BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
elif os.environ.get("IHSANNX1_APP_DIR"):
    BASE_DIR = os.path.abspath(os.environ["IHSANNX1_APP_DIR"])
    BUNDLE_DIR = os.path.abspath(os.environ.get("IHSANNX1_BUNDLE_DIR") or BASE_DIR)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = BASE_DIR

DEFAULT_BACKUP_DIR = os.path.join(BASE_DIR, "backup")
LOG_DIR = os.path.join(BASE_DIR, "logs")
UI_FILE = os.path.join(BUNDLE_DIR, "ui", "index.html")
VIDEO_FILE = os.path.join(BUNDLE_DIR, "assets", "intro.mp4")
ICON_FILE = os.path.join(BUNDLE_DIR, "assets", "app.ico")
UNCAP_DLL = os.path.join(BUNDLE_DIR, "assets", "UncapEngine.dll")

CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0
GUID_RE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

POWER_ULTIMATE = "e9a42b02-d5df-448d-aa00-03f14749eb61"
POWER_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
POWER_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"

# Win32 priority classes (nilai numerik resmi, sama dengan konstanta psutil di Windows)
IDLE_PRIORITY = 0x40
BELOW_NORMAL_PRIORITY = 0x4000
NORMAL_PRIORITY = 0x20
ABOVE_NORMAL_PRIORITY = 0x8000
HIGH_PRIORITY = 0x80
REALTIME_PRIORITY = 0x100  # TIDAK PERNAH dipakai - hanya untuk penolakan eksplisit
PRIORITY_NAMES = {
    IDLE_PRIORITY: "IDLE", BELOW_NORMAL_PRIORITY: "BELOW NORMAL", NORMAL_PRIORITY: "NORMAL",
    ABOVE_NORMAL_PRIORITY: "ABOVE NORMAL", HIGH_PRIORITY: "HIGH", REALTIME_PRIORITY: "REALTIME",
}
ALLOWED_PRIORITIES = {IDLE_PRIORITY, BELOW_NORMAL_PRIORITY, NORMAL_PRIORITY, ABOVE_NORMAL_PRIORITY, HIGH_PRIORITY}

REG_SZ, REG_EXPAND_SZ, REG_BINARY, REG_DWORD, REG_MULTI_SZ, REG_QWORD = 1, 2, 3, 4, 7, 11
REG_TYPE_NAMES = {REG_SZ: "REG_SZ", REG_EXPAND_SZ: "REG_EXPAND_SZ", REG_BINARY: "REG_BINARY",
                  REG_DWORD: "REG_DWORD", REG_MULTI_SZ: "REG_MULTI_SZ", REG_QWORD: "REG_QWORD"}

MOUSE_KEY = r"Control Panel\Mouse"
KEYBOARD_KEY = r"Control Panel\Keyboard"
GPU_PREF_KEY = r"Software\Microsoft\DirectX\UserGpuPreferences"
TCPIP_IF_KEY = r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters\Interfaces"
DISPLAY_CLASS_KEY = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"

PROGRAM_DATA = os.environ.get("ProgramData", r"C:\ProgramData")
PROGRAM_FILES = os.environ.get("ProgramFiles", r"C:\Program Files")
PROGRAM_FILES_X86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
EMU_FAMILIES = ("BlueStacks_nxt", "BlueStacks_msi5", "BlueStacks")
EMU_PROCESS_NAMES = {"hd-player.exe"}
CONF_KEYS = ("dpi", "max_fps", "enable_high_fps", "enable_vsync")
CONF_LINE_RE = re.compile(r'^bst\.instance\.([A-Za-z0-9_\-]+)\.([A-Za-z0-9_]+)=(.*?)\s*$')

# Tabel resmi pengali pointer Windows (slider 1..20 => multiplier)
WINDOWS_SENS_MULTIPLIER = {1: 0.03125, 2: 0.0625, 3: 0.125, 4: 0.25, 5: 0.375, 6: 0.5, 7: 0.625, 8: 0.75,
                           9: 0.875, 10: 1.0, 11: 1.25, 12: 1.5, 13: 1.75, 14: 2.0, 15: 2.25, 16: 2.5,
                           17: 2.75, 18: 3.0, 19: 3.25, 20: 3.5}

try:
    codecs.lookup("oem")
    OEM_ENCODING = "oem"
except LookupError:  # pragma: no cover - non-Windows
    OEM_ENCODING = "utf-8"


class BackupError(Exception):
    """Dilempar jika restore point tidak bisa dipastikan ada -> tweak dibatalkan."""


class FriendlyError(Exception):
    """Kesalahan yang pesannya aman & ramah untuk ditampilkan langsung ke UI."""


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def run_cmd(args, timeout: float = 15, encoding: str = OEM_ENCODING):
    """Menjalankan perintah tanpa shell & tanpa jendela konsol. Tidak pernah melempar exception."""
    try:
        cp = subprocess.run(args, capture_output=True, text=True, encoding=encoding, errors="replace",
                            timeout=timeout, creationflags=CREATE_NO_WINDOW, stdin=subprocess.DEVNULL)
        return cp.returncode == 0, cp.stdout or "", cp.stderr or ""
    except FileNotFoundError:
        return False, "", f"perintah tidak ditemukan: {args[0]}"
    except subprocess.TimeoutExpired:
        return False, "", f"timeout {timeout}s: {args[0]}"
    except Exception as e:  # noqa: BLE001
        return False, "", str(e)


# ============================================================================
# REGISTRY LAYER (dengan pencatatan tipe data & key-existed)
# ============================================================================
if winreg is not None:
    _HIVES = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}
    _WOW64 = getattr(winreg, "KEY_WOW64_64KEY", 0)
else:  # pragma: no cover
    _HIVES, _WOW64 = {}, 0


def _hive(root: str):
    if winreg is None:
        raise FriendlyError("Registry Windows tidak tersedia pada OS ini.")
    return _HIVES[root]


def reg_id(root: str, path: str, name: str) -> str:
    return f"{root}\\{path}\\{name}"


def _reg_encode(value):
    if isinstance(value, (bytes, bytearray)):
        return {"__b64__": base64.b64encode(bytes(value)).decode("ascii")}
    return value


def _reg_decode(value, regtype):
    if isinstance(value, dict) and "__b64__" in value:
        return base64.b64decode(value["__b64__"])
    if regtype in (REG_DWORD, REG_QWORD) and value is not None:
        return int(value)
    if regtype in (REG_SZ, REG_EXPAND_SZ) and value is not None:
        return str(value)
    return value


def reg_read(root: str, path: str, name: str) -> dict:
    """Membaca satu value. Selalu mengembalikan dict (tidak melempar)."""
    out = {"root": root, "path": path, "name": name, "key_existed": False,
           "exists": False, "value": None, "type": None, "type_name": None}
    try:
        with winreg.OpenKey(_hive(root), path, 0, winreg.KEY_READ | _WOW64) as key:
            out["key_existed"] = True
            try:
                val, typ = winreg.QueryValueEx(key, name)
                out.update(exists=True, value=_reg_encode(val), type=typ,
                           type_name=REG_TYPE_NAMES.get(typ, f"TYPE_{typ}"))
            except FileNotFoundError:
                pass
    except FileNotFoundError:
        pass
    except PermissionError:
        out["error"] = "access_denied"
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)
    return out


def reg_value(root: str, path: str, name: str, default=None):
    r = reg_read(root, path, name)
    return _reg_decode(r["value"], r["type"]) if r["exists"] else default


def reg_write(root: str, path: str, name: str, value, regtype: int) -> None:
    """Menulis value (membuat key bila perlu). Melempar PermissionError bila tidak ada hak."""
    with winreg.CreateKeyEx(_hive(root), path, 0, winreg.KEY_SET_VALUE | _WOW64) as key:
        winreg.SetValueEx(key, name, 0, regtype, _reg_decode(value, regtype))


def reg_delete_value(root: str, path: str, name: str) -> None:
    try:
        with winreg.OpenKey(_hive(root), path, 0, winreg.KEY_SET_VALUE | _WOW64) as key:
            winreg.DeleteValue(key, name)
    except FileNotFoundError:
        pass


def reg_delete_key_if_empty(root: str, path: str) -> bool:
    """Menghapus key HANYA jika kosong (tanpa value & subkey) - dipakai untuk key yang dulu tidak ada."""
    try:
        with winreg.OpenKey(_hive(root), path, 0, winreg.KEY_READ | _WOW64) as key:
            subkeys, values, _ = winreg.QueryInfoKey(key)
        if subkeys == 0 and values == 0:
            winreg.DeleteKeyEx(_hive(root), path, _WOW64, 0)
            return True
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def reg_entry_matches(current: dict, original: dict) -> bool:
    if not original.get("exists"):
        return not current.get("exists")
    return (bool(current.get("exists")) and current.get("type") == original.get("type")
            and current.get("value") == original.get("value"))


# ============================================================================
# NATIVE WIN32 (SystemParametersInfoW, display DPI-aware, timer resolution)
# ============================================================================
class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", ctypes.c_wchar * 32), ("dmSpecVersion", ctypes.c_ushort),
        ("dmDriverVersion", ctypes.c_ushort), ("dmSize", ctypes.c_ushort), ("dmDriverExtra", ctypes.c_ushort),
        ("dmFields", ctypes.c_ulong), ("dmUnion", ctypes.c_byte * 16), ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short), ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short), ("dmFormName", ctypes.c_wchar * 32), ("dmLogPixels", ctypes.c_ushort),
        ("dmBitsPerPel", ctypes.c_ulong), ("dmPelsWidth", ctypes.c_ulong), ("dmPelsHeight", ctypes.c_ulong),
        ("dmDisplayFlags", ctypes.c_ulong), ("dmDisplayFrequency", ctypes.c_ulong), ("dmICMMethod", ctypes.c_ulong),
        ("dmICMIntent", ctypes.c_ulong), ("dmMediaType", ctypes.c_ulong), ("dmDitherType", ctypes.c_ulong),
        ("dmReserved1", ctypes.c_ulong), ("dmReserved2", ctypes.c_ulong), ("dmPanningWidth", ctypes.c_ulong),
        ("dmPanningHeight", ctypes.c_ulong),
    ]


class Native:
    SPI_GETMOUSE, SPI_SETMOUSE = 0x0003, 0x0004
    SPI_GETKEYBOARDSPEED, SPI_SETKEYBOARDSPEED = 0x000A, 0x000B
    SPI_GETKEYBOARDDELAY, SPI_SETKEYBOARDDELAY = 0x0016, 0x0017
    SPI_GETMOUSESPEED, SPI_SETMOUSESPEED = 0x0070, 0x0071
    SPIF_UPDATEINIFILE, SPIF_SENDCHANGE = 0x01, 0x02

    _user32 = None
    _spi = None
    _dpi_method = "none"

    @classmethod
    def user32(cls):
        if not IS_WINDOWS:
            raise FriendlyError("Fungsi Win32 hanya tersedia di Windows.")
        if cls._user32 is None:
            # Instance WinDLL privat agar argtypes tidak bentrok dengan library lain (pywebview, dll).
            cls._user32 = ctypes.WinDLL("user32", use_last_error=True)
            spi = cls._user32.SystemParametersInfoW
            spi.argtypes = [ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
            spi.restype = ctypes.c_int
            cls._spi = spi
        return cls._user32

    @classmethod
    def _call_spi(cls, action, uiparam, pvparam, flags):
        cls.user32()
        if not cls._spi(action, uiparam, pvparam, flags):
            raise OSError(ctypes.get_last_error(), f"SystemParametersInfoW(0x{action:04X}) gagal")

    @staticmethod
    def _flags(persist: bool) -> int:
        return (Native.SPIF_UPDATEINIFILE | Native.SPIF_SENDCHANGE) if persist else Native.SPIF_SENDCHANGE

    # ---------- mouse ----------
    @classmethod
    def get_mouse(cls):
        arr = (ctypes.c_int * 3)()
        cls._call_spi(cls.SPI_GETMOUSE, 0, ctypes.cast(arr, ctypes.c_void_p), 0)
        return [int(arr[0]), int(arr[1]), int(arr[2])]

    @classmethod
    def set_mouse(cls, threshold1: int, threshold2: int, accel: int, persist: bool = True):
        arr = (ctypes.c_int * 3)(int(threshold1), int(threshold2), int(accel))
        cls._call_spi(cls.SPI_SETMOUSE, 0, ctypes.cast(arr, ctypes.c_void_p), cls._flags(persist))

    @classmethod
    def get_mouse_speed(cls) -> int:
        v = ctypes.c_int(0)
        cls._call_spi(cls.SPI_GETMOUSESPEED, 0, ctypes.cast(ctypes.pointer(v), ctypes.c_void_p), 0)
        return int(v.value)

    @classmethod
    def set_mouse_speed(cls, speed: int, persist: bool = True):
        speed = max(1, min(20, int(speed)))
        cls._call_spi(cls.SPI_SETMOUSESPEED, 0, ctypes.c_void_p(speed), cls._flags(persist))

    # ---------- keyboard ----------
    @classmethod
    def get_keyboard(cls):
        d, s = ctypes.c_int(0), ctypes.c_uint(0)
        cls._call_spi(cls.SPI_GETKEYBOARDDELAY, 0, ctypes.cast(ctypes.pointer(d), ctypes.c_void_p), 0)
        cls._call_spi(cls.SPI_GETKEYBOARDSPEED, 0, ctypes.cast(ctypes.pointer(s), ctypes.c_void_p), 0)
        return int(d.value), int(s.value)

    @classmethod
    def set_keyboard(cls, delay: int, speed: int, persist: bool = True):
        cls._call_spi(cls.SPI_SETKEYBOARDDELAY, max(0, min(3, int(delay))), None, cls._flags(persist))
        cls._call_spi(cls.SPI_SETKEYBOARDSPEED, max(0, min(31, int(speed))), None, cls._flags(persist))

    # ---------- privileges ----------
    @staticmethod
    def is_admin() -> bool:
        try:
            return bool(ctypes.windll.shell32.IsUserAnAdmin()) if IS_WINDOWS else os.geteuid() == 0  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return False

    # ---------- display ----------
    @classmethod
    def set_dpi_awareness(cls) -> str:
        """Wajib dipanggil sebelum membaca metrik layar agar tidak meleset pada scaling 125%/150%."""
        if cls._dpi_method != "none" or not IS_WINDOWS:
            return cls._dpi_method
        try:
            # System DPI-aware: GetSystemMetrics / GetDpiForSystem mengembalikan piksel FISIK,
            # tidak lagi tervirtualisasi oleh Display Scaling 125% / 150%.
            if cls.user32().SetProcessDPIAware():
                cls._dpi_method = "SetProcessDPIAware"
                return cls._dpi_method
        except Exception:  # noqa: BLE001
            pass
        try:
            hr = ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
            # S_OK atau E_ACCESSDENIED (awareness sudah diset sebelumnya) sama-sama valid
            cls._dpi_method = "SetProcessDpiAwareness" if hr in (0, -2147024891) else "unavailable"
        except Exception:  # noqa: BLE001
            cls._dpi_method = "unavailable"
        return cls._dpi_method

    @classmethod
    def display_info(cls) -> dict:
        cls.set_dpi_awareness()
        u32 = cls.user32()
        info = {"width": 0, "height": 0, "refresh": 60, "bits": 32, "dpi": 96, "scale_percent": 100,
                "logical_width": 0, "logical_height": 0, "monitors": 1, "method": cls._dpi_method,
                "source": "EnumDisplaySettingsW"}
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(DEVMODEW)
        enum = u32.EnumDisplaySettingsW
        enum.argtypes = [ctypes.c_wchar_p, ctypes.c_ulong, ctypes.POINTER(DEVMODEW)]
        enum.restype = ctypes.c_int
        if enum(None, 0xFFFFFFFF, ctypes.byref(dm)):  # ENUM_CURRENT_SETTINGS
            info["width"], info["height"] = int(dm.dmPelsWidth), int(dm.dmPelsHeight)
            info["refresh"] = int(dm.dmDisplayFrequency) or 60
            info["bits"] = int(dm.dmBitsPerPel) or 32
        info["logical_width"] = int(u32.GetSystemMetrics(0))
        info["logical_height"] = int(u32.GetSystemMetrics(1))
        if not info["width"]:
            info["width"], info["height"] = info["logical_width"], info["logical_height"]
            info["source"] = "GetSystemMetrics (DPI-aware)"
        try:
            info["monitors"] = max(1, int(u32.GetSystemMetrics(80)))  # SM_CMONITORS
        except Exception:  # noqa: BLE001
            pass
        dpi = 0
        try:
            dpi = int(u32.GetDpiForSystem())
        except Exception:  # noqa: BLE001
            try:
                gdi32 = ctypes.WinDLL("gdi32")
                u32.GetDC.restype = ctypes.c_void_p
                u32.GetDC.argtypes = [ctypes.c_void_p]
                u32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                gdi32.GetDeviceCaps.argtypes = [ctypes.c_void_p, ctypes.c_int]
                hdc = u32.GetDC(None)
                dpi = int(gdi32.GetDeviceCaps(hdc, 88))  # LOGPIXELSX
                u32.ReleaseDC(None, hdc)
            except Exception:  # noqa: BLE001
                dpi = 96
        info["dpi"] = dpi or 96
        info["scale_percent"] = int(round(info["dpi"] / 96 * 100))
        return info

    # ---------- timer resolution ----------
    @staticmethod
    def timer_query() -> dict:
        ntdll = ctypes.WinDLL("ntdll")
        fn = ntdll.NtQueryTimerResolution
        fn.argtypes = [ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong)]
        fn.restype = ctypes.c_long
        coarse, fine, cur = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
        status = fn(ctypes.byref(coarse), ctypes.byref(fine), ctypes.byref(cur))
        if status != 0:
            raise OSError(f"NtQueryTimerResolution NTSTATUS 0x{status & 0xFFFFFFFF:08X}")
        return {"coarsest_ms": coarse.value / 10000, "finest_ms": fine.value / 10000, "current_ms": cur.value / 10000,
                "finest_units": fine.value}

    @staticmethod
    def timer_set(units: int, enable: bool):
        ntdll = ctypes.WinDLL("ntdll")
        fn = ntdll.NtSetTimerResolution
        fn.argtypes = [ctypes.c_ulong, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_ulong)]
        fn.restype = ctypes.c_long
        cur = ctypes.c_ulong()
        status = fn(int(units), 1 if enable else 0, ctypes.byref(cur))
        return status & 0xFFFFFFFF, cur.value


# ============================================================================
# UNCAP ENGINE (Stellary.PX / UncapEngine.dll - FPS Boost & In-Process Priority)
# ============================================================================
class UncapEngine:
    """Integrasi native UncapEngine.dll dari Stellary.PX via WH_GETMESSAGE/WH_CALLWNDPROC."""

    SHMEM_SIZE = 2168
    MAGIC = b"OPTFPS01"
    VERSION = 3
    FLAG_UNCAPPED = 1 << 6
    FLAG_FAKE_ACTIVE = 1 << 9
    FLAG_PRIORITY_ABOVE = 1 << 10
    FLAG_ARMED = 1 << 11
    FLAG_HOOK_MASK = (1 << 0) | (1 << 1) | (1 << 7) | (1 << 8)

    @staticmethod
    def _dll_path() -> str:
        """Salin UncapEngine.dll ke folder permanen agar tidak berada di _MEI temp PyInstaller."""
        if not os.path.isfile(UNCAP_DLL):
            return UNCAP_DLL
        base = os.environ.get("LOCALAPPDATA") or BASE_DIR
        dst_dir = os.path.join(base, "IHSANNX1")
        dst = os.path.join(dst_dir, "UncapEngine.dll")
        try:
            os.makedirs(dst_dir, exist_ok=True)
            if not os.path.isfile(dst) or os.path.getsize(dst) != os.path.getsize(UNCAP_DLL):
                shutil.copy2(UNCAP_DLL, dst)
            return dst
        except OSError:
            return UNCAP_DLL

    @classmethod
    def write_config(cls, multiplier: int = 2) -> None:
        mult = max(1, min(10, int(multiplier)))
        body = f"[FakeFps]\r\nEnabled=1\r\nMultiplier={mult}\r\nJitter=1\r\n"
        dll_dir = os.path.dirname(cls._dll_path())
        for p in (os.path.join(dll_dir, "enigma.ini"),
                  os.path.join(PROGRAM_DATA, "enigma.ini"),
                  os.path.join(BASE_DIR, "enigma.ini")):
            try:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w", encoding="ascii") as f:
                    f.write(body)
            except OSError:
                continue

    @classmethod
    def read_telemetry(cls, pid: int) -> dict:
        empty = {"valid": False, "fps": 0.0, "avg_ms": 0.0, "p95_ms": 0.0, "min_ms": 0.0, "max_ms": 0.0,
                 "frames": 0, "dropped": 0, "flags": 0, "armed": False, "hooked": False,
                 "uncapped": False, "priority_above": False}
        if not IS_WINDOWS or not pid:
            return empty
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
        k32.OpenFileMappingW.restype = ctypes.c_void_p
        k32.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
        k32.MapViewOfFile.restype = ctypes.c_void_p
        k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]

        h_map = k32.OpenFileMappingW(0x0004, 0, f"Local\\OptimaizerFps_{int(pid)}")
        if not h_map:
            return empty
        try:
            ptr = k32.MapViewOfFile(h_map, 0x0004, 0, 0, cls.SHMEM_SIZE)
            if not ptr:
                return empty
            try:
                buf = (ctypes.c_ubyte * cls.SHMEM_SIZE).from_address(ptr)
                raw = bytes(buf[:96])
            finally:
                k32.UnmapViewOfFile(ptr)
        finally:
            k32.CloseHandle(h_map)

        if raw[:8] != cls.MAGIC:
            return empty
        ver, size, flags = struct.unpack_from("<III", raw, 8)
        if ver != cls.VERSION or size != cls.SHMEM_SIZE:
            return empty
        frames, dropped = struct.unpack_from("<QQ", raw, 40)
        avg_ms, p95_ms, min_ms, max_ms = struct.unpack_from("<dddd", raw, 56)
        fps = round(1000.0 / avg_ms, 1) if avg_ms > 0.0001 else 0.0
        return {
            "valid": True, "fps": fps, "avg_ms": round(avg_ms, 2), "p95_ms": round(p95_ms, 2),
            "min_ms": round(min_ms, 2), "max_ms": round(max_ms, 2), "frames": int(frames),
            "dropped": int(dropped), "flags": int(flags),
            "armed": bool(flags & cls.FLAG_ARMED),
            "hooked": bool(flags & cls.FLAG_HOOK_MASK),
            "uncapped": bool(flags & cls.FLAG_UNCAPPED),
            "priority_above": bool(flags & cls.FLAG_PRIORITY_ABOVE),
        }

    @staticmethod
    def _find_gui_thread(pid: int):
        if not IS_WINDOWS or not pid:
            return 0, 0
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        enum_proc_t = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
        u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        u32.GetWindowThreadProcessId.restype = ctypes.c_uint32
        u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        u32.IsWindowVisible.restype = ctypes.c_int
        u32.EnumWindows.argtypes = [enum_proc_t, ctypes.c_void_p]
        u32.EnumWindows.restype = ctypes.c_int
        found = []

        @enum_proc_t
        def enum_cb(hwnd, _):
            p = ctypes.c_uint32(0)
            tid = u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
            if p.value == pid and u32.IsWindowVisible(hwnd):
                found.append((int(tid), int(hwnd)))
                return 0
            return 1

        u32.EnumWindows(enum_cb, None)
        if not found:
            @enum_proc_t
            def enum_any(hwnd, _):
                p = ctypes.c_uint32(0)
                tid = u32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                if p.value == pid:
                    found.append((int(tid), int(hwnd)))
                    return 0
                return 1
            u32.EnumWindows(enum_any, None)
        return found[0] if found else (0, 0)

    @staticmethod
    def _gadget_rva(dll_path: str):
        with open(dll_path, "rb") as f:
            b = f.read()
        if len(b) < 0x40:
            return None
        pe = struct.unpack_from("<i", b, 0x3C)[0]
        if pe <= 0 or pe + 24 > len(b):
            return None
        sections = struct.unpack_from("<H", b, pe + 6)[0]
        opt_size = struct.unpack_from("<H", b, pe + 20)[0]
        table = pe + 24 + opt_size
        for i in range(sections):
            ent = table + i * 40
            if ent + 40 > len(b):
                return None
            vsize, va, rsize, raw, chars = struct.unpack_from("<IIII12xI", b, ent + 8)
            if not (chars & 0x20000000):
                continue
            end = min(len(b), raw + min(vsize, rsize))
            for off in range(raw, end - 2):
                if b[off] in (0x33, 0x31) and b[off + 1] == 0xC0 and b[off + 2] == 0xC3:
                    return va + (off - raw)
        return None

    @classmethod
    def _call_export_via_hook(cls, pid: int, export_name: bytes, wparam: int = 0) -> bool:
        dll = cls._dll_path()
        tid, hwnd = cls._find_gui_thread(pid)
        if not tid or not hwnd or not os.path.isfile(dll):
            return False
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32]
        k32.LoadLibraryExW.restype = ctypes.c_void_p
        k32.GetProcAddress.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        k32.GetProcAddress.restype = ctypes.c_void_p
        k32.FreeLibrary.argtypes = [ctypes.c_void_p]
        u32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        u32.SetWindowsHookExW.restype = ctypes.c_void_p
        u32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
        u32.SendMessageTimeoutW.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_size_t,
                                            ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_size_t)]

        image = k32.LoadLibraryExW(dll, None, 1)  # DONT_RESOLVE_DLL_REFERENCES
        if not image:
            return False
        try:
            proc = k32.GetProcAddress(image, export_name)
            if not proc:
                return False
            hook = u32.SetWindowsHookExW(4, proc, image, tid)  # WH_CALLWNDPROC
            if not hook:
                return False
            try:
                res = ctypes.c_size_t(0)
                sent = u32.SendMessageTimeoutW(hwnd, 0, wparam, 0, 2, 2500, ctypes.byref(res))
                return bool(sent)
            finally:
                u32.UnhookWindowsHookEx(hook)
        finally:
            k32.FreeLibrary(image)

    @classmethod
    def inject_or_arm(cls, pid: int, multiplier: int = 2) -> tuple[bool, str]:
        dll = cls._dll_path()
        if not os.path.isfile(dll):
            return False, f"UncapEngine.dll tidak ditemukan: {dll}"
        cls.write_config(multiplier)
        tel = cls.read_telemetry(pid)
        if tel["valid"]:
            ok = cls._call_export_via_hook(pid, b"OptimaizerHook")
            tel = cls.read_telemetry(pid)
            if ok or tel["armed"]:
                return True, f"UncapEngine aktif ({multiplier}x) - {tel['fps']} FPS (avg {tel['avg_ms']} ms)."
            return False, "UncapEngine sudah termuat namun gagal di-rearm."

        tid, _ = cls._find_gui_thread(pid)
        if not tid:
            return False, "Thread GUI emulator belum siap."
        gadget = cls._gadget_rva(dll)
        if gadget is None:
            return False, "Gadget xor/ret tidak ditemukan di UncapEngine.dll."

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_uint32]
        k32.LoadLibraryExW.restype = ctypes.c_void_p
        k32.FreeLibrary.argtypes = [ctypes.c_void_p]
        u32.SetWindowsHookExW.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        u32.SetWindowsHookExW.restype = ctypes.c_void_p
        u32.PostThreadMessageW.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t, ctypes.c_size_t]
        u32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]

        image = k32.LoadLibraryExW(dll, None, 1)
        if not image:
            return False, f"LoadLibraryEx gagal (Win32 {ctypes.get_last_error()})."
        try:
            hook = u32.SetWindowsHookExW(3, image + gadget, image, tid)  # WH_GETMESSAGE
            if not hook:
                return False, f"SetWindowsHookEx gagal (Win32 {ctypes.get_last_error()})."
            try:
                if not u32.PostThreadMessageW(tid, 0, 0, 0):
                    return False, f"PostThreadMessage gagal (Win32 {ctypes.get_last_error()})."
                for _ in range(35):
                    time.sleep(0.1)
                    tel = cls.read_telemetry(pid)
                    if tel["valid"]:
                        return True, f"UncapEngine aktif ({multiplier}x) - {tel['fps']} FPS (avg {tel['avg_ms']} ms)."
                return False, "UncapEngine dipetakan, menunggu frame pertama emulator."
            finally:
                u32.UnhookWindowsHookEx(hook)
        finally:
            k32.FreeLibrary(image)

    @classmethod
    def unhook(cls, pid: int) -> tuple[bool, str]:
        tel = cls.read_telemetry(pid)
        if not tel["valid"]:
            return True, "UncapEngine tidak aktif pada proses ini."
        ok = cls._call_export_via_hook(pid, b"OptimaizerUnhook")
        after = cls.read_telemetry(pid)
        if ok or not after["hooked"]:
            return True, "Hook UncapEngine dilepas (FPS kembali normal)."
        return False, "Gagal melepas hook UncapEngine."

    @classmethod
    def set_priority(cls, pid: int, above_normal: bool = True) -> tuple[bool, str]:
        if not cls.read_telemetry(pid)["valid"]:
            return False, "UncapEngine belum dimuat."
        cls._call_export_via_hook(pid, b"OptimaizerSetPriority", 1 if above_normal else 0)
        for _ in range(16):
            tel = cls.read_telemetry(pid)
            if tel["valid"] and tel["priority_above"] == above_normal:
                return True, f"Prioritas emulator diatur ke {'ABOVE NORMAL' if above_normal else 'NORMAL'} (in-process)."
            time.sleep(0.05)
        return False, "Flag prioritas in-process tidak berubah."


# ============================================================================
# AUTO DRAG TO HEAD (Windows SendInput Macro saat LMB ditahan + Hotkey Kustom)
# ============================================================================
class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_uint32),
                ("dwFlags", ctypes.c_uint32), ("time", ctypes.c_uint32), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("mi", _MOUSEINPUT)]


def _play_toggle_sound(enabled: bool):
    if not IS_WINDOWS:
        return

    def _beep():
        try:
            import winsound
            if enabled:
                winsound.Beep(950, 75)
                winsound.Beep(1400, 95)
            else:
                winsound.Beep(720, 75)
                winsound.Beep(450, 95)
        except Exception:  # noqa: BLE001
            pass

    threading.Thread(target=_beep, daemon=True).start()


class AutoDragEngine:
    """Membantu drag vertikal ke atas secara konsisten saat Klik Kiri (tombol tembak) ditahan."""

    def __init__(self, get_emu_pids_fn, is_allowed_fn=None):
        self._get_pids = get_emu_pids_fn
        self._is_allowed = is_allowed_fn or (lambda: True)
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self.enabled = False
        self.hotkey_vk = 0x77  # default F8
        self.hotkey_name = "F8"
        self.drag_px = 6
        self.interval_ms = 14
        self.only_emulator = True
        self.drag_mode = "instant"  # "instant" = tembakan 1 langsung head; "second_shot" = tembakan 1 badan -> 2/tekan head
        self.stabilize_enabled = False
        self.stabilize_level = 6  # 1..10 tingkat stabilisasi tembakan
        self.head_lock_mode = "precision"  # "precision" = one-tap head; "spray" = SMG/AR spray lock
        self.max_drag_cap = 120  # batas atas tarikan (px) agar tidak tembus awan
        self.stabilize_hotkey_vk = 0x78  # default F9
        self.stabilize_hotkey_name = "F9"
        self.no_recoil_enabled = False
        self.no_recoil_strength = 7  # 1..10
        self.no_recoil_focus = "head_only"  # "head_only" | "spray_control"
        self.no_recoil_cap = 110
        self.no_recoil_hotkey_vk = 0x79  # default F10
        self.no_recoil_hotkey_name = "F10"
        self._prev_hk = False
        self._prev_stab_hk = False
        self._prev_nr_hk = False
        self._on_toggle = None
        self._on_stab_toggle = None
        self._on_nr_toggle = None
        if IS_WINDOWS:
            threading.Thread(target=self._loop, name="ihx-autodrag", daemon=True).start()

    def configure(self, enabled=None, hotkey_vk=None, hotkey_name=None, drag_px=None,
                  interval_ms=None, only_emulator=None, drag_mode=None, on_toggle=None,
                  stabilize_enabled=None, stabilize_level=None, head_lock_mode=None,
                  max_drag_cap=None, stabilize_hotkey_vk=None, stabilize_hotkey_name=None,
                  on_stab_toggle=None, no_recoil_enabled=None, no_recoil_strength=None,
                  no_recoil_focus=None, no_recoil_cap=None, no_recoil_hotkey_vk=None,
                  no_recoil_hotkey_name=None, on_nr_toggle=None):
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if hotkey_vk is not None:
                self.hotkey_vk = max(1, min(254, int(hotkey_vk)))
            if hotkey_name is not None:
                self.hotkey_name = str(hotkey_name)[:20] or "F8"
            if drag_px is not None:
                self.drag_px = max(1, min(40, int(drag_px)))
            if interval_ms is not None:
                self.interval_ms = max(5, min(60, int(interval_ms)))
            if only_emulator is not None:
                self.only_emulator = bool(only_emulator)
            if drag_mode in ("instant", "second_shot"):
                self.drag_mode = drag_mode
            if stabilize_enabled is not None:
                self.stabilize_enabled = bool(stabilize_enabled)
            if stabilize_level is not None:
                self.stabilize_level = max(1, min(10, int(stabilize_level)))
            if head_lock_mode in ("precision", "spray"):
                self.head_lock_mode = head_lock_mode
            if max_drag_cap is not None:
                self.max_drag_cap = max(40, min(300, int(max_drag_cap)))
            if stabilize_hotkey_vk is not None:
                self.stabilize_hotkey_vk = max(1, min(254, int(stabilize_hotkey_vk)))
            if stabilize_hotkey_name is not None:
                self.stabilize_hotkey_name = str(stabilize_hotkey_name)[:20] or "F9"
            if on_toggle is not None:
                self._on_toggle = on_toggle
            if on_stab_toggle is not None:
                self._on_stab_toggle = on_stab_toggle
            if no_recoil_enabled is not None:
                self.no_recoil_enabled = bool(no_recoil_enabled)
            if no_recoil_strength is not None:
                self.no_recoil_strength = max(1, min(10, int(no_recoil_strength)))
            if no_recoil_focus in ("head_only", "spray_control"):
                self.no_recoil_focus = no_recoil_focus
            if no_recoil_cap is not None:
                self.no_recoil_cap = max(60, min(220, int(no_recoil_cap)))
            if no_recoil_hotkey_vk is not None:
                self.no_recoil_hotkey_vk = max(1, min(254, int(no_recoil_hotkey_vk)))
            if no_recoil_hotkey_name is not None:
                self.no_recoil_hotkey_name = str(no_recoil_hotkey_name)[:20] or "F10"
            if on_nr_toggle is not None:
                self._on_nr_toggle = on_nr_toggle

    def snapshot(self) -> dict:
        with self._lock:
            return {"enabled": self.enabled, "hotkey_vk": self.hotkey_vk, "hotkey_name": self.hotkey_name,
                    "drag_px": self.drag_px, "interval_ms": self.interval_ms,
                    "only_emulator": self.only_emulator, "drag_mode": self.drag_mode,
                    "stabilize_enabled": self.stabilize_enabled, "stabilize_level": self.stabilize_level,
                    "head_lock_mode": self.head_lock_mode, "max_drag_cap": self.max_drag_cap,
                    "stabilize_hotkey_vk": self.stabilize_hotkey_vk,
                    "stabilize_hotkey_name": self.stabilize_hotkey_name,
                    "no_recoil_enabled": self.no_recoil_enabled,
                    "no_recoil_strength": self.no_recoil_strength,
                    "no_recoil_focus": self.no_recoil_focus,
                    "no_recoil_cap": self.no_recoil_cap,
                    "no_recoil_hotkey_vk": self.no_recoil_hotkey_vk,
                    "no_recoil_hotkey_name": self.no_recoil_hotkey_name}

    def stop(self):
        self._stop.set()

    def _is_emu_foreground(self, u32) -> bool:
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return False
        pid = ctypes.c_uint32(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        fg_pid = int(pid.value)
        if fg_pid in (self._get_pids() or ()):
            return True
        try:
            pname = (psutil.Process(fg_pid).name() or "").lower()
            if "hd-player" in pname or "bluestacks" in pname:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        try:
            buf = ctypes.create_unicode_buffer(128)
            u32.GetWindowTextW(hwnd, buf, 128)
            title = buf.value.lower()
            if "bluestacks" in title or "msi app player" in title:
                return True
        except Exception:  # noqa: BLE001
            pass
        return False

    def _loop(self):
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        u32.GetAsyncKeyState.restype = ctypes.c_short
        u32.GetForegroundWindow.restype = ctypes.c_void_p
        u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        u32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        u32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
        u32.SendInput.restype = ctypes.c_uint

        inp = _INPUT()
        inp.type = 0  # INPUT_MOUSE
        inp.mi.dwFlags = 0x0001  # MOUSEEVENTF_MOVE
        inp_size = ctypes.sizeof(_INPUT)
        prev_lmb = False
        press_start = 0.0
        last_release = 0.0
        shot_count = 0
        total_dy_up = 0

        while not self._stop.is_set():
            try:
                if not self._is_allowed():
                    self._stop.wait(0.25)
                    continue
                with self._lock:
                    hk = self.hotkey_vk
                    en = self.enabled
                    px = self.drag_px
                    iv = self.interval_ms
                    only_emu = self.only_emulator
                    mode = self.drag_mode
                    stab_en = self.stabilize_enabled
                    stab_lvl = self.stabilize_level
                    stab_mode = self.head_lock_mode
                    drag_cap = self.max_drag_cap
                    stab_hk = self.stabilize_hotkey_vk
                    nr_en = self.no_recoil_enabled
                    nr_str = self.no_recoil_strength
                    nr_focus = self.no_recoil_focus
                    nr_cap = self.no_recoil_cap
                    nr_hk = self.no_recoil_hotkey_vk
                    cb = self._on_toggle
                    stab_cb = self._on_stab_toggle
                    nr_cb = self._on_nr_toggle

                hk_down = bool(u32.GetAsyncKeyState(hk) & 0x8000) if hk else False
                if hk_down and not self._prev_hk:
                    with self._lock:
                        self.enabled = not self.enabled
                        en = self.enabled
                    _play_toggle_sound(en)
                    if cb:
                        try:
                            cb(en)
                        except Exception:  # noqa: BLE001
                            pass
                self._prev_hk = hk_down

                stab_hk_down = bool(u32.GetAsyncKeyState(stab_hk) & 0x8000) if stab_hk else False
                if stab_hk_down and not self._prev_stab_hk:
                    with self._lock:
                        self.stabilize_enabled = not self.stabilize_enabled
                        stab_en = self.stabilize_enabled
                    _play_toggle_sound(stab_en)
                    if stab_cb:
                        try:
                            stab_cb(stab_en)
                        except Exception:  # noqa: BLE001
                            pass
                self._prev_stab_hk = stab_hk_down

                nr_hk_down = bool(u32.GetAsyncKeyState(nr_hk) & 0x8000) if nr_hk else False
                if nr_hk_down and not self._prev_nr_hk:
                    with self._lock:
                        self.no_recoil_enabled = not self.no_recoil_enabled
                        nr_en = self.no_recoil_enabled
                    _play_toggle_sound(nr_en)
                    if nr_cb:
                        try:
                            nr_cb(nr_en)
                        except Exception:  # noqa: BLE001
                            pass
                self._prev_nr_hk = nr_hk_down

                lmb_down = bool(u32.GetAsyncKeyState(0x01) & 0x8000)  # VK_LBUTTON
                now = time.monotonic()
                if lmb_down and not prev_lmb:
                    shot_count = 1 if (now - last_release > 1.2) else (shot_count + 1)
                    press_start = now
                    total_dy_up = 0
                elif not lmb_down and prev_lmb:
                    last_release = now
                    total_dy_up = 0
                prev_lmb = lmb_down

                if (en or stab_en or nr_en) and lmb_down:
                    if not only_emu or self._is_emu_foreground(u32):
                        dy = 0
                        active_cap = drag_cap
                        if nr_en:
                            active_cap = min(active_cap, nr_cap) if stab_en else nr_cap
                        if en:
                            should_drag = (mode == "instant") or (shot_count >= 2) or ((now - press_start) >= 0.14)
                            if should_drag:
                                dy -= px
                        if stab_en:
                            if stab_mode == "spray":
                                dy -= max(1, stab_lvl // 3)
                            elif (now - press_start) <= 0.12:
                                dy -= max(1, stab_lvl // 4)
                        if nr_en:
                            elapsed = now - press_start
                            if nr_focus == "head_only":
                                # Fokus presisi legit ke area kepala saat tembakan awal lalu tahan agar tidak tembus atas kepala
                                if elapsed <= 0.10:
                                    dy -= max(1, (nr_str + 1) // 3)
                            else:
                                # Spray control halus untuk SMG/AR agar sebaran rapat di area kepala
                                if elapsed <= 0.24:
                                    dy -= max(1, nr_str // 3)
                                else:
                                    dy -= max(1, nr_str // 5)
                        if (stab_en or nr_en) and total_dy_up >= active_cap:
                            dy = 0  # anti-overdrag: kunci presisi di area head agar tidak lewat atas kepala
                        if dy != 0:
                            if (stab_en or nr_en) and total_dy_up + (-dy) > active_cap:
                                dy = -(max(0, active_cap - total_dy_up))
                            if dy != 0:
                                inp.mi.dx = 0
                                inp.mi.dy = dy
                                u32.SendInput(1, ctypes.byref(inp), inp_size)
                                total_dy_up += max(0, -dy)
                    self._stop.wait(iv / 1000.0)
                else:
                    self._stop.wait(0.012)
            except Exception:  # noqa: BLE001
                self._stop.wait(0.05)


# ============================================================================
# EMULATOR CONFIG (bluestacks.conf) - edit per-baris, struktur & EOL dipertahankan
# ============================================================================
def conf_read(path: str) -> str:
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def conf_write(path: str, text: str) -> None:
    # Ditulis in-place (bukan rename) agar ACL / atribut file asli BlueStacks tetap utuh.
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)


def conf_parse(text: str) -> dict:
    instances: dict = {}
    for raw in text.splitlines():
        m = CONF_LINE_RE.match(raw)
        if not m:
            continue
        val = m.group(3)
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            val = val[1:-1]
        instances.setdefault(m.group(1), {})[m.group(2)] = val
    return instances


def conf_get(text: str, full_key: str):
    prefix = full_key + "="
    for raw in text.splitlines():
        if raw.startswith(prefix):
            val = raw[len(prefix):].strip()
            if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                val = val[1:-1]
            return val
    return None


def conf_apply(text: str, updates: dict):
    """Mengubah HANYA baris target. value None = hapus baris. Mengembalikan (teks_baru, eol_ditambahkan)."""
    lines = text.splitlines(keepends=True)
    eol = "\r\n" if "\r\n" in text else "\n"
    eol_added = False
    for key, val in updates.items():
        prefix = key + "="
        idx = next((i for i, ln in enumerate(lines) if ln.startswith(prefix)), None)
        if val is None:
            if idx is not None:
                del lines[idx]
            continue
        body = f'{key}="{val}"'
        if idx is not None:
            ending = lines[idx][len(lines[idx].rstrip("\r\n")):]
            lines[idx] = body + ending
        else:
            if lines and not lines[-1].endswith(("\n", "\r")):
                lines[-1] += eol
                eol_added = True
            lines.append(body + eol)
    return "".join(lines), eol_added


# ============================================================================
# KATALOG MODUL OPTIMASI
# ============================================================================
MODULES = [
    {"id": "gpu_profile", "category": "gpu", "type": "toggle", "admin": False, "restart": False,
     "title": "Profil GPU Adaptif (Game Mode + Matikan Game DVR)",
     "desc": "Mengaktifkan Windows Game Mode dan mematikan perekaman latar Game DVR / Game Bar capture "
             "yang memakai GPU encoder. Aman untuk NVIDIA, AMD, Intel."},
    {"id": "gpu_hags", "category": "gpu", "type": "toggle", "admin": True, "restart": True,
     "title": "Hardware-Accelerated GPU Scheduling",
     "desc": "Penjadwalan VRAM oleh GPU (WDDM 2.7+). Hanya ditawarkan untuk GPU yang mendukung: "
             "NVIDIA GTX 10xx+/RTX, AMD RX 5000+, Intel Arc. Perlu restart PC."},
    {"id": "gpu_pref_emulator", "category": "gpu", "type": "toggle", "admin": False, "restart": False,
     "title": "Emulator ke GPU Performa Tinggi (Semua PC / Laptop)",
     "desc": "Mengunci preferensi grafis Windows (GpuPreference=2 High Performance) untuk HD-Player.exe di semua perangkat: No-GPU/iGPU Intel, AMD Ryzen APU, GTX, maupun RTX."},
    {"id": "ff_smooth_frame", "category": "gpu", "type": "toggle", "admin": True, "restart": False,
     "title": "Free Fire Smooth Frame Pacing & Anti-Stutter (Universal)",
     "desc": "Optimasi anti patah-patah, anti kaku, dan anti delay untuk semua spek (tanpa GPU / iGPU / Ryzen / GTX / RTX): matikan DWM MPO stutter, Fullscreen Optimizations lag, dan latensi UI."},
    {"id": "cpu_anti_stutter", "category": "netos", "type": "toggle", "admin": False, "restart": False,
     "title": "CPU Unpark & Stabilizer Core (Intel & AMD Ryzen)",
     "desc": "Menjaga seluruh core CPU tetap aktif (CPMINCORES=100) agar gameplay Free Fire di emulator tetap mulus tanpa stutter/kaku pada CPU Ryzen, Intel iGPU, GTX, maupun RTX."},
    {"id": "mouse_raw", "category": "input", "type": "toggle", "admin": False, "restart": False,
     "title": "Matikan Mouse Acceleration (Enhance Pointer Precision)",
     "desc": "Gerakan mouse 1:1 tanpa kurva akselerasi. Langsung aktif via SystemParametersInfoW, tanpa restart."},
    {"id": "keyboard_response", "category": "input", "type": "toggle", "admin": False, "restart": False,
     "title": "Respons Keyboard Maksimal (Anti-Delay Ganti Senjata)",
     "desc": "Repeat delay terpendek (0) dan repeat rate tercepat (31). Mengurangi delay saat ganti senjata/crouch. Langsung aktif."},
    {"id": "aim_curve", "category": "input", "type": "toggle", "admin": False, "restart": False,
     "title": "Linear Aim Curve 1:1 (Drag-to-Head Precision)",
     "desc": "Menyetel kurva SmoothMouseX/Y menjadi linear 1:1 dan raw input tanpa distorsi akselerasi tersembunyi Windows."},
    {"id": "reg_input_queue", "category": "input", "type": "toggle", "admin": True, "restart": True,
     "title": "Regedit: Mouse & Keyboard Queue Size (20)",
     "desc": "Memperkecil antrean buffer driver mouclass/kbdclass dari 100 ke 20 agar input tembak & gerak lebih responsif. Perlu restart."},
    {"id": "emu_priority", "category": "emulator", "type": "toggle", "admin": False, "restart": False,
     "title": "Prioritas CPU Emulator: HIGH",
     "desc": "HD-Player.exe dinaikkan ke HIGH (tidak pernah Realtime). Otomatis diterapkan saat emulator terdeteksi."},
    {"id": "emu_highfps", "category": "emulator", "type": "toggle", "admin": False, "restart": False,
     "title": "Emulator High FPS & VSync Off",
     "desc": "bluestacks.conf: enable_high_fps=1, enable_vsync=0, max_fps mengikuti refresh monitor. "
             "File .conf dibackup dulu. Berlaku saat emulator dibuka ulang."},
    {"id": "emu_uncap", "category": "emulator", "type": "toggle", "admin": True, "restart": False,
     "title": "FPS Uncap Engine (Stellary / UncapEngine)",
     "desc": "Melampirkan UncapEngine.dll ke HD-Player.exe (VSync off + frame pacing + boost 2x) "
             "secara langsung tanpa restart emulator."},
    {"id": "emu_mem_trim", "category": "emulator", "type": "action", "admin": False, "restart": False,
     "title": "Stabilkan RAM Emulator (Anti-Stutter)",
     "desc": "Membersihkan working set memori berlebih pada HD-Player.exe saat emulator berjalan agar tidak kaku/stutter."},
    {"id": "emu_cache", "category": "emulator", "type": "action", "admin": False, "restart": False,
     "title": "Bersihkan Cache QML Emulator",
     "desc": "Menghapus cache antarmuka (qmlcache) BlueStacks / MSI App Player. Emulator harus ditutup."},
    {"id": "power_perf", "category": "netos", "type": "toggle", "admin": False, "restart": False,
     "title": "Power Plan Performa Tinggi",
     "desc": "Ultimate Performance (desktop) atau High Performance (laptop). Skema asal dipulihkan saat dimatikan."},
    {"id": "timer_res", "category": "netos", "type": "toggle", "admin": False, "restart": False,
     "title": "Timer Resolution 0.5 ms",
     "desc": "Meminta resolusi timer sistem terhalus selama aplikasi berjalan. Otomatis dilepas saat aplikasi ditutup."},
    {"id": "reg_priority_sep", "category": "netos", "type": "toggle", "admin": True, "restart": True,
     "title": "Regedit: Win32PrioritySeparation (0x26) & PowerThrottling Off",
     "desc": "Mengoptimalkan penjadwalan CPU aplikasi foreground (emulator) dan menonaktifkan Power Throttling. Perlu restart."},
    {"id": "reg_games_sched", "category": "netos", "type": "toggle", "admin": True, "restart": False,
     "title": "Regedit: Multimedia Games GPU & CPU Priority",
     "desc": "Mengatur GPU Priority=8, Priority=6, Scheduling Category=High pada MMCSS Tasks\\Games untuk frame pacing stabil."},
    {"id": "net_throttle", "category": "netos", "type": "toggle", "admin": True, "restart": False,
     "title": "Matikan Network Throttling",
     "desc": "NetworkThrottlingIndex=0xFFFFFFFF dan SystemResponsiveness=10 pada profil multimedia Windows."},
    {"id": "net_nagle", "category": "netos", "type": "toggle", "admin": True, "restart": False,
     "title": "Matikan Algoritma Nagle (TCP NoDelay)",
     "desc": "TcpAckFrequency=1 dan TCPNoDelay=1 pada adapter jaringan yang aktif saja."},
    {"id": "autostart_bg", "category": "netos", "type": "toggle", "admin": False, "restart": False,
     "title": "Auto-Start Latar Belakang (Saat PC/Laptop Menyala)",
     "desc": "Menjalankan daemon optimizer secara otomatis di latar belakang saat Windows dinyalakan ulang / restart (berfungsi untuk semua PC & laptop)."},
    {"id": "temp_clean", "category": "netos", "type": "action", "admin": False, "restart": False,
     "title": "Bersihkan File Temp & Sampah Disk C",
     "desc": "Menghapus file temp (%TEMP%, Windows\\Temp), cache Windows Update, CrashDumps, dan D3DSCache "
             "yang memberatkan Disk C. File yang sedang dipakai dilewati otomatis."},
]
MODULE_INDEX = {m["id"]: m for m in MODULES}
OPTIMIZE_ALL_ORDER = ["gpu_profile", "gpu_hags", "gpu_pref_emulator", "ff_smooth_frame", "mouse_raw", "aim_curve",
                      "keyboard_response", "reg_input_queue", "power_perf", "cpu_anti_stutter", "timer_res",
                      "reg_priority_sep", "reg_games_sched", "net_throttle", "net_nagle",
                      "emu_priority", "emu_highfps", "emu_uncap", "temp_clean"]

LINEAR_MOUSE_X = bytes.fromhex(
    "0000000000000000" "156e000000000000" "0040010000000000" "29dc030000000000" "0000280000000000"
)
LINEAR_MOUSE_Y = bytes.fromhex(
    "0000000000000000" "fd11010000000000" "0024040000000000" "00fc120000000000" "00c0bb0100000000"
)
# Kurva Natural Smooth Damped (peredam jitter mikro untuk kontrol head-only & spray natural)
NATURAL_MOUSE_X = bytes.fromhex(
    "0000000000000000" "c0cc0c0000000000" "8099190000000000" "4066260000000000" "0033330000000000"
)
NATURAL_MOUSE_Y = bytes.fromhex(
    "0000000000000000" "0000380000000000" "0000700000000000" "0000a80000000000" "0000e00000000000"
)

STATIC_REG_TWEAKS = {
    "gpu_profile": [
        ("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled", 1, REG_DWORD),
        ("HKCU", r"Software\Microsoft\GameBar", "AllowAutoGameMode", 1, REG_DWORD),
        ("HKCU", r"System\GameConfigStore", "GameDVR_Enabled", 0, REG_DWORD),
        ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled", 0, REG_DWORD),
    ],
    "gpu_hags": [
        ("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode", 2, REG_DWORD),
    ],
    "ff_smooth_frame": [
        ("HKLM", r"SOFTWARE\Microsoft\Windows\DWM", "OverlayTestMode", 5, REG_DWORD),
        ("HKCU", r"System\GameConfigStore", "GameDVR_FSEBehaviorMode", 2, REG_DWORD),
        ("HKCU", r"System\GameConfigStore", "GameDVR_HonorUserFSEBehaviorMode", 1, REG_DWORD),
        ("HKCU", r"System\GameConfigStore", "GameDVR_DXGIHonorFSEWindowsCompatible", 1, REG_DWORD),
        ("HKCU", r"Control Panel\Desktop", "MenuShowDelay", "0", REG_SZ),
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games",
         "Latency Sensitive", "True", REG_SZ),
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games",
         "Clock Rate", 10000, REG_DWORD),
    ],
    "mouse_raw": [
        ("HKCU", MOUSE_KEY, "MouseSpeed", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "MouseThreshold1", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "MouseThreshold2", "0", REG_SZ),
    ],
    "aim_curve": [
        ("HKCU", MOUSE_KEY, "MouseSpeed", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "MouseThreshold1", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "MouseThreshold2", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "SmoothMouseXCurve", LINEAR_MOUSE_X, REG_BINARY),
        ("HKCU", MOUSE_KEY, "SmoothMouseYCurve", LINEAR_MOUSE_Y, REG_BINARY),
    ],
    "keyboard_response": [
        ("HKCU", KEYBOARD_KEY, "KeyboardDelay", "0", REG_SZ),
        ("HKCU", KEYBOARD_KEY, "KeyboardSpeed", "31", REG_SZ),
    ],
    "reg_input_queue": [
        ("HKLM", r"SYSTEM\CurrentControlSet\Services\mouclass\Parameters", "MouseDataQueueSize", 20, REG_DWORD),
        ("HKLM", r"SYSTEM\CurrentControlSet\Services\kbdclass\Parameters", "KeyboardDataQueueSize", 20, REG_DWORD),
    ],
    "reg_priority_sep": [
        ("HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation", 0x26, REG_DWORD),
        ("HKLM", r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling", "PowerThrottlingOff", 1, REG_DWORD),
    ],
    "reg_games_sched": [
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games",
         "GPU Priority", 8, REG_DWORD),
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games",
         "Priority", 6, REG_DWORD),
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games",
         "Scheduling Category", "High", REG_SZ),
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games",
         "SFIO Priority", "High", REG_SZ),
    ],
    "net_throttle": [
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
         "NetworkThrottlingIndex", 0xFFFFFFFF, REG_DWORD),
        ("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
         "SystemResponsiveness", 10, REG_DWORD),
    ],
    "calibration": [
        ("HKCU", MOUSE_KEY, "MouseSensitivity", "10", REG_SZ),
    ],
}

def _mouse_reg_specs(sens: str):
    """Bangun daftar tuple registry mouse & kurva linear 1:1 untuk preset tweak emulator FF."""
    return [
        ("HKCU", MOUSE_KEY, "MouseSensitivity", str(sens), REG_SZ),
        ("HKCU", MOUSE_KEY, "MouseSpeed", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "MouseThreshold1", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "MouseThreshold2", "0", REG_SZ),
        ("HKCU", MOUSE_KEY, "SmoothMouseXCurve", LINEAR_MOUSE_X, REG_BINARY),
        ("HKCU", MOUSE_KEY, "SmoothMouseYCurve", LINEAR_MOUSE_Y, REG_BINARY),
    ]


def _mk_tweak(tid, group, title, badge, desc, dpi, sx, sy, note, sens):
    return {
        "id": tid,
        "group": group,
        "title": title,
        "badge": badge,
        "desc": desc,
        "saran_dpi": dpi,
        "saran_x": sx,
        "saran_y": sy,
        "saran_catatan": note,
        "specs": _mouse_reg_specs(str(sens)),
        "live_speed": int(sens),
    }


# Daftar Regedit Tweaks khusus Cursor & Setting Mouse yang berpengaruh langsung di Emulator Free Fire
MOUSE_REGEDIT_TWEAKS = [
    # 1. TIER S+ TWEAKS LEGENDARIS
    _mk_tweak("mouse_reg_16458", "tier_s", "16458 — Sang Raja Tweak (Ultra-Smooth All-Rounder)", "16458 .REG",
              "Tarikan awal super enteng, anti-stuck di kaki, geser horizontal licin. Cocok untuk semua senjata (SG2, SMG, AR, Sniper).",
              "400 - 1000 DPI", "1.55 - 1.75", "2.10 - 2.35", "Paling stabil & teruji untuk semua senjata.", 10),
    _mk_tweak("mouse_reg_21058", "tier_s", "21058 — Laser Precision (Zero Jitter / No-Recoil)", "21058 .REG",
              "Meredam getaran tangan mikro; crosshair stabil mengunci di kepala. Ideal untuk One-Tap Shotgun (M1887, SPAS12) & Pistol (DE, Woodpecker).",
              "800 - 1600 DPI", "1.15 - 1.35", "1.80 - 2.05", "Zero jitter untuk one-tap presisi jarak menengah-jauh.", 10),
    _mk_tweak("mouse_reg_21066", "tier_s", "21066 — Vertical Glide (Sumbu Y Seringan Tisu)", "21066 .REG",
              "Membawa stabilitas 21058 dengan sumbu vertikal (Y) yang jauh lebih enteng. Mantap untuk Shotgun & SMG jarak dekat.",
              "800 - 1200 DPI", "1.30 - 1.50", "2.35 - 2.65", "Tarikan vertikal ringan untuk drag cepat jarak dekat.", 12),
    _mk_tweak("mouse_reg_16450", "tier_s", "16450 — Pure Raw Input (Ultra-Fast Response 0ms)", "16450 .REG",
              "Tanpa peredam/damping emulator dengan respon mouse 100% instan 0ms & kurva linear 1:1.",
              "400 - 800 DPI", "1.65 - 1.90", "2.25 - 2.55", "Cocok untuk pemain low DPI mouse (400-800 DPI).", 12),

    # 2. TWEAKS KOMPETITIF PRO BRAZIL & LONG TWEAKS
    _mk_tweak("mouse_reg_8016458", "brazil", "8016458 — Long Tweak Legendaris Pro Brazil", "8016458 .REG",
              "Hook input prioritas tinggi berbasis 16458 dengan sensasi lengket kepala ('Grudar na Cabeca').",
              "600 - 1000 DPI", "1.50 - 1.70", "2.15 - 2.40", "Standar turnamen Brazil all-rounder.", 10),
    _mk_tweak("mouse_reg_8021058", "brazil", "8021058 — Laser Aim Long Tweak", "8021058 .REG",
              "Akurasi one-tap jarak jauh tanpa recoil berlebih dan kurva raw 1:1 terkunci.",
              "800 - 1200 DPI", "1.15 - 1.35", "1.85 - 2.05", "Cocok untuk AR/Marksman/Woodpecker/DE.", 10),
    _mk_tweak("mouse_reg_102421058", "brazil", "102421058 — Combo Anti-Stuck Analog + Laser Aim", "102421058 .REG",
              "Kombinasi fix analog (1024) + akurasi Laser Aim (21058) agar gerakan & aim mulus bersamaan.",
              "800 - 1200 DPI", "1.20 - 1.40", "1.90 - 2.15", "Mengurangi bug analog tersangkut saat strafe + tembak.", 10),
    _mk_tweak("mouse_reg_102421066", "brazil", "102421066 — Combo Anti-Stuck Analog + Sumbu Y Glide", "102421066 .REG",
              "Kombinasi fix analog (1024) + sumbu Y enteng (21066) untuk rush SMG/Shotgun agresif.",
              "800 - 1000 DPI", "1.35 - 1.55", "2.30 - 2.60", "Lincah untuk duel jarak dekat & gloo wall cepat.", 12),
    _mk_tweak("mouse_reg_808016450", "brazil", "808016450 — Extreme Raw Bypass", "808016450 .REG",
              "Menghilangkan interpolasi frame gerakan dengan input raw langsung untuk respon flick seketika.",
              "400 - 800 DPI", "1.70 - 1.95", "2.30 - 2.60", "Direkomendasikan untuk mouse low-mid DPI.", 12),
    _mk_tweak("mouse_reg_800021066", "brazil", "800021066 — Standar Turnamen Brazil Flick & Rotasi", "800021066 .REG",
              "Preset turnamen Brazil untuk rotasi kamera cepat dan flick headshot konsisten.",
              "800 - 1200 DPI", "1.40 - 1.60", "2.25 - 2.50", "Stabil untuk custom room / turnamen squad.", 11),

    # 3. TWEAKS KHUSUS ANTI-GETAR & HEAVY RECOIL CONTROL
    _mk_tweak("mouse_reg_88088", "antijitter", "88088 — Anti-Getar Crosshair Ekstrem (DPI > 1200)", "88088 .REG",
              "Meredam getaran crosshair ekstrem pada mouse ber-DPI tinggi agar bidikan tetap mengunci kepala.",
              "1200 - 2400 DPI", "0.85 - 1.10", "1.40 - 1.70", "Wajib dicoba jika memakai mouse DPI > 1200.", 8),
    _mk_tweak("mouse_reg_88066", "antijitter", "88066 — Heavy Drag (Anti Tembus Awan)", "88066 .REG",
              "Mencegah peluru lewat atas kepala / tembus awan saat panik drag di jarak dekat maupun menengah.",
              "800 - 1600 DPI", "1.10 - 1.30", "1.75 - 1.95", "Menjaga tarikan vertikal tetap terkontrol di area head.", 9),
    _mk_tweak("mouse_reg_88258", "antijitter", "88258 — Neck-Head Lock", "88258 .REG",
              "Mengunci tarikan pas di batas leher dan kepala sehingga peluru mudah naik tepat ke hitbox head.",
              "800 - 1200 DPI", "1.20 - 1.40", "1.85 - 2.10", "Sangat efektif untuk senjata AR burst/tap.", 9),
    _mk_tweak("mouse_reg_12345", "antijitter", "12345 — Penyeimbang Manual Sumbu Y", "12345 .REG",
              "Menyeimbangkan rasio sumbu Y secara halus agar crosshair tidak liar ke kiri/kanan saat drag.",
              "800 - 1200 DPI", "1.25 - 1.45", "1.90 - 2.15", "Cocok untuk kalibrasi manual bila Y terasa terlalu liar.", 10),

    # 4. TWEAKS REFLEK CEPAT & SEMPROTAN PELURU SMG (MENA / ARAB STYLE)
    _mk_tweak("mouse_reg_21010", "mena", "21010 — Reflek 360° Cepat (MENA Style)", "21010 .REG",
              "Paling gacor untuk pergerakan reflek 360 derajat cepat, freestyle, dan switch posisi instan.",
              "800 - 1200 DPI", "1.60 - 1.85", "2.40 - 2.75", "Unggul untuk gameplay cepat ala MENA/Arab.", 13),
    _mk_tweak("mouse_reg_21074", "mena", "21074 — SMG Spray Head Control (MP40 / UMP)", "21074 .REG",
              "Recoil control semprotan MP40 / UMP agar sebaran peluru rapat mengarah ke kepala.",
              "800 - 1000 DPI", "1.35 - 1.55", "2.15 - 2.40", "Optimal untuk spray jarak dekat dengan SMG.", 11),
    _mk_tweak("mouse_reg_24114", "mena", "24114 — Anti-Shake Flick Kamera Cepat", "24114 .REG",
              "Menghilangkan guncangan kamera saat melakukan flick cepat di emulator.",
              "800 - 1200 DPI", "1.30 - 1.50", "2.05 - 2.30", "Alternatif pasangan 71098 untuk kamera stabil.", 10),
    _mk_tweak("mouse_reg_71098", "mena", "71098 — Smooth Flick Camera Lock", "71098 .REG",
              "Menstabilkan pandangan kamera setelah flick ekstrem agar tidak goyang atau jitter.",
              "800 - 1200 DPI", "1.25 - 1.45", "2.00 - 2.25", "Cocok untuk Shotgun/Sniper flick cepat.", 10),
    _mk_tweak("mouse_reg_1024", "mena", "1024 / 102410 — Fix Analog / Joystick Macet", "1024 .REG",
              "Memperbaiki tombol analog/joystick yang sering macet di tengah layar saat kombinasi gerak & tembak.",
              "600 - 1200 DPI", "1.40 - 1.65", "2.10 - 2.40", "Gunakan jika analog sering stuck di tengah match.", 10),
]

GPU_VENDOR_IDS = {"10DE": "NVIDIA", "1002": "AMD", "1022": "AMD", "8086": "INTEL"}
GPU_VIRTUAL_HINTS = ("microsoft basic", "remote display", "remote desktop", "virtual", "parsec", "citrix",
                     "vmware", "virtualbox", "hyper-v", "spacedesk", "displaylink", "indirect", "dummy",
                     "iddcx", "meta ", "oray", "sunshine", "gamesir")


# ============================================================================
# API UTAMA (diekspos ke JavaScript via pywebview)
# Catatan: atribut ber-prefix "_" tidak diekspos oleh pywebview.
# ============================================================================
class Ihsannx1API:
    def __init__(self, backup_dir: str | None = None, emulator_conf_paths=None,
                 log_to_file: bool = True, start_monitor: bool = True, require_license: bool = True):
        self._lock = threading.RLock()
        self._log_lock = threading.Lock()
        self._hw_lock = threading.Lock()
        self._mon_lock = threading.RLock()
        self._lic_lock = threading.RLock()
        self._logs: list = []
        self._hw: dict = {}
        self._power_cache = (0.0, "", "")
        self._diskless_cache = None
        self._require_license_flag = bool(require_license)
        self._licensed = not self._require_license_flag
        self._license_meta: dict = {}
        self._hwid_cache: str | None = None
        self._backup_dir = os.path.abspath(backup_dir or DEFAULT_BACKUP_DIR)
        self._backup_file = os.path.join(self._backup_dir, "restore_point.json")
        self._emu_backup_dir = os.path.join(self._backup_dir, "emulator")
        self._history_dir = os.path.join(self._backup_dir, "history")
        self._state_file = os.path.join(self._backup_dir, "app_state.json")
        self._conf_override = list(emulator_conf_paths) if emulator_conf_paths is not None else None
        self._log_file = os.path.join(LOG_DIR, "ihsannx1.log") if log_to_file else None
        self._window = None
        self._stop = threading.Event()
        self._timer_held = False
        self._timer_units = 0
        self._boost_attempted: set = set()
        self._emu_proc_cache: dict = {}
        self._monitor = {"cpu": 0.0, "per_core": [], "ping_ms": None, "ping_host": "", "ping_ok": False,
                         "emulator": self._empty_emulator(), "emu_ts": 0.0}
        self._is_admin = Native.is_admin()
        try:
            os.makedirs(self._backup_dir, exist_ok=True)
        except OSError as e:
            self.add_log("Error", f"Folder backup tidak bisa dibuat ({e}). Tweak akan diblokir demi keamanan.", "error")
        self._state = self._load_state()
        self._drag = AutoDragEngine(lambda: self._get_emu_pids(), is_allowed_fn=lambda: bool(self._licensed))
        dc = self._state.get("auto_drag") or {}
        sc = self._state.get("shot_stabilizer") or {}
        nr = self._state.get("no_recoil") or {}
        self._drag.configure(
            enabled=bool(dc.get("enabled", False)),
            hotkey_vk=dc.get("hotkey_vk", 0x77),
            hotkey_name=dc.get("hotkey_name", "F8"),
            drag_px=dc.get("drag_px", 6),
            interval_ms=dc.get("interval_ms", 14),
            only_emulator=dc.get("only_emulator", True),
            drag_mode=dc.get("drag_mode", "instant"),
            stabilize_enabled=bool(sc.get("stabilize_enabled", False)),
            stabilize_level=sc.get("stabilize_level", 6),
            head_lock_mode=sc.get("head_lock_mode", "precision"),
            max_drag_cap=sc.get("max_drag_cap", 120),
            stabilize_hotkey_vk=sc.get("stabilize_hotkey_vk", 0x78),
            stabilize_hotkey_name=sc.get("stabilize_hotkey_name", "F9"),
            no_recoil_enabled=bool(nr.get("enabled", False)),
            no_recoil_strength=nr.get("strength", 7),
            no_recoil_focus=nr.get("focus_mode", "head_only"),
            no_recoil_cap=nr.get("head_cap", 110),
            no_recoil_hotkey_vk=nr.get("hotkey_vk", 0x79),
            no_recoil_hotkey_name=nr.get("hotkey_name", "F10"),
            on_toggle=self._on_drag_hotkey_toggle,
            on_stab_toggle=self._on_stab_hotkey_toggle,
            on_nr_toggle=self._on_nr_hotkey_toggle,
        )
        try:
            Native.set_dpi_awareness()
        except Exception:  # noqa: BLE001
            pass
        try:
            psutil.cpu_percent(None)
            psutil.cpu_percent(None, percpu=True)
        except Exception:  # noqa: BLE001
            pass
        self.add_log("Sistem", f"{APP_NAME} v{APP_VERSION} dimulai. Hak akses: "
                               f"{'ADMINISTRATOR' if self._is_admin else 'STANDAR (modul HKLM dibatasi)'}",
                     "ok" if self._is_admin else "warn")
        if start_monitor:
            threading.Thread(target=self._monitor_loop, name="ihx-monitor", daemon=True).start()
            threading.Thread(target=self._ping_loop, name="ihx-ping", daemon=True).start()

    # ------------------------------------------------------------------ LICENSE SEAT (HWID LOCK)
    def _license_guard(self):
        if self._require_license_flag and not self._licensed:
            return {"status": "error", "code": "license_required", "locked": True,
                    "message": "Aplikasi terkunci. Silakan login menggunakan License Key yang valid terlebih dahulu."}
        return None

    def _license_file_path(self) -> str:
        local_app = os.environ.get("LOCALAPPDATA") or ""
        if local_app:
            d = os.path.join(local_app, "IHSANNX1")
            try:
                os.makedirs(d, exist_ok=True)
                return os.path.join(d, "license.json")
            except OSError:
                pass
        return os.path.join(self._backup_dir, "license.json")

    def _get_hwid(self) -> str:
        """Menghasilkan Device ID (HWID) unik & konsisten dari kombinasi MachineGuid, Motherboard/BIOS, CPU, dan Serial Volume."""
        if self._hwid_cache:
            return self._hwid_cache
        parts = []
        if IS_WINDOWS and winreg is not None:
            parts.append(str(reg_value("HKLM", r"SOFTWARE\Microsoft\Cryptography", "MachineGuid", "") or ""))
            parts.append(str(reg_value("HKLM", r"SYSTEM\CurrentControlSet\Control\IDConfigDB\Hardware Profiles\0001", "HwProfileGuid", "") or ""))
            parts.append(str(reg_value("HKLM", r"HARDWARE\DESCRIPTION\System\BIOS", "BaseBoardManufacturer", "") or ""))
            parts.append(str(reg_value("HKLM", r"HARDWARE\DESCRIPTION\System\BIOS", "BaseBoardProduct", "") or ""))
            parts.append(str(reg_value("HKLM", r"HARDWARE\DESCRIPTION\System\BIOS", "SystemProductName", "") or ""))
            parts.append(str(reg_value("HKLM", r"HARDWARE\DESCRIPTION\System\BIOS", "BIOSVendor", "") or ""))
            parts.append(str(reg_value("HKLM", r"HARDWARE\DESCRIPTION\System\CentralProcessor\0", "ProcessorNameString", "") or ""))
            try:
                k32 = ctypes.WinDLL("kernel32", use_last_error=True)
                k32.GetVolumeInformationW.argtypes = [
                    ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32,
                    ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32),
                    ctypes.POINTER(ctypes.c_uint32), ctypes.c_wchar_p, ctypes.c_uint32,
                ]
                k32.GetVolumeInformationW.restype = ctypes.c_int
                vol_serial = ctypes.c_uint32(0)
                sys_drive = (os.environ.get("SystemDrive", "C:") + "\\")
                if k32.GetVolumeInformationW(sys_drive, None, 0, ctypes.byref(vol_serial), None, None, None, 0):
                    parts.append(f"VOL:{vol_serial.value:08X}")
            except Exception:  # noqa: BLE001
                pass
        if not any(parts):
            parts.append(platform.node() or "UNKNOWN-HOST")
            parts.append(platform.machine() or "x64")
        raw = "|".join(p.strip().upper() for p in parts if p and p.strip())
        digest = hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest().upper()
        self._hwid_cache = f"IHX-{digest[:32]}"
        return self._hwid_cache

    @staticmethod
    def _mask_license_key(key: str) -> str:
        k = (key or "").strip()
        if len(k) <= 8:
            return "*" * len(k)
        return f"{k[:4]}...{k[-4:]}"

    def _read_saved_license(self) -> str:
        for path in (self._license_file_path(), os.path.join(self._backup_dir, "license.json")):
            try:
                if os.path.isfile(path):
                    with open(path, "r", encoding="utf-8") as f:
                        d = json.load(f)
                    if isinstance(d, dict) and isinstance(d.get("license_key"), str) and d["license_key"].strip():
                        return d["license_key"].strip()
            except (OSError, ValueError):
                continue
        return ""

    def _write_saved_license(self, license_key: str, meta: dict | None = None) -> None:
        payload = {
            "license_key": license_key.strip(),
            "device_id": self._get_hwid(),
            "saved_at": _now_iso(),
            "plan": (meta or {}).get("plan", ""),
        }
        p = self._license_file_path()
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, indent=2)
            os.replace(tmp, p)
        except OSError:
            pass

    def _clear_saved_license(self) -> None:
        for path in (self._license_file_path(), os.path.join(self._backup_dir, "license.json")):
            try:
                if os.path.isfile(path):
                    os.remove(path)
            except OSError:
                pass

    @staticmethod
    def _licenseseat_request(action: str, license_key: str, device_id: str, extra_body: dict | None = None):
        """Kirim POST request ke API LicenseSeat. Mengembalikan (http_status, parsed_json, error_kind)."""
        safe_key = urllib.parse.quote(license_key.strip(), safe="")
        url = f"{LICENSESEAT_API_BASE}/products/{LICENSESEAT_PRODUCT_SLUG}/licenses/{safe_key}/{action}"
        body = {"device_id": device_id}
        if extra_body:
            body.update(extra_body)
        data_bytes = json.dumps(body).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {LICENSESEAT_API_KEY}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": f"{APP_NAME}/{APP_VERSION}",
        }
        req = urllib.request.Request(url, data=data_bytes, headers=headers, method="POST")
        ctx = ssl.create_default_context()
        try:
            with urllib.request.urlopen(req, timeout=12, context=ctx) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, (json.loads(raw) if raw.strip() else {}), None
        except urllib.error.HTTPError as e:
            try:
                raw = e.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw.strip() else {}
            except Exception:  # noqa: BLE001
                parsed = {}
            return int(e.code), parsed, "http_error"
        except (urllib.error.URLError, socket.timeout, TimeoutError, OSError):
            return 0, {}, "offline"
        except Exception as e:  # noqa: BLE001
            return 0, {"error": {"code": "client_error", "message": str(e)}}, "offline"

    @staticmethod
    def _extract_lic_error(parsed: dict):
        if not isinstance(parsed, dict):
            return "", ""
        err = parsed.get("error")
        if isinstance(err, dict):
            return str(err.get("code") or "").lower(), str(err.get("message") or "")
        code = str(parsed.get("code") or parsed.get("reason") or "").lower()
        msg = str(parsed.get("message") or parsed.get("error") or "")
        return code, msg

    @staticmethod
    def _map_license_error(http_status: int, parsed: dict, err_kind: str | None) -> tuple[str, str]:
        """Memetakan error LicenseSeat ke pesan Bahasa Indonesia yang jelas."""
        if err_kind == "offline" or http_status == 0:
            return "offline", "Gagal terhubung ke server. Pastikan koneksi internet aktif."
        code, raw_msg = Ihsannx1API._extract_lic_error(parsed)
        low_msg = (raw_msg or "").lower()
        combined = f"{code} {low_msg}"

        if any(k in combined for k in (
            "seat_limit", "seat limit", "max_activation", "device_limit", "activation_limit",
            "limit_reached", "limit_exceeded", "another device", "maximum number", "no seats", "seats_exhausted"
        )):
            return "seat_limit", "Lisensi sudah terikat di perangkat lain. Hubungi admin untuk reset perangkat."

        if any(k in combined for k in (
            "revoked", "expired", "suspended", "blocked", "disabled", "inactive", "banned", "canceled", "cancelled"
        )):
            return "revoked_or_expired", "Lisensi sudah tidak aktif atau diblokir."

        if any(k in combined for k in ("device_not_activated", "activation_not_found", "not_activated", "deactivated")):
            return "device_not_activated", "Perangkat belum teraktivasi atau HWID telah di-reset oleh admin. Silakan aktivasi ulang License Key."

        if http_status == 404 or any(k in combined for k in ("not_found", "invalid_license", "invalid_key", "license_not_found")):
            return "invalid_key", "License Key tidak valid."

        if http_status in (401, 403):
            return "unauthorized", "Lisensi sudah tidak aktif atau diblokir."

        return (code or "error"), (raw_msg or f"Validasi lisensi gagal (HTTP {http_status}).")

    def get_license_status(self):
        with self._lic_lock:
            saved = self._read_saved_license()
            return {
                "status": "ok",
                "licensed": bool(self._licensed),
                "required": bool(self._require_license_flag),
                "hwid": self._get_hwid(),
                "has_saved_key": bool(saved),
                "saved_key_masked": self._mask_license_key(saved) if saved else "",
                "meta": dict(self._license_meta),
            }

    def validate_saved_license(self):
        """Wajib dipanggil setiap startup untuk memvalidasi online License Key tersimpan + HWID."""
        with self._lic_lock:
            hwid = self._get_hwid()
            if not self._require_license_flag:
                self._licensed = True
                return {"status": "ok", "licensed": True, "hwid": hwid, "message": "Mode uji lokal."}
            saved = self._read_saved_license()
            if not saved:
                self._licensed = False
                return {
                    "status": "locked",
                    "licensed": False,
                    "has_saved_key": False,
                    "hwid": hwid,
                    "code": "no_license",
                    "message": "Silakan masukkan License Key untuk mengaktifkan aplikasi.",
                }
            code_http, data, err_kind = self._licenseseat_request("validate", saved, hwid)
            is_valid = (
                err_kind is None
                and 200 <= code_http < 300
                and isinstance(data, dict)
                and (data.get("valid") is True or str(data.get("status") or "").lower() == "active")
            )
            if is_valid:
                lic_obj = data.get("license") if isinstance(data.get("license"), dict) else {}
                lic_status = str(lic_obj.get("status") or data.get("status") or "active").lower()
                if lic_status in ("revoked", "expired", "suspended", "blocked", "inactive"):
                    self._licensed = False
                    return {
                        "status": "locked", "licensed": False, "has_saved_key": True,
                        "saved_key_masked": self._mask_license_key(saved), "hwid": hwid,
                        "code": "revoked_or_expired", "message": "Lisensi sudah tidak aktif atau diblokir.",
                    }
                self._licensed = True
                self._license_meta = {
                    "key_masked": self._mask_license_key(saved),
                    "plan": str(lic_obj.get("plan_key") or lic_obj.get("mode") or "Pro"),
                    "status": lic_status,
                    "validated_at": _now_iso(),
                }
                self.add_log("Lisensi", f"Validasi online berhasil ({self._license_meta['key_masked']}).", "ok")
                return {
                    "status": "ok",
                    "licensed": True,
                    "has_saved_key": True,
                    "saved_key_masked": self._mask_license_key(saved),
                    "hwid": hwid,
                    "meta": dict(self._license_meta),
                    "message": "Lisensi valid dan aktif.",
                }

            self._licensed = False
            err_code, msg = self._map_license_error(code_http, data, err_kind)
            self.add_log("Lisensi", f"Validasi gagal ({err_code}): {msg}", "warn")
            return {
                "status": "locked",
                "licensed": False,
                "has_saved_key": True,
                "saved_key_masked": self._mask_license_key(saved),
                "hwid": hwid,
                "code": err_code,
                "message": msg,
            }

    def activate_license(self, license_key):
        """Aktivasi License Key baru ke server LicenseSeat dengan HWID perangkat ini."""
        with self._lic_lock:
            key = str(license_key or "").strip()
            hwid = self._get_hwid()
            if not key or len(key) < 4:
                return {"status": "error", "licensed": False, "hwid": hwid, "code": "empty",
                        "message": "Masukkan License Key terlebih dahulu."}
            code_http, data, err_kind = self._licenseseat_request(
                "activate", key, hwid,
                extra_body={"device_name": platform.node() or "Windows-PC"}
            )
            if err_kind is None and 200 <= code_http < 300:
                lic_obj = data.get("license") if isinstance(data.get("license"), dict) else {}
                meta = {
                    "key_masked": self._mask_license_key(key),
                    "plan": str(lic_obj.get("plan_key") or lic_obj.get("mode") or "Pro"),
                    "status": str(lic_obj.get("status") or "active"),
                    "validated_at": _now_iso(),
                }
                self._write_saved_license(key, meta)
                self._licensed = True
                self._license_meta = meta
                self.add_log("Lisensi", f"Aktivasi berhasil ({meta['key_masked']}).", "ok")
                return {
                    "status": "ok", "licensed": True, "hwid": hwid, "meta": meta,
                    "message": "Aktivasi berhasil! Selamat datang di IHSANNX1XVELZZXD.",
                }

            # Jika perangkat ini ternyata sudah pernah teraktivasi dengan key yang sama -> verifikasi lewat /validate
            raw_code, raw_msg = self._extract_lic_error(data)
            if err_kind != "offline" and any(k in f"{raw_code} {raw_msg.lower()}" for k in ("already_activated", "already active", "duplicate")):
                v_http, v_data, v_err = self._licenseseat_request("validate", key, hwid)
                if v_err is None and 200 <= v_http < 300 and isinstance(v_data, dict) and v_data.get("valid") is True:
                    lic_obj = v_data.get("license") if isinstance(v_data.get("license"), dict) else {}
                    meta = {
                        "key_masked": self._mask_license_key(key),
                        "plan": str(lic_obj.get("plan_key") or lic_obj.get("mode") or "Pro"),
                        "status": str(lic_obj.get("status") or "active"),
                        "validated_at": _now_iso(),
                    }
                    self._write_saved_license(key, meta)
                    self._licensed = True
                    self._license_meta = meta
                    self.add_log("Lisensi", f"Login berhasil pada perangkat terikat ({meta['key_masked']}).", "ok")
                    return {
                        "status": "ok", "licensed": True, "hwid": hwid, "meta": meta,
                        "message": "Login berhasil! Perangkat terverifikasi.",
                    }

            self._licensed = False
            err_code, msg = self._map_license_error(code_http, data, err_kind)
            self.add_log("Lisensi", f"Aktivasi ditolak ({err_code}): {msg}", "error")
            return {
                "status": "error", "licensed": False, "hwid": hwid, "code": err_code, "message": msg,
            }

    def logout_license(self):
        with self._lic_lock:
            self._clear_saved_license()
            self._licensed = not self._require_license_flag
            self._license_meta = {}
            self.add_log("Lisensi", "Sesi lisensi lokal dihapus. Aplikasi dikunci kembali.", "info")
            return {"status": "ok", "licensed": self._licensed, "message": "Berhasil keluar. Silakan masukkan License Key baru."}

    # ------------------------------------------------------------------ LOG
    def add_log(self, category, message, level="info"):
        entry = {"time": datetime.datetime.now().strftime("%H:%M:%S"), "category": str(category),
                 "message": str(message), "level": level if level in ("info", "ok", "warn", "error") else "info"}
        with self._log_lock:
            self._logs.insert(0, entry)
            del self._logs[200:]
        if self._log_file:
            try:
                os.makedirs(os.path.dirname(self._log_file), exist_ok=True)
                with open(self._log_file, "a", encoding="utf-8") as f:
                    f.write(f"{datetime.date.today()} {entry['time']} [{entry['level'].upper()}] "
                            f"[{entry['category']}] {entry['message']}\n")
            except OSError:
                pass
        return entry

    def get_logs(self, limit=200):
        with self._log_lock:
            return list(self._logs[: max(1, min(200, int(limit or 200)))])

    # ------------------------------------------------------------------ STATE
    def _load_state(self) -> dict:
        try:
            if os.path.isfile(self._state_file):
                with open(self._state_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict):
                    return data
        except (OSError, ValueError) as e:
            self.add_log("Peringatan", f"app_state.json tidak terbaca, memakai default ({e})", "warn")
        return {"emu_priority": False, "enabled_modules": {}, "unhook_on_close": True, "kill_emu_on_close": False}

    def _save_state(self):
        try:
            os.makedirs(self._backup_dir, exist_ok=True)
            tmp = self._state_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._state, f, indent=2)
            os.replace(tmp, self._state_file)
        except OSError as e:
            self.add_log("Peringatan", f"Status modul gagal disimpan: {e}", "warn")

    # ================================================================ HARDWARE
    def _hw_get(self, key, fn):
        with self._hw_lock:
            if key not in self._hw:
                self._hw[key] = fn()
            return self._hw[key]

    def _detect_cpu(self) -> dict:
        name = ""
        try:
            name = str(reg_value("HKLM", r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
                                 "ProcessorNameString", "") or "").strip()
        except Exception:  # noqa: BLE001
            pass
        if not name:
            name = platform.processor() or "Unknown CPU"
        cores = threads = 0
        freq = 0.0
        try:
            cores = psutil.cpu_count(logical=False) or 0
            threads = psutil.cpu_count(logical=True) or 0
            f = psutil.cpu_freq()
            freq = float(f.max or f.current) if f else 0.0
        except Exception:  # noqa: BLE001
            pass
        threads = threads or os.cpu_count() or 1
        return {"name": re.sub(r"\s+", " ", name), "cores": cores or threads, "threads": threads,
                "max_mhz": round(freq)}

    def _detect_ram(self) -> dict:
        try:
            vm = psutil.virtual_memory()
            return {"total_gb": round(vm.total / 1024 ** 3, 1), "total_bytes": int(vm.total)}
        except Exception:  # noqa: BLE001
            return {"total_gb": 0.0, "total_bytes": 0}

    @staticmethod
    def _classify_gpu(name: str, pnp: str = "", compat: str = "") -> dict:
        up = (name or "").upper()
        vendor = "GENERIC"
        m = re.search(r"VEN_([0-9A-F]{4})", (pnp or "").upper())
        if m and m.group(1) in GPU_VENDOR_IDS:
            vendor = GPU_VENDOR_IDS[m.group(1)]
        elif "NVIDIA" in up or "GEFORCE" in up or "QUADRO" in up or re.search(r"\bRTX\b|\bGTX\b", up):
            vendor = "NVIDIA"
        elif "AMD" in up or "RADEON" in up or "ATI " in up or "ADVANCED MICRO" in (compat or "").upper():
            vendor = "AMD"
        elif "INTEL" in up or "INTEL" in (compat or "").upper():
            vendor = "INTEL"
        low = (name or "").lower()
        virtual = any(h in low for h in GPU_VIRTUAL_HINTS) or (vendor == "GENERIC")
        if vendor == "NVIDIA":
            discrete = True
        elif vendor == "AMD":
            integrated = bool(re.search(r"radeon(\(tm\))?\s*(\d{3,4}m\s*)?graphics$", low)
                              or re.search(r"vega\s*\d+\s*graphics", low) or "radeon graphics" in low)
            discrete = not integrated
        elif vendor == "INTEL":
            # "Intel Arc A770 / B580" = diskrit; "Intel Arc Graphics" (Core Ultra) & UHD/Iris = terintegrasi
            discrete = bool(re.search(r"\barc\s*(\(tm\))?\s*(pro\s*)?[ab]\d{2,3}", low))
        else:
            discrete = False
        # Dukungan HAGS - konservatif, hanya generasi yang dipastikan mendukung WDDM 2.7 HW scheduling
        if vendor == "NVIDIA":
            hags = not re.search(r"\b(GT|GTX)\s?[4-9]\d{2}M?\b|\bNVS\b|GEFORCE\s\d{3}M?\b", up)
        elif vendor == "AMD":
            hags = discrete and bool(re.search(r"RX\s?(5|6|7|9)\d{3}|RADEON PRO W(6|7)\d{3}", up))
        elif vendor == "INTEL":
            hags = discrete
        else:
            hags = False
        score = (0 if virtual else 100) + (50 if discrete else 0) + {"NVIDIA": 3, "AMD": 2, "INTEL": 1}.get(vendor, 0)
        return {"vendor": vendor, "discrete": bool(discrete), "virtual": bool(virtual), "hags_capable": bool(hags),
                "score": score}

    def _gpu_from_cim(self):
        ps = ("[Console]::OutputEncoding=[System.Text.Encoding]::UTF8;"
              "Get-CimInstance -ClassName Win32_VideoController | "
              "Select-Object Name,AdapterCompatibility,PNPDeviceID,DriverVersion,AdapterRAM | ConvertTo-Json -Compress")
        ok, out, err = run_cmd(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                               timeout=8, encoding="utf-8")
        if not ok or not out.strip():
            raise RuntimeError(err.strip() or "PowerShell/CIM tidak mengembalikan data")
        data = json.loads(out.strip().lstrip("\ufeff"))
        if isinstance(data, dict):
            data = [data]
        return [{"name": str(d.get("Name") or "").strip(), "pnp": str(d.get("PNPDeviceID") or ""),
                 "compat": str(d.get("AdapterCompatibility") or ""), "driver": str(d.get("DriverVersion") or ""),
                 "vram": d.get("AdapterRAM")} for d in data if d and d.get("Name")]

    def _gpu_from_wmic(self):
        ok, out, err = run_cmd(["wmic", "path", "win32_VideoController", "get",
                                "Name,PNPDeviceID,AdapterCompatibility,DriverVersion", "/format:csv"], timeout=15)
        if not ok or not out.strip():
            raise RuntimeError(err.strip() or "wmic tidak tersedia")
        rows = [ln for ln in out.splitlines() if ln.strip()]
        reader = csv.DictReader(io.StringIO("\n".join(rows)))
        return [{"name": (r.get("Name") or "").strip(), "pnp": r.get("PNPDeviceID") or "",
                 "compat": r.get("AdapterCompatibility") or "", "driver": r.get("DriverVersion") or "", "vram": None}
                for r in reader if (r.get("Name") or "").strip()]

    def _gpu_from_registry(self):
        found = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DISPLAY_CLASS_KEY, 0, winreg.KEY_READ | _WOW64) as cls:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(cls, i)
                except OSError:
                    break
                i += 1
                if not re.fullmatch(r"\d{4}", sub):
                    continue
                try:
                    with winreg.OpenKey(cls, sub) as k:
                        def q(n):
                            try:
                                return str(winreg.QueryValueEx(k, n)[0])
                            except OSError:
                                return ""
                        desc = q("DriverDesc")
                        if desc:
                            found.append({"name": desc.strip(), "pnp": q("MatchingDeviceId"),
                                          "compat": q("ProviderName"), "driver": q("DriverVersion"), "vram": None})
                except OSError:
                    continue
        if not found:
            raise RuntimeError("tidak ada adapter di registry")
        return found

    def _detect_gpu(self) -> dict:
        adapters, source, errors = [], "fallback", []
        for src, fn in (("CIM/PowerShell", self._gpu_from_cim), ("WMIC", self._gpu_from_wmic),
                        ("Registry", self._gpu_from_registry)):
            try:
                adapters = fn()
                if adapters:
                    source = src
                    break
            except Exception as e:  # noqa: BLE001
                errors.append(f"{src}: {str(e)[:120]}")
        if not adapters:
            self.add_log("GPU", "Deteksi WMI/PowerShell/Registry gagal - profil GENERIC aman diterapkan.", "warn")
            return {"name": "Standard Windows GPU", "vendor": "GENERIC", "discrete": False, "virtual": False,
                    "hags_capable": False, "hybrid": False, "driver": "", "adapters": [], "source": "fallback",
                    "physical_count": 0, "errors": errors}
        seen, enriched = set(), []
        for a in adapters:
            key = (a["name"].lower(), a["pnp"].upper()[:30])
            if key in seen:
                continue
            seen.add(key)
            enriched.append({**a, **self._classify_gpu(a["name"], a["pnp"], a["compat"])})
        enriched.sort(key=lambda x: x["score"], reverse=True)
        physical = [a for a in enriched if not a["virtual"]]
        primary = enriched[0]
        hybrid = len(physical) >= 2 and any(a["discrete"] for a in physical) and any(not a["discrete"] for a in physical)
        return {"name": primary["name"], "vendor": primary["vendor"], "discrete": primary["discrete"],
                "virtual": primary["virtual"], "hags_capable": primary["hags_capable"], "hybrid": hybrid,
                "driver": primary.get("driver", ""), "source": source, "physical_count": len(physical),
                "adapters": [{"name": a["name"], "vendor": a["vendor"], "discrete": a["discrete"],
                              "virtual": a["virtual"]} for a in enriched], "errors": errors}

    def _detect_display(self) -> dict:
        try:
            info = Native.display_info()
        except Exception as e:  # noqa: BLE001
            self.add_log("Layar", f"Deteksi resolusi gagal ({e}); memakai 1920x1080.", "warn")
            info = {"width": 1920, "height": 1080, "refresh": 60, "bits": 32, "dpi": 96, "scale_percent": 100,
                    "logical_width": 1920, "logical_height": 1080, "monitors": 1, "method": "fallback",
                    "source": "fallback"}
        info.update(self._recommend(info["width"], info["height"], info.get("refresh", 60)))
        return info

    @staticmethod
    def _recommend(w: int, h: int, refresh: int = 60) -> dict:
        if h <= 800:
            tier, dpi, emu_res = "720p", 240, "1280x720"
        elif h <= 1200:
            tier, dpi, emu_res = "1080p", 320, "1920x1080"
        elif h <= 1600:
            tier, dpi, emu_res = "1440p", 400, "2560x1440"
        else:
            tier, dpi, emu_res = "2160p+", 480, "2560x1440"
        return {"tier": tier, "rec_emu_dpi": dpi, "rec_emu_resolution": emu_res, "rec_mouse_sens": 10,
                "rec_max_fps": 240 if refresh >= 144 else 120}

    def _detect_os(self) -> dict:
        try:
            build = sys.getwindowsversion().build if IS_WINDOWS else 0  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            build = 0
        name = "Windows 11" if build >= 22000 else ("Windows 10" if build >= 10240 else platform.system())
        edition = str(reg_value("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "EditionID", "") or "")
        disp = str(reg_value("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "DisplayVersion", "") or "")
        return {"name": name, "build": build, "edition": edition, "display_version": disp}

    def _hardware(self, trigger: bool = True) -> dict:
        if trigger:
            cpu = self._hw_get("cpu", self._detect_cpu)
            ram = self._hw_get("ram", self._detect_ram)
            gpu = self._hw_get("gpu", self._detect_gpu)
            disp = self._hw_get("display", self._detect_display)
            osi = self._hw_get("os", self._detect_os)
        else:
            cpu, ram, gpu = self._hw.get("cpu"), self._hw.get("ram"), self._hw.get("gpu")
            disp, osi = self._hw.get("display"), self._hw.get("os")
        out = {"cpu": cpu, "ram": ram, "gpu": gpu, "display": disp, "os": osi}
        if gpu:
            out.update(gpu_name=gpu["name"], gpu_vendor=gpu["vendor"])
        if disp:
            out.update(resolution=f"{disp['width']}x{disp['height']}", width=disp["width"], height=disp["height"],
                       rec_emu_dpi=disp["rec_emu_dpi"], rec_mouse_sens=disp["rec_mouse_sens"])
        if ram:
            out["ram_total_gb"] = ram["total_gb"]
        if cpu:
            out.update(cpu_cores=cpu["cores"], cpu_threads=cpu["threads"])
        return out

    def get_hardware(self):
        try:
            return {"status": "ok", **self._hardware(True)}
        except Exception as e:  # noqa: BLE001
            self.add_log("Error", f"Deteksi hardware gagal: {e}", "error")
            return {"status": "error", "message": str(e)}

    def _gpu_profile_text(self, gpu: dict) -> str:
        v = gpu.get("vendor", "GENERIC")
        feats = ["Game Mode", "Game DVR off"]
        if gpu.get("hags_capable"):
            feats.append("HAGS tersedia")
        if gpu.get("hybrid"):
            feats.append("GPU preference (hybrid)")
        return f"{v}: " + " + ".join(feats)

    # ================================================================ SPLASH SCAN
    def get_app_info(self):
        try:
            return {"status": "ok", "app": APP_NAME, "version": APP_VERSION, "is_admin": self._is_admin,
                    "video_exists": os.path.isfile(VIDEO_FILE), "video_size": os.path.getsize(VIDEO_FILE)
                    if os.path.isfile(VIDEO_FILE) else 0, "backup_file": self._backup_file,
                    "python": platform.python_version()}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def scan_step(self, step):
        """Dipanggil berurutan oleh System Load screen. Setiap langkah adalah deteksi NYATA."""
        lines = []
        try:
            if step == "cpu":
                c = self._hw_get("cpu", self._detect_cpu)
                ghz = f" @ {c['max_mhz'] / 1000:.2f} GHz" if c["max_mhz"] else ""
                lines.append(f"[OK] CPU: {c['name']} - {c['cores']}C/{c['threads']}T{ghz}")
                return {"status": "ok", "step": step, "data": c, "lines": lines}
            if step == "ram":
                r = self._hw_get("ram", self._detect_ram)
                vm = psutil.virtual_memory()
                lines.append(f"[OK] RAM: {r['total_gb']} GB total - {vm.used / 1024 ** 3:.1f} GB terpakai ({vm.percent:.0f}%)")
                return {"status": "ok", "step": step, "data": r, "lines": lines}
            if step == "gpu":
                g = self._hw_get("gpu", self._detect_gpu)
                if g["vendor"] == "GENERIC":
                    lines.append("[WARN] WMI/PowerShell gagal atau diblokir - fallback profil GENERIC")
                else:
                    lines.append(f"[OK] GPU utama: {g['name']} ({g['vendor']}, "
                                 f"{'diskrit' if g['discrete'] else 'terintegrasi'}) via {g['source']}")
                if g["hybrid"]:
                    lines.append(f"[OK] Dual-GPU terdeteksi ({g['physical_count']} fisik) - GPU diskrit diprioritaskan")
                lines.append(f"[OK] Profil GPU: {self._gpu_profile_text(g)}")
                return {"status": "ok", "step": step, "data": g, "lines": lines}
            if step == "display":
                d = self._hw_get("display", self._detect_display)
                lines.append(f"[OK] Layar: {d['width']}x{d['height']} @{d['refresh']}Hz - scaling {d['scale_percent']}% "
                             f"({d['method']})")
                lines.append(f"[OK] Rekomendasi emulator: {d['rec_emu_dpi']} DPI @ {d['rec_emu_resolution']}")
                return {"status": "ok", "step": step, "data": d, "lines": lines}
            if step == "emulator":
                e = self._scan_emulator(force=True)
                if e["running"]:
                    lines.append(f"[OK] {e['name']} aktif - PID {e['pid']} (prioritas {e['priority_name']})")
                elif e["installed"]:
                    lines.append(f"[INFO] {e['installed'][0]['family']} terinstal - status siaga")
                else:
                    lines.append("[INFO] Emulator tidak terdeteksi - modul emulator menunggu")
                return {"status": "ok", "step": step, "data": e, "lines": lines}
            if step == "backup":
                info = self.get_backup_info()
                if not info.get("exists"):
                    ok, msg = self._ensure_backup()
                    info = self.get_backup_info()
                    lines.append(("[OK] Baseline restore_point.json dibuat otomatis" if ok
                                  else f"[WARN] Backup belum bisa dibuat: {msg}"))
                else:
                    lines.append(f"[OK] Restore point valid ({info.get('registry_items', 0)} nilai registry, "
                                 f"dibuat {info.get('created_at', '-')})")
                lines.append("[OK] Hak akses ADMINISTRATOR" if self._is_admin
                             else "[WARN] Mode STANDAR - modul HKLM butuh 'Jalankan sebagai Admin'")
                lines.append("[READY] Menyerahkan kendali ke Konsol Utama")
                return {"status": "ok", "step": step, "data": info, "lines": lines}
            return {"status": "error", "step": step, "lines": [f"[ERR] langkah tidak dikenal: {step}"]}
        except Exception as e:  # noqa: BLE001
            self.add_log("Error", f"Scan '{step}' gagal: {e}", "error")
            return {"status": "error", "step": step, "lines": [f"[ERR] {step}: {e}"]}

    # ================================================================ MONITOR
    @staticmethod
    def _empty_emulator() -> dict:
        return {"running": False, "name": "Tidak Aktif (Siaga)", "process": "", "pid": None, "pids": [],
                "exe": None, "priority": None, "priority_name": "-", "cpu_percent": 0.0, "mem_mb": 0.0,
                "installed": [], "conf_paths": [], "family": ""}

    def _get_emu_pids(self) -> list:
        with self._mon_lock:
            return list((self._monitor.get("emulator") or {}).get("pids") or [])

    def _monitor_loop(self):
        last_emu = 0.0
        while not self._stop.is_set():
            try:
                cpu = float(psutil.cpu_percent(None))
                per_core = [float(x) for x in psutil.cpu_percent(None, percpu=True)]
                with self._mon_lock:
                    self._monitor["cpu"] = cpu
                    self._monitor["per_core"] = per_core
            except Exception:  # noqa: BLE001
                pass
            try:
                if time.time() - last_emu >= 2.0:
                    emu = self._scan_emulator(force=True)
                    self._auto_boost(emu)
                    last_emu = time.time()
            except Exception as e:  # noqa: BLE001
                self.add_log("Emulator", f"Pemindaian emulator gagal: {e}", "warn")
                last_emu = time.time()
            self._stop.wait(1.0)

    @staticmethod
    def _has_network_link() -> bool:
        """Cek cepat lokal apakah ada adapter jaringan aktif (bukan loopback/APIPA) tanpa mengirim paket."""
        try:
            stats = psutil.net_if_stats()
            addrs = psutil.net_if_addrs()
            for name, st in stats.items():
                if not st.isup:
                    continue
                low = name.lower()
                if "loopback" in low:
                    continue
                for a in addrs.get(name, ()):
                    if a.family == socket.AF_INET:
                        ip = a.address or ""
                        if ip and not ip.startswith(("127.", "169.254.", "0.")):
                            return True
            return False
        except Exception:  # noqa: BLE001
            return True

    def _ping_loop(self):
        offline_logged = False
        while not self._stop.is_set():
            try:
                if not self._has_network_link():
                    ms, host = None, ""
                else:
                    ms, host = self._measure_latency(self._stop)
                with self._mon_lock:
                    self._monitor["ping_ms"] = ms
                    self._monitor["ping_host"] = host
                    self._monitor["ping_ok"] = ms is not None
                if ms is None:
                    if not offline_logged:
                        offline_logged = True
                        self.add_log("Jaringan", "Koneksi jaringan/router terputus - mode offline aman aktif.", "warn")
                    self._stop.wait(8.0)
                else:
                    if offline_logged:
                        offline_logged = False
                        self.add_log("Jaringan", f"Koneksi jaringan pulih ({ms} ms via {host}).", "ok")
                    self._stop.wait(3.0)
            except Exception:  # noqa: BLE001
                with self._mon_lock:
                    self._monitor["ping_ms"] = None
                    self._monitor["ping_host"] = ""
                    self._monitor["ping_ok"] = False
                self._stop.wait(8.0)

    @staticmethod
    def _measure_latency(stop_event: threading.Event | None = None):
        for host, port in (("1.1.1.1", 443), ("8.8.8.8", 53), ("208.67.222.222", 443)):
            if stop_event is not None and stop_event.is_set():
                return None, ""
            try:
                t0 = time.perf_counter()
                with socket.create_connection((host, port), timeout=1.2):
                    pass
                return round((time.perf_counter() - t0) * 1000, 1), f"{host}:{port}"
            except Exception:  # noqa: BLE001
                continue
        return None, ""

    def get_system_stats(self):
        try:
            vm = psutil.virtual_memory()
            try:
                timer_ms = Native.timer_query()["current_ms"] if IS_WINDOWS else None
            except Exception:  # noqa: BLE001
                timer_ms = None
            freq = None
            try:
                f = psutil.cpu_freq()
                freq = round(f.current) if f else None
            except Exception:  # noqa: BLE001
                pass
            try:
                uptime_s = int(time.time() - psutil.boot_time())
            except Exception:  # noqa: BLE001
                uptime_s = 0
            hw = self._hardware(trigger=False)
            binfo = self._backup_brief()
            with self._mon_lock:
                mon_cpu = round(self._monitor["cpu"], 1)
                mon_cores = list(self._monitor["per_core"])
                mon_emu = dict(self._monitor["emulator"])
                mon_ping_ms = self._monitor["ping_ms"]
                mon_ping_host = self._monitor["ping_host"]
            return {
                "status": "ok",
                "cpu_percent": mon_cpu,
                "cpu_per_core": mon_cores,
                "cpu_freq_mhz": freq,
                "ram_used_gb": round(vm.used / 1024 ** 3, 1),
                "ram_total_gb": round(vm.total / 1024 ** 3, 1),
                "ram_available_gb": round(vm.available / 1024 ** 3, 1),
                "ram_percent": round(vm.percent, 1),
                "hardware": hw,
                "emulator": mon_emu,
                "ping_ms": mon_ping_ms,
                "ping_host": mon_ping_host,
                "timer_ms": timer_ms,
                "timer_held": self._timer_held,
                "uptime_s": uptime_s,
                "is_admin": self._is_admin,
                "has_backup": binfo["exists"],
                "backup_created_at": binfo.get("created_at"),
                "logs": self.get_logs(40),
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e), "logs": self.get_logs(40)}

    # ================================================================ EMULATOR
    def _emu_install_roots(self) -> list:
        roots = []
        for fam in EMU_FAMILIES:
            for base in (PROGRAM_FILES, PROGRAM_FILES_X86):
                p = os.path.join(base, fam)
                if os.path.isdir(p) and p not in roots:
                    roots.append(p)
            d = reg_value("HKLM", rf"SOFTWARE\{fam}", "InstallDir")
            if isinstance(d, str) and os.path.isdir(d) and os.path.normcase(d.rstrip("\\")) not in \
                    [os.path.normcase(r.rstrip("\\")) for r in roots]:
                roots.append(d.rstrip("\\"))
        return roots

    @staticmethod
    def _emu_family(path: str | None) -> str:
        p = (path or "").lower()
        if "msi5" in p or "msi app" in p:
            return "MSI App Player 5"
        if "bluestacks" in p:
            return "BlueStacks 5"
        return "BlueStacks / MSI"

    def _conf_paths(self) -> list:
        if self._conf_override is not None:
            return [p for p in self._conf_override if os.path.isfile(p)]
        paths = []
        for fam in EMU_FAMILIES:
            cands = [os.path.join(PROGRAM_DATA, fam, "bluestacks.conf")]
            ud = reg_value("HKLM", rf"SOFTWARE\{fam}", "UserDefinedDir")
            if isinstance(ud, str) and ud:
                cands.insert(0, os.path.join(ud, "bluestacks.conf"))
            for c in cands:
                try:
                    if os.path.isfile(c) and os.path.normcase(c) not in [os.path.normcase(x) for x in paths]:
                        paths.append(c)
                except OSError:
                    continue
        return paths

    def _emu_exe_candidates(self, emu: dict | None = None) -> list:
        emu = emu or self._monitor["emulator"]
        out = []
        if emu.get("exe"):
            out.append(emu["exe"])
        for root in self._emu_install_roots():
            p = os.path.join(root, "HD-Player.exe")
            if os.path.isfile(p) and os.path.normcase(p) not in [os.path.normcase(x) for x in out]:
                out.append(p)
        return out

    def _scan_emulator(self, force: bool = False) -> dict:
        if not force and time.time() - self._monitor.get("emu_ts", 0) < 2.0:
            return self._monitor["emulator"]
        emu = self._empty_emulator()
        try:
            roots = self._emu_install_roots()
            emu["installed"] = [{"family": self._emu_family(r), "root": r,
                                 "exe": os.path.join(r, "HD-Player.exe")} for r in roots]
            emu["conf_paths"] = self._conf_paths()
            procs = []
            for p in psutil.process_iter(["pid", "name"]):
                try:
                    if (p.info.get("name") or "").lower() in EMU_PROCESS_NAMES:
                        procs.append(p)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            if procs:
                def rss(proc):
                    try:
                        return proc.memory_info().rss
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        return 0
                procs.sort(key=rss, reverse=True)
                main = procs[0]
                pid = main.pid
                exe = None
                try:
                    exe = main.exe()
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                    exe = next((i["exe"] for i in emu["installed"] if os.path.isfile(i["exe"])), None)
                prio = None
                try:
                    prio = int(main.nice())
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                    pass
                cached = self._emu_proc_cache.get(pid)
                if cached is None:
                    self._emu_proc_cache = {pid: main}
                    cached = main
                    try:
                        cached.cpu_percent(None)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                cpu = 0.0
                try:
                    cpu = cached.cpu_percent(None) / max(1, psutil.cpu_count() or 1)
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
                family = self._emu_family(exe)
                emu.update(running=True, name=family, family=family, process=main.info.get("name") or "HD-Player.exe",
                           pid=pid, pids=[p.pid for p in procs], exe=exe, priority=prio,
                           priority_name=PRIORITY_NAMES.get(prio, "TIDAK DIKETAHUI" if prio is None else str(prio)),
                           cpu_percent=round(cpu, 1), mem_mb=round(rss(main) / 1024 ** 2, 1))
            elif emu["installed"]:
                emu["family"] = emu["installed"][0]["family"]
                emu["name"] = f"{emu['family']} (Siaga)"
        except Exception as e:  # noqa: BLE001
            self.add_log("Emulator", f"Deteksi emulator gagal: {e}", "warn")
        self._monitor["emulator"] = emu
        self._monitor["emu_ts"] = time.time()
        return emu

    def _auto_boost(self, emu: dict):
        if not self._state.get("emu_priority") or not emu.get("running"):
            return
        new = [pid for pid in emu.get("pids", []) if pid not in self._boost_attempted]
        if not new:
            return
        self._boost_attempted.update(new)
        status, msg = self._apply_emu_priority(True, emu)
        self.add_log("Emulator", f"Auto-boost: {msg}", "ok" if status == "ok" else "warn")

    @staticmethod
    def _safe_set_priority(proc, target: int) -> int:
        """Satu-satunya pintu pengubah prioritas. REALTIME ditolak keras."""
        if target == REALTIME_PRIORITY or target not in ALLOWED_PRIORITIES:
            raise ValueError("Prioritas REALTIME / tidak dikenal ditolak demi stabilitas sistem (anti-freeze).")
        try:
            proc.nice(target)
            return target
        except psutil.AccessDenied:
            if target == HIGH_PRIORITY:
                proc.nice(ABOVE_NORMAL_PRIORITY)  # fallback aman; jika ditolak lagi, AccessDenied diteruskan
                return ABOVE_NORMAL_PRIORITY
            raise

    def _record_priority(self, proc):
        with self._lock:
            data = self._load_backup() or {}
            if not data:
                return
            table = data.setdefault("process_priority", {})
            key = str(proc.pid)
            if key in table:
                return
            try:
                table[key] = {"name": proc.name(), "create_time": proc.create_time(), "priority": int(proc.nice())}
                self._save_backup(data)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                pass

    def _original_priority(self, proc) -> int:
        data = self._load_backup() or {}
        rec = (data.get("process_priority") or {}).get(str(proc.pid))
        try:
            if rec and abs(float(rec.get("create_time", 0)) - proc.create_time()) < 1.0:
                p = int(rec.get("priority", NORMAL_PRIORITY))
                return p if p in ALLOWED_PRIORITIES else NORMAL_PRIORITY
        except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, TypeError):
            pass
        return NORMAL_PRIORITY

    def _apply_emu_priority(self, enable: bool, emu: dict | None = None):
        emu = emu or self._scan_emulator(force=True)
        if not emu.get("running"):
            return "pending", ("Emulator belum berjalan. Prioritas HIGH akan diterapkan otomatis saat HD-Player.exe "
                               "terdeteksi." if enable else "Emulator tidak berjalan - tidak ada yang perlu dikembalikan.")
        done, denied = [], []
        for pid in emu.get("pids", []):
            try:
                proc = psutil.Process(pid)
                if enable:
                    self._record_priority(proc)
                    applied = self._safe_set_priority(proc, HIGH_PRIORITY)
                else:
                    applied = self._safe_set_priority(proc, self._original_priority(proc))
                done.append(f"PID {pid}->{PRIORITY_NAMES[applied]}")
            except psutil.AccessDenied:
                denied.append(pid)
            except psutil.NoSuchProcess:
                continue
            except ValueError as e:
                denied.append(pid)
                self.add_log("Keamanan", str(e), "warn")
        self._scan_emulator(force=True)
        if denied and not done:
            return "error", (f"Akses ke {emu['name']} ditolak (proteksi emulator / butuh Admin). "
                             f"Gunakan 'Luncurkan Emulator Boosted' di Profil Emulator.")
        msg = ", ".join(done) + (f" | ditolak: {denied}" if denied else "")
        return "ok", msg

    def launch_emulator_boosted(self):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            emu = self._scan_emulator(force=True)
            if emu["running"]:
                return {"status": "error", "message": "Emulator sudah berjalan. Gunakan toggle prioritas HIGH."}
            exe = next((e for e in self._emu_exe_candidates(emu) if os.path.isfile(e)), None)
            if not exe:
                return {"status": "error", "message": "HD-Player.exe tidak ditemukan. Emulator belum terinstal."}
            comspec = os.environ.get("ComSpec", "cmd.exe")
            flags = CREATE_NO_WINDOW | 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            try:
                subprocess.Popen([comspec, "/c", "start", "", "/high", exe],
                                 creationflags=flags | 0x01000000, close_fds=True,  # CREATE_BREAKAWAY_FROM_JOB
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            except OSError:
                subprocess.Popen([comspec, "/c", "start", "", "/high", exe],
                                 creationflags=flags, close_fds=True,
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.add_log("Emulator", f"Meluncurkan {self._emu_family(exe)} dengan prioritas HIGH: {exe}", "ok")
            return {"status": "ok", "message": f"{self._emu_family(exe)} diluncurkan dengan prioritas HIGH."}
        except Exception as e:  # noqa: BLE001
            self.add_log("Error", f"Gagal meluncurkan emulator: {e}", "error")
            return {"status": "error", "message": str(e)}

    @staticmethod
    def _classify_mouse_brand(name: str, vid: str = "") -> str:
        low = (name or "").lower()
        vup = (vid or "").upper()
        # Prioritas 1: cocokkan nama model/merek langsung dari USB descriptor (paling akurat, mis. HyperX di VID HP 03F0)
        for prof in MOUSE_BRAND_PROFILES:
            if any(h in low for h in prof["hints"]):
                return prof["brand"]
        # Prioritas 2: cocokkan USB Vendor ID (VID)
        if vup:
            for prof in MOUSE_BRAND_PROFILES:
                if vup in prof["vids"]:
                    return prof["brand"]
        return "GENERIC"

    def _detect_connected_mice(self) -> list:
        """Membaca mouse fisik yang BENAR-BENAR sedang terhubung saat ini via mouhid\\Enum + cfgmgr32 USB Product String."""
        if not IS_WINDOWS or winreg is None:
            return []
        mice = []
        try:
            class _GUID(ctypes.Structure):
                _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                            ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]

            class _DEVPROPKEY(ctypes.Structure):
                _fields_ = [("fmtid", _GUID), ("pid", ctypes.c_uint32)]

            pk_bus = _DEVPROPKEY(
                _GUID(0x540b947e, 0x8b40, 0x45bc, (ctypes.c_ubyte * 8)(0xa8, 0xa2, 0x6a, 0x0b, 0x89, 0x4c, 0xbd, 0xa2)), 4
            )
            pk_par = _DEVPROPKEY(
                _GUID(0x4340a6c5, 0x93fa, 0x4706, (ctypes.c_ubyte * 8)(0x97, 0x2c, 0x7b, 0x64, 0x80, 0x08, 0xa5, 0xa7)), 8
            )
            cfg = ctypes.WinDLL("cfgmgr32", use_last_error=True)
            cfg.CM_Locate_DevNodeW.argtypes = [ctypes.POINTER(ctypes.c_uint32), ctypes.c_wchar_p, ctypes.c_uint32]
            cfg.CM_Locate_DevNodeW.restype = ctypes.c_uint32
            cfg.CM_Get_DevNode_PropertyW.argtypes = [
                ctypes.c_uint32, ctypes.POINTER(_DEVPROPKEY), ctypes.POINTER(ctypes.c_uint32),
                ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32), ctypes.c_uint32,
            ]
            cfg.CM_Get_DevNode_PropertyW.restype = ctypes.c_uint32

            def _dev_prop(inst_id: str, key) -> str:
                if not inst_id:
                    return ""
                dn = ctypes.c_uint32(0)
                if cfg.CM_Locate_DevNodeW(ctypes.byref(dn), inst_id, 0) != 0:
                    return ""
                pt = ctypes.c_uint32(0)
                sz = ctypes.c_uint32(0)
                cfg.CM_Get_DevNode_PropertyW(dn, ctypes.byref(key), ctypes.byref(pt), None, ctypes.byref(sz), 0)
                if sz.value == 0 or sz.value > 2048:
                    return ""
                buf = ctypes.create_unicode_buffer(sz.value // 2 + 1)
                if cfg.CM_Get_DevNode_PropertyW(dn, ctypes.byref(key), ctypes.byref(pt), buf, ctypes.byref(sz), 0) != 0:
                    return ""
                return buf.value.strip()

            seen_insts = set()
            for svc in ("mouhid", "mouclass", "i8042prt"):
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{svc}\Enum",
                                        0, winreg.KEY_READ | _WOW64) as k:
                        cnt = int(winreg.QueryValueEx(k, "Count")[0] or 0)
                        for idx in range(cnt):
                            try:
                                inst = str(winreg.QueryValueEx(k, str(idx))[0] or "").strip()
                            except OSError:
                                continue
                            if not inst or inst.upper() in seen_insts:
                                continue
                            seen_insts.add(inst.upper())
                            p1 = _dev_prop(inst, pk_par)
                            p2 = _dev_prop(p1, pk_par) if p1 else ""
                            name = (_dev_prop(inst, pk_bus) or _dev_prop(p1, pk_bus) or _dev_prop(p2, pk_bus) or "").strip()
                            if not name:
                                raw_desc = str(reg_value("HKLM", r"SYSTEM\CurrentControlSet\Enum\\" + inst, "FriendlyName")
                                               or reg_value("HKLM", r"SYSTEM\CurrentControlSet\Enum\\" + inst, "DeviceDesc") or "")
                                name = raw_desc.split(";")[-1].strip() if raw_desc else "USB HID Mouse"
                            m = re.search(r"VID_([0-9A-Fa-f]{4})&PID_([0-9A-Fa-f]{4})", inst)
                            vid, pid = (m.group(1).upper(), m.group(2).upper()) if m else ("", "")
                            brand = self._classify_mouse_brand(name, vid)
                            low_n = name.lower()
                            # Keyboard gaming/touchpad kadang mendaftarkan HID mouse virtual — beri skor lebih rendah dari mouse asli
                            is_non_mouse_hid = any(w in low_n for w in ("keyboard", "kbd", "keypad", "touchpad", "trackpad", "virtual", "remote", "tablet", "wacom", "pen "))
                            score = (0 if is_non_mouse_hid else 100) + (20 if brand != "GENERIC" else 0) + (10 if vid else 0)
                            mice.append({
                                "name": name,
                                "brand": brand,
                                "vid": vid,
                                "pid": pid,
                                "instance": inst,
                                "is_non_mouse_hid": is_non_mouse_hid,
                                "score": score,
                            })
                except OSError:
                    continue
        except Exception:  # noqa: BLE001
            pass

        # Dedup berdasarkan (name, vid, pid) & urutkan mouse fisik utama di paling atas
        dedup = []
        seen = set()
        for m in sorted(mice, key=lambda x: x["score"], reverse=True):
            key = (m["name"].lower(), m["vid"], m["pid"])
            if key in seen:
                continue
            seen.add(key)
            dedup.append(m)
        return dedup

    def _detect_mouse_software(self, connected_mice: list | None = None) -> list:
        """HANYA mendeteksi software mouse yang SEDANG AKTIF berjalan DAN cocok dengan mouse yang sedang terhubung."""
        mice = connected_mice if connected_mice is not None else self._detect_connected_mice()
        primary_mice = [m for m in mice if not m.get("is_non_mouse_hid")] or mice
        connected_brands = {m.get("brand", "GENERIC") for m in primary_mice}

        running_names = set()
        try:
            for p in psutil.process_iter(["name"]):
                n = (p.info.get("name") or "").lower()
                if n:
                    running_names.add(n)
        except Exception:  # noqa: BLE001
            pass

        found = []
        for prof in MOUSE_BRAND_PROFILES:
            if not prof["procs"]:
                continue
            # WAJIB cocok dengan merek mouse yang sedang terhubung saat ini (jangan deteksi folder/proses merek lain!)
            if prof["brand"] not in connected_brands:
                continue
            if any(pr in running_names for pr in prof["procs"]):
                found.append({"name": prof["sw_name"], "brand": prof["brand"], "running": True})
        for label, procs in UNIVERSAL_MOUSE_SOFTWARE:
            if any(pr in running_names for pr in procs):
                found.append({"name": label, "brand": "UNIVERSAL", "running": True})
        return found

    def _build_smooth_advice(self, gpu: dict, cpu: dict) -> dict:
        v = (gpu.get("vendor") or "GENERIC").upper()
        name = (gpu.get("name") or "").upper()
        cpu_name = (cpu.get("name") or "").upper()
        if not gpu.get("discrete") or v in ("INTEL", "GENERIC") or ("AMD" in v and not gpu.get("discrete")):
            if "RYZEN" in cpu_name or v == "AMD":
                tier = "AMD RYZEN / iGPU (TANPA GPU DISKRIT)"
                advice = ("Fokus stabilisasi frame: aktifkan 'Free Fire Smooth Frame Pacing', 'CPU Unpark (Ryzen)', "
                          "'Emulator High FPS & VSync Off', dan renderer OpenGL/DirectX sesuai stabilitas di BlueStacks.")
            else:
                tier = "NO-GPU / INTEL iGPU / STANDARD"
                advice = ("Fokus anti-patah-patah & anti-kaku: aktifkan 'Free Fire Smooth Frame Pacing', "
                          "'CPU Unpark & Stabilizer Core', 'Prioritas CPU HIGH', dan bersihkan RAM/Temp secara berkala.")
        elif "RTX" in name:
            tier = "NVIDIA RTX (HIGH PERFORMANCE)"
            advice = ("Optimasi latensi ultra-rendah: aktifkan HAGS, 'Free Fire Smooth Frame Pacing' (DWM MPO Off), "
                      "'FPS Uncap Engine', 'Timer Resolution 0.5 ms', dan 'Linear Aim Curve 1:1'.")
        elif "GTX" in name or v == "NVIDIA":
            tier = "NVIDIA GTX (BALANCED PERFORMANCE)"
            advice = ("Fokus frame pacing stabil: aktifkan 'Free Fire Smooth Frame Pacing', 'CPU Unpark', "
                      "'GPU Performa Tinggi untuk Emulator', dan 'Timer Resolution 0.5 ms' agar bebas stutter.")
        else:
            tier = f"{v} DISKRIT (GAMING)"
            advice = ("Aktifkan 'Free Fire Smooth Frame Pacing', 'CPU Unpark', 'GPU Performa Tinggi', "
                      "dan 'FPS Uncap Engine' untuk gameplay Free Fire halus tanpa delay.")
        return {"tier": tier, "advice": advice}

    def get_emulator_profile(self):
        try:
            emu = self._scan_emulator(force=True)
            confs = []
            primary_res = "-"
            primary_dpi = "-"
            for path in self._conf_paths():
                try:
                    inst = conf_parse(conf_read(path))
                except OSError as e:
                    confs.append({"path": path, "error": str(e), "instances": []})
                    continue
                rows = []
                for name, kv in sorted(inst.items()):
                    res_s = f"{kv.get('fb_width', '?')}x{kv.get('fb_height', '?')}"
                    dpi_s = kv.get("dpi", "-")
                    if primary_res == "-" and "?" not in res_s:
                        primary_res = res_s
                    if primary_dpi == "-" and dpi_s != "-":
                        primary_dpi = dpi_s
                    rows.append({"instance": name, "dpi": dpi_s,
                                 "resolution": res_s,
                                 "max_fps": kv.get("max_fps", "-"), "high_fps": kv.get("enable_high_fps", "-"),
                                 "vsync": kv.get("enable_vsync", "-"), "cpus": kv.get("cpus", "-"),
                                 "ram": kv.get("ram", "-"), "graphics": kv.get("graphics_renderer", "-")})
                confs.append({"path": path, "family": self._emu_family(path), "instances": rows})

            connected_mice = self._detect_connected_mice()
            real_mice = [m for m in connected_mice if not m.get("is_non_mouse_hid")]
            primary_mouse = real_mice[0] if real_mice else (connected_mice[0] if connected_mice else None)
            mouse_name = primary_mouse["name"] if primary_mouse else "Mouse USB / Standar"
            mouse_brand = primary_mouse["brand"] if primary_mouse else "GENERIC"
            mouse_vid_pid = (f"VID_{primary_mouse['vid']}:PID_{primary_mouse['pid']}"
                             if primary_mouse and primary_mouse.get("vid") else "")

            detected_sw = self._detect_mouse_software(connected_mice)
            saved_prof = self._state.get("user_emu_profile") or {}
            win_speed = 10
            try:
                win_speed = Native.get_mouse_speed()
            except Exception:  # noqa: BLE001
                pass
            win_mult = WINDOWS_SENS_MULTIPLIER.get(win_speed, 1.0)

            # Hanya pakai preferensi software mouse tersimpan jika user menyimpannya untuk mouse dengan merek yang sama
            same_mouse_saved = (
                bool(saved_prof.get("manual_override"))
                and str(saved_prof.get("mouse_brand") or "") == mouse_brand
            )
            if same_mouse_saved:
                uses_sw = bool(saved_prof.get("uses_mouse_software", False))
                sw_name = str(saved_prof.get("mouse_software_name") or "") if uses_sw else ""
            else:
                uses_sw = bool(detected_sw)
                sw_name = str(detected_sw[0]["name"]) if detected_sw else ""

            mouse_dpi = int(saved_prof.get("mouse_dpi") or 800)
            mouse_sw_dpi = int(saved_prof.get("mouse_software_dpi") or mouse_dpi) if uses_sw else 0
            active_dpi = mouse_sw_dpi if (uses_sw and mouse_sw_dpi > 0) else mouse_dpi
            edpi = int(round(active_dpi * win_mult))
            gpu = self._hw.get("gpu") or self._hw_get("gpu", self._detect_gpu)
            cpu = self._hw.get("cpu") or self._hw_get("cpu", self._detect_cpu)
            smooth = self._build_smooth_advice(gpu, cpu)
            user_profile = {
                "emu_resolution": primary_res if primary_res != "-" else str(saved_prof.get("emu_resolution") or "-"),
                "emu_dpi": primary_dpi if primary_dpi != "-" else str(saved_prof.get("emu_dpi") or "-"),
                "connected_mouse_name": mouse_name,
                "connected_mouse_brand": mouse_brand,
                "connected_mouse_id": mouse_vid_pid,
                "connected_mice": [{"name": m["name"], "brand": m["brand"], "vid": m["vid"], "pid": m["pid"]} for m in real_mice or connected_mice],
                "mouse_dpi": mouse_dpi,
                "uses_mouse_software": uses_sw,
                "mouse_software_name": sw_name,
                "mouse_software_dpi": mouse_sw_dpi,
                "detected_mouse_software": detected_sw,
                "windows_pointer_speed": win_speed,
                "windows_multiplier": win_mult,
                "effective_dpi": edpi,
                "smooth_tier": smooth["tier"],
                "smooth_advice": smooth["advice"],
            }
            return {"status": "ok", "emulator": emu, "configs": confs,
                    "boost_desired": bool(self._state.get("emu_priority")),
                    "user_profile": user_profile}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def save_user_emu_profile(self, mouse_dpi=800, uses_mouse_software=False,
                              mouse_software_name="", mouse_software_dpi=0):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            mdpi = max(100, min(32000, int(mouse_dpi or 800)))
            uses_sw = bool(uses_mouse_software)
            sw_name = str(mouse_software_name or "").strip()[:60]
            sw_dpi = max(100, min(32000, int(mouse_software_dpi or mdpi))) if uses_sw else 0
            connected = self._detect_connected_mice()
            real_m = [m for m in connected if not m.get("is_non_mouse_hid")]
            primary = real_m[0] if real_m else (connected[0] if connected else None)
            m_brand = primary["brand"] if primary else "GENERIC"
            m_name = primary["name"] if primary else "Mouse USB"
            self._state["user_emu_profile"] = {
                "manual_override": True,
                "mouse_brand": m_brand,
                "mouse_name": m_name,
                "mouse_dpi": mdpi,
                "uses_mouse_software": uses_sw,
                "mouse_software_name": sw_name if uses_sw else "",
                "mouse_software_dpi": sw_dpi,
            }
            self._save_state()
            sw_txt = f"Software Mouse: {sw_name or 'Aktif'} ({sw_dpi} DPI)" if uses_sw else "Tanpa Software Mouse (Bawaan Windows/Hardware)"
            msg = f"Profil disimpan untuk {m_name} ({mdpi} DPI | {sw_txt})."
            self.add_log("Profil Emulator", msg, "ok")
            return {"status": "ok", "message": msg, "profile": self.get_emulator_profile().get("user_profile")}
        except (TypeError, ValueError):
            return {"status": "error", "message": "Nilai DPI Mouse tidak valid (masukkan angka 100 - 32000)."}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    # ================================================================ BACKUP CORE
    def _load_backup(self):
        if not os.path.isfile(self._backup_file):
            return None
        try:
            with open(self._backup_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or not isinstance(data.get("registry"), dict):
                raise ValueError("struktur tidak valid")
            return data
        except ValueError as e:
            self.add_log("Backup", f"restore_point.json rusak ({e}) - diarsipkan & dibuat ulang.", "warn")
            self._archive_backup("corrupt")
            try:
                os.remove(self._backup_file)
            except OSError:
                pass
            return None
        except OSError as e:
            self.add_log("Backup", f"restore_point.json sementara tidak bisa dibaca ({e}).", "warn")
            return None

    def _save_backup(self, data: dict):
        os.makedirs(self._backup_dir, exist_ok=True)
        data["updated_at"] = _now_iso()
        tmp = self._backup_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, self._backup_file)

    def _archive_backup(self, reason: str):
        try:
            if not os.path.isfile(self._backup_file):
                return None
            os.makedirs(self._history_dir, exist_ok=True)
            dst = os.path.join(self._history_dir,
                               f"restore_point_{datetime.datetime.now():%Y%m%d_%H%M%S}_{reason}.json")
            shutil.copy2(self._backup_file, dst)
            hist = sorted(os.listdir(self._history_dir))
            for old in hist[:-25]:
                try:
                    os.remove(os.path.join(self._history_dir, old))
                except OSError:
                    pass
            return dst
        except OSError:
            return None

    def _items_for(self, mid: str) -> list:
        items = list(STATIC_REG_TWEAKS.get(mid, []))
        try:
            if mid == "gpu_pref_emulator":
                for exe in self._emu_exe_candidates():
                    cur = reg_value("HKCU", GPU_PREF_KEY, exe, "")
                    items.append(("HKCU", GPU_PREF_KEY, exe, self._merge_gpu_pref(cur), REG_SZ))
            elif mid == "net_nagle":
                for guid in self._active_interfaces():
                    path = TCPIP_IF_KEY + "\\" + guid
                    items.append(("HKLM", path, "TcpAckFrequency", 1, REG_DWORD))
                    items.append(("HKLM", path, "TCPNoDelay", 1, REG_DWORD))
            elif mid == "autostart_bg":
                exe_path = self._resolve_launcher_exe()
                if exe_path:
                    cmd = f'"{exe_path}" --background'
                else:
                    cmd = f'"{sys.executable}" "{os.path.abspath(__file__)}" --background'
                items.append(("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run", APP_NAME, cmd, REG_SZ))
        except Exception as e:  # noqa: BLE001
            self.add_log("Peringatan", f"Item dinamis {mid} tidak lengkap: {e}", "warn")
        return items

    @staticmethod
    def _resolve_launcher_exe() -> str | None:
        if getattr(sys, "frozen", False) and os.path.isfile(sys.executable):
            return sys.executable
        env_exe = os.environ.get("IHSANNX1_EXE_PATH", "").strip()
        if env_exe and os.path.isfile(env_exe):
            return env_exe
        for name in ("IHSANNX1XVELZZXD.exe", "IHSANNX1XVELZZXD-1.5.0-win-x64.exe"):
            cand = os.path.join(BASE_DIR, name)
            if os.path.isfile(cand):
                return cand
        try:
            for fn in os.listdir(BASE_DIR):
                if fn.lower().endswith(".exe") and "ihsan" in fn.lower():
                    return os.path.join(BASE_DIR, fn)
        except OSError:
            pass
        return None

    def _detect_diskless(self) -> tuple[bool, str]:
        """Mendeteksi lingkungan PC Warnet Diskless (CCBoot/iCafe8/Gcafe/iSCSI/PXE) agar tweak NIC tidak memicu crash/BSOD."""
        if self._diskless_cache is not None:
            return self._diskless_cache
        if not IS_WINDOWS or winreg is None:
            self._diskless_cache = (False, "")
            return self._diskless_cache
        try:
            # 1. Cek service driver diskless warnet yang berjalan/aktif (Start <= 2: Boot/System/Auto)
            diskless_services = (
                ("CCBootPnP", "CCBoot Diskless"),
                ("CCDisk", "CCBoot Diskless"),
                ("CCBoot", "CCBoot Diskless"),
                ("iCafe8", "iCafe8 Diskless"),
                ("NBMSClient", "iCafe8 / NBMS Diskless"),
                ("RichTech", "RichTech Diskless"),
                ("BarClient", "Gcafe / Warnet Diskless"),
                ("BXP", "BXP Diskless"),
            )
            for svc, label in diskless_services:
                start = reg_value("HKLM", rf"SYSTEM\CurrentControlSet\Services\{svc}", "Start")
                if isinstance(start, int) and start in (0, 1, 2):
                    self._diskless_cache = (True, label)
                    return self._diskless_cache
            # 2. Cek iSCSI Boot (Start == 0 berarti OS boot dari jaringan iSCSI)
            iscsi_start = reg_value("HKLM", r"SYSTEM\CurrentControlSet\Services\iScsiPrt", "Start")
            if iscsi_start == 0:
                self._diskless_cache = (True, "iSCSI Network Boot")
                return self._diskless_cache
            # 3. Cek PXE / Network Boot flag
            sys_start = str(reg_value("HKLM", r"SYSTEM\CurrentControlSet\Control", "SystemStartOptions", "") or "").upper()
            if "NETBOOT" in sys_start or "PXE" in sys_start or "ISCSI" in sys_start:
                self._diskless_cache = (True, "Network/PXE Boot")
                return self._diskless_cache
        except Exception:  # noqa: BLE001
            pass
        self._diskless_cache = (False, "")
        return self._diskless_cache

    @staticmethod
    def _merge_gpu_pref(current) -> str:
        pairs = [p for p in str(current or "").split(";") if p.strip() and not p.strip().startswith("GpuPreference=")]
        pairs.insert(0, "GpuPreference=2")
        return ";".join(pairs) + ";"

    @staticmethod
    def _is_valid_lan_ip(ip) -> bool:
        if not isinstance(ip, str):
            return False
        ip = ip.strip()
        return bool(ip) and not ip.startswith(("0.", "127.", "169.254."))

    def _active_interfaces(self) -> list:
        out = []
        if winreg is None:
            return out
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, TCPIP_IF_KEY, 0, winreg.KEY_READ | _WOW64) as k:
                i = 0
                while True:
                    try:
                        sub = winreg.EnumKey(k, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(k, sub) as s:
                            def q(n):
                                try:
                                    return winreg.QueryValueEx(s, n)[0]
                                except OSError:
                                    return None
                            dhcp = q("DhcpIPAddress")
                            static = q("IPAddress")
                            enable_dhcp = q("EnableDHCP")
                            ok_dhcp = enable_dhcp == 1 and self._is_valid_lan_ip(dhcp)
                            ok_static = isinstance(static, list) and any(self._is_valid_lan_ip(x) for x in static)
                            if ok_dhcp or ok_static:
                                out.append(sub)
                    except OSError:
                        continue
        except OSError:
            pass
        return out

    def _all_items(self) -> list:
        items = []
        for mid in list(STATIC_REG_TWEAKS) + ["gpu_pref_emulator", "net_nagle"]:
            for it in self._items_for(mid):
                if it not in items:
                    items.append(it)
        return items

    def _power_active(self, force: bool = False):
        ts, cached_guid, cached_name = self._power_cache
        if not force and cached_guid and (time.monotonic() - ts) < 10.0:
            return cached_guid, cached_name
        ok, out, _ = run_cmd(["powercfg", "/getactivescheme"], timeout=10)
        m = GUID_RE.search(out) if ok else None
        if not m:
            return "", ""
        name = ""
        if "(" in out and ")" in out:
            name = out[out.index("(") + 1: out.rindex(")")].strip()
        res = (m.group(0).lower(), name)
        self._power_cache = (time.monotonic(), res[0], res[1])
        return res

    def _power_list(self) -> list:
        ok, out, _ = run_cmd(["powercfg", "/list"], timeout=10)
        return [g.lower() for g in GUID_RE.findall(out)] if ok else []

    def _conf_snapshot(self, path: str):
        if not os.path.isfile(path):
            return None
        os.makedirs(self._emu_backup_dir, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_")[-90:] + ".orig"
        dst = os.path.join(self._emu_backup_dir, safe)
        shutil.copy2(path, dst)
        text = conf_read(path)
        values = {}
        for inst in conf_parse(text):
            for k in CONF_KEYS:
                full = f"bst.instance.{inst}.{k}"
                values[full] = conf_get(text, full)
        return {"exists": True, "family": self._emu_family(path), "backup_file": dst,
                "sha256": _sha256_file(path), "size": os.path.getsize(path), "values": values, "eol_added": False}

    def _live_input_state(self) -> dict:
        try:
            m = Native.get_mouse()
            kd, ks = Native.get_keyboard()
            return {"mouse": m, "mouse_speed": Native.get_mouse_speed(), "keyboard_delay": kd, "keyboard_speed": ks}
        except Exception as e:  # noqa: BLE001
            return {"error": str(e)}

    def _build_snapshot(self) -> dict:
        reg = {}
        for root, path, name, *_ in self._all_items():
            reg[reg_id(root, path, name)] = reg_read(root, path, name)
        guid, pname = self._power_active()
        confs = {}
        for p in self._conf_paths():
            try:
                meta = self._conf_snapshot(p)
                if meta:
                    confs[p] = meta
            except OSError as e:
                self.add_log("Backup", f"Config emulator {p} tidak bisa dibackup: {e}", "warn")
        prio = {}
        emu = self._scan_emulator(force=True)
        for pid in emu.get("pids", []):
            try:
                pr = psutil.Process(pid)
                prio[str(pid)] = {"name": pr.name(), "create_time": pr.create_time(), "priority": int(pr.nice())}
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                continue
        return {"app": APP_NAME, "app_version": APP_VERSION, "schema": 2, "created_at": _now_iso(),
                "machine": platform.node(), "is_admin": self._is_admin, "restored": False,
                "registry": reg, "power": {"active_scheme": guid, "active_name": pname, "created_schemes": []},
                "emulator_configs": confs, "process_priority": prio, "live_input": self._live_input_state()}

    def _ensure_backup(self, extra_items=None, conf_keys=None):
        """Menjamin restore point ada & mencatat nilai ASLI item yang akan disentuh. (ok, pesan)."""
        with self._lock:
            try:
                os.makedirs(self._backup_dir, exist_ok=True)
                data = self._load_backup()
                created = False
                if data is None or data.get("restored"):
                    if data is not None:
                        self._archive_backup("after_restore")
                    data = self._build_snapshot()
                    created = True
                changed = created
                for it in extra_items or []:
                    kid = reg_id(it[0], it[1], it[2])
                    if kid not in data["registry"]:
                        data["registry"][kid] = reg_read(it[0], it[1], it[2])
                        changed = True
                confs = data.setdefault("emulator_configs", {})
                for path, keys in (conf_keys or {}).items():
                    if path not in confs:
                        meta = self._conf_snapshot(path)
                        if meta:
                            confs[path] = meta
                            changed = True
                    meta = confs.get(path)
                    if not meta:
                        continue
                    text = None
                    for k in keys:
                        if k not in meta["values"]:
                            text = conf_read(path) if text is None else text
                            meta["values"][k] = conf_get(text, k)
                            changed = True
                if changed:
                    self._save_backup(data)
                if created:
                    self.add_log("Backup", f"Restore point otomatis dibuat ({len(data['registry'])} nilai registry, "
                                           f"{len(confs)} config emulator).", "ok")
                return True, "Restore point siap."
            except Exception as e:  # noqa: BLE001
                self.add_log("Error", f"Backup otomatis GAGAL - tweak dibatalkan: {e}", "error")
                return False, f"Backup gagal ({e}). Demi keamanan tweak tidak dijalankan."

    def _require_backup(self, extra_items=None, conf_keys=None):
        ok, msg = self._ensure_backup(extra_items, conf_keys)
        if not ok:
            raise BackupError(msg)

    def _diff_count(self, data: dict) -> int:
        n = 0
        for entry in (data.get("registry") or {}).values():
            if entry.get("error"):
                continue
            if not reg_entry_matches(reg_read(entry["root"], entry["path"], entry["name"]), entry):
                n += 1
        orig = (data.get("power") or {}).get("active_scheme")
        if orig and self._power_active()[0] not in ("", orig):
            n += 1
        for path, meta in (data.get("emulator_configs") or {}).items():
            try:
                text = conf_read(path)
                n += sum(1 for k, v in meta.get("values", {}).items() if conf_get(text, k) != v)
            except OSError:
                continue
        return n

    def _backup_brief(self) -> dict:
        if not os.path.isfile(self._backup_file):
            return {"exists": False}
        try:
            with open(self._backup_file, "r", encoding="utf-8") as f:
                d = json.load(f)
            return {"exists": True, "created_at": d.get("created_at"), "restored": d.get("restored", False)}
        except (OSError, ValueError):
            return {"exists": False}

    def get_backup_info(self):
        try:
            data = self._load_backup()
            if not data:
                return {"status": "ok", "exists": False, "path": self._backup_file}
            return {"status": "ok", "exists": True, "path": self._backup_file, "created_at": data.get("created_at"),
                    "updated_at": data.get("updated_at"), "restored": data.get("restored", False),
                    "last_restored_at": data.get("last_restored_at"),
                    "registry_items": len(data.get("registry", {})),
                    "emulator_configs": len(data.get("emulator_configs", {})),
                    "power_scheme": (data.get("power") or {}).get("active_scheme"),
                    "pending_changes": self._diff_count(data)}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "exists": False, "message": str(e)}

    def create_backup(self):
        """Tombol 'Buat Backup Snapshot'. Baseline asli TIDAK ditimpa jika masih ada tweak aktif."""
        guard = self._license_guard()
        if guard:
            return guard
        try:
            with self._lock:
                data = self._load_backup()
                if data and not data.get("restored"):
                    diffs = self._diff_count(data)
                    if diffs > 0:
                        arc = self._archive_backup("manual")
                        msg = (f"Baseline asli dipertahankan karena {diffs} pengaturan masih teroptimasi. "
                               f"Salinan arsip: {os.path.basename(arc) if arc else '-'}")
                        self.add_log("Backup", msg, "ok")
                        return {"status": "ok", "message": msg, "kept_baseline": True}
                    self._archive_backup("replaced")
                data = self._build_snapshot()
                self._save_backup(data)
            msg = (f"Snapshot baru disimpan: {len(data['registry'])} nilai registry, power plan "
                   f"{data['power']['active_name'] or data['power']['active_scheme'] or '-'}, "
                   f"{len(data['emulator_configs'])} config emulator.")
            self.add_log("Backup", msg, "ok")
            return {"status": "ok", "message": msg, "kept_baseline": False}
        except Exception as e:  # noqa: BLE001
            self.add_log("Error", f"Gagal membuat backup: {e}", "error")
            return {"status": "error", "message": f"Gagal membuat backup: {e}"}

    # ================================================================ RESTORE
    def _restore_reg_entry(self, entry: dict) -> str:
        """'restored' | 'unchanged' | 'denied' | 'skipped' | 'failed'"""
        if entry.get("error"):
            return "skipped"
        root, path, name = entry["root"], entry["path"], entry["name"]
        try:
            cur = reg_read(root, path, name)
            if entry.get("exists"):
                if reg_entry_matches(cur, entry):
                    return "unchanged"
                reg_write(root, path, name, entry["value"], int(entry["type"]))
                return "restored"
            changed = False
            if cur.get("exists"):
                reg_delete_value(root, path, name)
                changed = True
            if not entry.get("key_existed", True) and cur.get("key_existed"):
                if reg_delete_key_if_empty(root, path):
                    changed = True
            return "restored" if changed else "unchanged"
        except PermissionError:
            return "denied"
        except Exception as e:  # noqa: BLE001
            self.add_log("Restore", f"{reg_id(root, path, name)}: {e}", "warn")
            return "failed"

    def _restore_reg_items(self, items) -> dict:
        data = self._load_backup() or {"registry": {}}
        res = {"restored": 0, "unchanged": 0, "denied": [], "failed": []}
        for it in items:
            kid = reg_id(it[0], it[1], it[2])
            entry = data["registry"].get(kid)
            if not entry:
                continue
            st = self._restore_reg_entry(entry)
            if st in ("restored", "unchanged"):
                res[st] += 1
            elif st in ("denied", "failed"):
                res[st].append(kid)
        return res

    def _apply_live_input_from_registry(self, live_snapshot: dict | None = None):
        """Menyelaraskan sesi Windows aktif dengan snapshot live_input atau nilai registry."""
        try:
            snap = live_snapshot if isinstance(live_snapshot, dict) and not live_snapshot.get("error") else {}
            if isinstance(snap.get("mouse"), list) and len(snap["mouse"]) == 3:
                t1, t2, acc = [int(x) for x in snap["mouse"]]
            else:
                t1 = int(reg_value("HKCU", MOUSE_KEY, "MouseThreshold1", "6"))
                t2 = int(reg_value("HKCU", MOUSE_KEY, "MouseThreshold2", "10"))
                acc = int(reg_value("HKCU", MOUSE_KEY, "MouseSpeed", "1"))
            Native.set_mouse(t1, t2, acc, persist=False)
            speed = snap.get("mouse_speed")
            if speed is None:
                speed = int(reg_value("HKCU", MOUSE_KEY, "MouseSensitivity", "10"))
            Native.set_mouse_speed(int(speed), persist=False)
            kd = snap.get("keyboard_delay")
            ks = snap.get("keyboard_speed")
            if kd is None:
                kd = int(reg_value("HKCU", KEYBOARD_KEY, "KeyboardDelay", "1"))
            if ks is None:
                ks = int(reg_value("HKCU", KEYBOARD_KEY, "KeyboardSpeed", "31"))
            Native.set_keyboard(int(kd), int(ks), persist=False)
            return True
        except Exception as e:  # noqa: BLE001
            self.add_log("Restore", f"Sinkronisasi live mouse/keyboard gagal: {e}", "warn")
            return False

    def _restore_power(self, data: dict) -> str:
        power = data.get("power") or {}
        orig = power.get("active_scheme")
        status = "unchanged"
        if orig:
            cur, _ = self._power_active(force=True)
            if cur and cur != orig:
                ok, _, err = run_cmd(["powercfg", "/setactive", orig], timeout=10)
                if not ok:
                    self.add_log("Restore", f"Power plan asal gagal diaktifkan: {err.strip()}", "warn")
                    return "failed"
                self._power_cache = (0.0, "", "")
                status = "restored"
        for g in list(power.get("created_schemes", [])):
            if g != orig:
                ok, _, _ = run_cmd(["powercfg", "/delete", g], timeout=10)
                if ok or g not in self._power_list():
                    power["created_schemes"].remove(g)
        return status

    def _restore_conf(self, path: str, meta: dict, keys=None) -> str:
        if not os.path.isfile(path):
            return "missing"
        text = conf_read(path)
        updates = {k: v for k, v in meta.get("values", {}).items()
                   if (keys is None or k in keys) and conf_get(text, k) != v}
        new_text, _ = conf_apply(text, updates)
        if keys is None and meta.get("eol_added") and not any(
                v is None and conf_get(new_text, k) is not None for k, v in meta.get("values", {}).items()):
            for eol in ("\r\n", "\n"):
                if new_text.endswith(eol):
                    new_text = new_text[: -len(eol)]
                    break
            meta["eol_added"] = False
        if new_text != text:
            conf_write(path, new_text)
        try:
            identical = _sha256_file(path) == meta.get("sha256")
        except OSError:
            identical = False
        return "identical" if identical else ("restored" if new_text != text else "unchanged")

    def _restore_priorities(self, data: dict) -> int:
        n = 0
        for pid_s, rec in (data.get("process_priority") or {}).items():
            try:
                proc = psutil.Process(int(pid_s))
                if abs(proc.create_time() - float(rec.get("create_time", 0))) >= 1.0:
                    continue
                target = int(rec.get("priority", NORMAL_PRIORITY))
                target = target if target in ALLOWED_PRIORITIES else NORMAL_PRIORITY
                if int(proc.nice()) != target:
                    self._safe_set_priority(proc, target)
                    n += 1
            except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, TypeError, OSError):
                continue
        return n

    def restore_backup(self):
        """Mengembalikan SELURUH nilai dari backup/restore_point.json ke kondisi awal."""
        guard = self._license_guard()
        if guard:
            return guard
        try:
            with self._lock:
                if not os.path.isfile(self._backup_file):
                    return {"status": "error", "message": "Belum ada file backup. Buat backup terlebih dahulu."}
                try:
                    with open(self._backup_file, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if not isinstance(data, dict) or not isinstance(data.get("registry"), dict):
                        raise ValueError("struktur restore_point.json tidak valid")
                except (OSError, ValueError) as e:
                    self.add_log("Error", f"restore_point.json tidak bisa dibaca: {e}", "error")
                    return {"status": "error", "message": f"restore_point.json rusak / tidak terbaca: {e}"}

                rep = {"registry_restored": 0, "registry_unchanged": 0, "denied": [], "failed": [],
                       "power": "unchanged", "configs": {}, "priorities": 0}
                for kid, entry in data["registry"].items():
                    st = self._restore_reg_entry(entry)
                    if st == "restored":
                        rep["registry_restored"] += 1
                    elif st == "unchanged":
                        rep["registry_unchanged"] += 1
                    elif st == "denied":
                        rep["denied"].append(kid)
                    elif st == "failed":
                        rep["failed"].append(kid)
                self._apply_live_input_from_registry(data.get("live_input"))
                try:
                    rep["power"] = self._restore_power(data)
                    if rep["power"] == "failed":
                        rep["failed"].append("power_plan")
                except Exception as e:  # noqa: BLE001
                    rep["failed"].append(f"power_plan: {e}")
                for path, meta in (data.get("emulator_configs") or {}).items():
                    try:
                        rep["configs"][path] = self._restore_conf(path, meta)
                    except PermissionError:
                        rep["denied"].append(path)
                    except OSError as e:
                        rep["failed"].append(f"{path}: {e}")
                rep["priorities"] = self._restore_priorities(data)
                if (self._state.get("enabled_modules") or {}).get("cpu_anti_stutter"):
                    run_cmd(["powercfg", "/setacvalueindex", "scheme_current", "sub_processor", "CPMINCORES", "5"], timeout=10)
                    run_cmd(["powercfg", "/setdcvalueindex", "scheme_current", "sub_processor", "CPMINCORES", "5"], timeout=10)
                    run_cmd(["powercfg", "/setactive", "scheme_current"], timeout=10)
                self._release_timer()
                self._state["emu_priority"] = False
                self._state["enabled_modules"] = {}
                self._boost_attempted.clear()
                self._state["active_regedit_tweak"] = None
                self._save_state()
                data["restored"] = True
                data["last_restored_at"] = _now_iso()
                self._save_backup(data)

            parts = [f"{rep['registry_restored']} nilai registry dikembalikan",
                     f"{rep['registry_unchanged']} sudah sesuai", f"power plan: {rep['power']}"]
            if rep["configs"]:
                parts.append("config emulator: " + ", ".join(sorted(set(rep["configs"].values()))))
            if rep["denied"] or rep["failed"]:
                msg = ("Pemulihan sebagian: " + "; ".join(parts) +
                       f". {len(rep['denied'])} item butuh hak Administrator, {len(rep['failed'])} gagal.")
                self.add_log("Restore", msg, "warn")
                return {"status": "partial", "message": msg, "report": rep}
            msg = "Pengaturan baku berhasil dipulihkan: " + "; ".join(parts) + "."
            self.add_log("Restore", msg, "ok")
            return {"status": "ok", "message": msg, "report": rep}
        except Exception as e:  # noqa: BLE001
            self.add_log("Error", f"Gagal memulihkan backup: {e}", "error")
            return {"status": "error", "message": f"Gagal memulihkan backup: {e}"}

    # ================================================================ TWEAK PRIMITIVES
    def _apply_reg_tweaks(self, items) -> dict:
        """Mencatat nilai asli ke backup TERLEBIH DAHULU, baru menulis registry."""
        self._require_backup(extra_items=items)
        res = {"written": 0, "denied": [], "failed": []}
        for root, path, name, value, typ in items:
            try:
                reg_write(root, path, name, value, typ)
                res["written"] += 1
            except PermissionError:
                res["denied"].append(reg_id(root, path, name))
            except OSError as e:
                res["failed"].append(f"{reg_id(root, path, name)}: {e}")
        return res

    def _conf_set(self, path: str, updates: dict):
        self._require_backup(conf_keys={path: list(updates)})
        text = conf_read(path)
        new_text, eol_added = conf_apply(text, updates)
        if new_text != text:
            conf_write(path, new_text)
        if eol_added:
            with self._lock:
                data = self._load_backup()
                if data and path in data.get("emulator_configs", {}):
                    data["emulator_configs"][path]["eol_added"] = True
                    self._save_backup(data)

    def _release_timer(self):
        if not self._timer_held:
            return
        try:
            Native.timer_set(self._timer_units, False)
        except Exception:  # noqa: BLE001
            pass
        self._timer_held = False

    @staticmethod
    def _reg_result_status(res: dict, what: str):
        if res["denied"] and not res["written"]:
            return "admin_required", f"{what}: butuh hak Administrator. Klik 'Jalankan sebagai Admin'."
        if res["denied"] or res["failed"]:
            return "partial", f"{what}: {res['written']} nilai diterapkan, {len(res['denied']) + len(res['failed'])} gagal."
        return "ok", f"{what}: {res['written']} nilai diterapkan."

    # ================================================================ MODULE HANDLERS
    def _mod_gpu_profile(self, en):
        gpu = self._hw_get("gpu", self._detect_gpu)
        if en:
            st, msg = self._reg_result_status(self._apply_reg_tweaks(self._items_for("gpu_profile")), "Profil GPU")
            return st, f"{msg} Profil vendor {gpu['vendor']} ({gpu['name']})."
        r = self._restore_reg_items(self._items_for("gpu_profile"))
        return ("ok" if not r["denied"] else "partial"), f"Profil GPU dikembalikan ({r['restored']} nilai)."

    def _mod_gpu_hags(self, en):
        if en:
            st, msg = self._reg_result_status(self._apply_reg_tweaks(self._items_for("gpu_hags")), "HAGS")
            return st, msg + (" Restart PC untuk mengaktifkan." if st == "ok" else "")
        r = self._restore_reg_items(self._items_for("gpu_hags"))
        if r["denied"]:
            return "admin_required", "Mengembalikan HAGS butuh hak Administrator."
        return "ok", "HAGS dikembalikan ke nilai asli. Restart PC untuk menerapkan."

    def _mod_gpu_pref_emulator(self, en):
        items = self._items_for("gpu_pref_emulator")
        if not items:
            return "error", "HD-Player.exe tidak ditemukan."
        if en:
            return self._reg_result_status(self._apply_reg_tweaks(items), "Preferensi GPU emulator")
        r = self._restore_reg_items(items)
        return "ok", f"Preferensi GPU emulator dikembalikan ({r['restored']} nilai)."

    def _mod_ff_smooth_frame(self, en):
        items = self._items_for("ff_smooth_frame")
        if en:
            st, msg = self._reg_result_status(self._apply_reg_tweaks(items), "Free Fire Smooth Frame Pacing (Universal)")
            return st, msg + (" Gameplay lebih mulus & bebas micro-stutter untuk No-GPU/iGPU/Ryzen/GTX/RTX." if st == "ok" else "")
        r = self._restore_reg_items(items)
        return ("admin_required" if r["denied"] else "ok"), f"Pengaturan Frame Pacing dikembalikan ({r['restored']} nilai)."

    def _mod_cpu_anti_stutter(self, en):
        self._require_backup()
        if en:
            ok1, _, err1 = run_cmd(["powercfg", "/setacvalueindex", "scheme_current", "sub_processor", "CPMINCORES", "100"], timeout=10)
            ok2, _, _ = run_cmd(["powercfg", "/setdcvalueindex", "scheme_current", "sub_processor", "CPMINCORES", "100"], timeout=10)
            run_cmd(["powercfg", "/setactive", "scheme_current"], timeout=10)
            if ok1 or ok2:
                return "ok", "CPU Unpark (CPMINCORES=100%) aktif — seluruh core CPU siap tanpa delay/kaku."
            return "error", f"Gagal mengatur CPU Core Parking ({err1.strip() or 'dibatasi sistem'})."
        # Kembalikan ke nilai baku Windows (5% AC / 5% DC) atau power plan asli
        run_cmd(["powercfg", "/setacvalueindex", "scheme_current", "sub_processor", "CPMINCORES", "5"], timeout=10)
        run_cmd(["powercfg", "/setdcvalueindex", "scheme_current", "sub_processor", "CPMINCORES", "5"], timeout=10)
        run_cmd(["powercfg", "/setactive", "scheme_current"], timeout=10)
        return "ok", "CPU Core Parking dikembalikan ke pengelolaan baku Windows."

    def _mod_mouse_raw(self, en):
        items = self._items_for("mouse_raw")
        if en:
            self._require_backup(extra_items=items)
            Native.set_mouse(0, 0, 0, persist=True)  # langsung aktif + tersimpan (REG_SZ) oleh Windows
            res = self._apply_reg_tweaks(items)
            return self._reg_result_status(res, "Mouse acceleration OFF (live)")
        r = self._restore_reg_items(items)
        self._apply_live_input_from_registry()
        live = Native.get_mouse()
        note = " (nilai asli Anda memang tanpa akselerasi)" if live[2] == 0 else ""
        return "ok", f"Mouse acceleration dikembalikan ke kondisi awal{note}."

    def _mod_keyboard_response(self, en):
        items = self._items_for("keyboard_response")
        if en:
            self._require_backup(extra_items=items)
            Native.set_keyboard(0, 31, persist=True)
            return self._reg_result_status(self._apply_reg_tweaks(items), "Respons keyboard maksimal (live)")
        self._restore_reg_items(items)
        self._apply_live_input_from_registry()
        return "ok", "Pengaturan keyboard dikembalikan ke kondisi awal."

    def _mod_emu_priority(self, en):
        self._require_backup()
        self._state["emu_priority"] = bool(en)
        self._save_state()
        if en:
            self._boost_attempted.clear()
        status, msg = self._apply_emu_priority(bool(en))
        if status == "pending":
            return "ok", msg
        if status == "ok":
            self._boost_attempted.update(self._monitor["emulator"].get("pids", []))
            return "ok", msg
        if en and status == "error":
            emu = self._monitor["emulator"]
            pid = emu.get("pid")
            if pid and self._is_admin and os.path.isfile(UNCAP_DLL):
                if not UncapEngine.read_telemetry(pid)["valid"]:
                    UncapEngine.inject_or_arm(pid, 2)
                ok_in, msg_in = UncapEngine.set_priority(pid, True)
                if ok_in:
                    return "ok", msg_in
            return "partial", ("Auto-boost HIGH diaktifkan. BlueStacks memproteksi proses yang sedang berjalan; "
                               "gunakan 'Luncurkan Emulator Boosted' di Profil Emulator agar langsung HIGH.")
        return status, msg

    def _mod_emu_uncap(self, en):
        emu = self._scan_emulator(force=True)
        pid = emu.get("pid")
        if not pid:
            return ("ok" if not en else "error"), ("Emulator tidak berjalan - jalankan BlueStacks/MSI terlebih dahulu."
                                                   if en else "Emulator tidak berjalan.")
        if en:
            ok, msg = UncapEngine.inject_or_arm(pid, 2)
            return ("ok" if ok else "partial"), msg
        ok, msg = UncapEngine.unhook(pid)
        return ("ok" if ok else "error"), msg

    def get_uncap_status(self):
        try:
            emu = self._scan_emulator(force=False)
            pid = emu.get("pid") or 0
            tel = UncapEngine.read_telemetry(pid) if pid else UncapEngine.read_telemetry(0)
            return {"status": "ok", "dll_exists": os.path.isfile(UNCAP_DLL), "pid": pid,
                    "running": bool(emu.get("running")), "telemetry": tel}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def boost_emulator_fps(self, enable=True, multiplier=2):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            if not self._is_admin:
                return {"status": "admin_required",
                        "message": "FPS Uncap Engine butuh hak Administrator. Klik 'Jalankan sebagai Admin'."}
            emu = self._scan_emulator(force=True)
            pid = emu.get("pid")
            if not pid:
                return {"status": "error", "message": "Emulator belum berjalan. Buka BlueStacks/MSI terlebih dahulu."}
            if enable:
                ok, msg = UncapEngine.inject_or_arm(pid, int(multiplier or 2))
                self._state.setdefault("enabled_modules", {})["emu_uncap"] = ok
            else:
                ok, msg = UncapEngine.unhook(pid)
                self._state.setdefault("enabled_modules", {})["emu_uncap"] = False
            self._save_state()
            self.add_log("Emulator", msg, "ok" if ok else "warn")
            return {"status": "ok" if ok else "partial", "message": msg, "telemetry": UncapEngine.read_telemetry(pid)}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def _mod_emu_highfps(self, en):
        paths = self._conf_paths()
        if not paths:
            return "error", "bluestacks.conf tidak ditemukan (emulator tidak terinstal)."
        disp = self._hw_get("display", self._detect_display)
        fps = str(disp.get("rec_max_fps", 120))
        done, denied = [], []
        for path in paths:
            try:
                insts = list(conf_parse(conf_read(path)))
                if en:
                    upd = {}
                    for i in insts:
                        upd[f"bst.instance.{i}.enable_high_fps"] = "1"
                        upd[f"bst.instance.{i}.enable_vsync"] = "0"
                        upd[f"bst.instance.{i}.max_fps"] = fps
                    self._conf_set(path, upd)
                else:
                    data = self._load_backup() or {}
                    meta = (data.get("emulator_configs") or {}).get(path)
                    if meta:
                        keys = [k for k in meta["values"] if k.rsplit(".", 1)[-1] in ("enable_high_fps", "enable_vsync", "max_fps")]
                        self._restore_conf(path, meta, keys)
                done.append(f"{self._emu_family(path)} ({len(insts)} instance)")
            except PermissionError:
                denied.append(path)
        running = self._monitor["emulator"].get("running")
        if denied and not done:
            return "admin_required", "File bluestacks.conf terkunci - butuh hak Administrator."
        msg = (f"High FPS {fps} + VSync off diterapkan: " if en else "Config FPS dikembalikan: ") + ", ".join(done)
        if running:
            msg += ". Tutup & buka ulang emulator agar berlaku."
        return ("partial" if denied else "ok"), msg

    def _mod_power_perf(self, en):
        if not en:
            data = self._load_backup() or {}
            st = self._restore_power(data)
            if data:
                self._save_backup(data)
            return ("ok" if st != "failed" else "error"), f"Power plan dikembalikan ke skema asal ({st})."
        self._require_backup()
        has_battery = False
        try:
            has_battery = psutil.sensors_battery() is not None
        except Exception:  # noqa: BLE001
            pass
        listed = self._power_list()
        order = [POWER_HIGH, POWER_ULTIMATE] if has_battery else [POWER_ULTIMATE, POWER_HIGH]
        for g in order:
            if g in listed:
                ok, _, _ = run_cmd(["powercfg", "/setactive", g], timeout=10)
                if ok:
                    self._power_cache = (0.0, "", "")
                    return "ok", f"Power plan {'Ultimate' if g == POWER_ULTIMATE else 'High'} Performance aktif."
        for g in order:  # skema tersembunyi -> duplikasi resmi via powercfg
            ok, out, _ = run_cmd(["powercfg", "/duplicatescheme", g], timeout=15)
            m = GUID_RE.search(out) if ok else None
            if not m:
                continue
            new = m.group(0).lower()
            with self._lock:
                data = self._load_backup() or {}
                data.setdefault("power", {}).setdefault("created_schemes", []).append(new)
                self._save_backup(data)
            ok, _, _ = run_cmd(["powercfg", "/setactive", new], timeout=10)
            if ok:
                self._power_cache = (0.0, "", "")
                return "ok", f"Power plan {'Ultimate' if g == POWER_ULTIMATE else 'High'} Performance dibuat & aktif."
        return "error", ("Power plan performa tidak tersedia (sistem Modern Standby / dibatasi kebijakan). "
                         "Tidak ada perubahan yang dibuat.")

    def _mod_timer_res(self, en):
        if not en:
            self._release_timer()
            return "ok", "Timer resolution dilepas (kembali dikelola Windows)."
        q = Native.timer_query()
        units = max(5000, int(q["finest_units"]))
        status, cur = Native.timer_set(units, True)
        if status != 0:
            return "error", f"NtSetTimerResolution ditolak (NTSTATUS 0x{status:08X})."
        self._timer_units, self._timer_held = units, True
        return "ok", f"Timer resolution dikunci {cur / 10000:.3f} ms selama aplikasi berjalan."

    def _mod_net_throttle(self, en):
        items = self._items_for("net_throttle")
        if en:
            return self._reg_result_status(self._apply_reg_tweaks(items), "Network throttling OFF")
        r = self._restore_reg_items(items)
        return ("admin_required" if r["denied"] else "ok"), "Network throttling dikembalikan ke nilai asli."

    def _mod_net_nagle(self, en):
        if en:
            items = self._items_for("net_nagle")
            if not items:
                return "error", "Tidak ada adapter jaringan aktif (router/kabel jaringan terputus)."
            st, msg = self._reg_result_status(self._apply_reg_tweaks(items), "Nagle OFF")
            return st, msg + (" Berlaku penuh setelah reconnect jaringan." if st == "ok" else "")
        # Saat menonaktifkan, pulihkan juga adapter yang tercatat di backup meski router sedang dicabut/offline.
        items = list(self._items_for("net_nagle"))
        seen = {(it[0], it[1], it[2]) for it in items}
        data = self._load_backup() or {}
        for entry in (data.get("registry") or {}).values():
            p = str(entry.get("path") or "")
            n = str(entry.get("name") or "")
            if p.startswith(TCPIP_IF_KEY + "\\") and n in ("TcpAckFrequency", "TCPNoDelay"):
                key_tuple = (entry["root"], p, n)
                if key_tuple not in seen:
                    seen.add(key_tuple)
                    items.append((entry["root"], p, n, None, REG_DWORD))
        if not items:
            return "ok", "Tidak ada pengaturan TCP adapter yang perlu dikembalikan."
        r = self._restore_reg_items(items)
        return ("admin_required" if r["denied"] else "ok"), "Pengaturan TCP adapter dikembalikan ke nilai asli."

    def _mod_autostart_bg(self, en):
        run_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        items = self._items_for("autostart_bg")
        if en:
            return self._reg_result_status(self._apply_reg_tweaks(items), "Auto-Start Latar Belakang")
        self._require_backup(extra_items=items)
        reg_delete_value("HKCU", run_path, APP_NAME)
        return "ok", "Auto-Start latar belakang dinonaktifkan."

    # ---------- actions ----------
    def _act_temp_clean(self):
        sys_drive = os.environ.get("SystemDrive", "C:") + os.sep
        win_dir = os.environ.get("SystemRoot", r"C:\Windows")
        local_app = os.environ.get("LOCALAPPDATA", "")
        raw_roots = [
            os.environ.get("TEMP") or tempfile.gettempdir(),
            os.path.join(local_app, "Temp") if local_app else "",
            os.path.join(win_dir, "Temp"),
            os.path.join(win_dir, "Prefetch"),
            os.path.join(win_dir, "SoftwareDistribution", "Download"),
            os.path.join(local_app, "CrashDumps") if local_app else "",
            os.path.join(local_app, "D3DSCache") if local_app else "",
            os.path.join(local_app, "NVIDIA", "DXCache") if local_app else "",
            os.path.join(local_app, "AMD", "DxCache") if local_app else "",
        ]
        roots, seen = [], set()
        for r in raw_roots:
            if not r:
                continue
            rp = os.path.realpath(r)
            nc = os.path.normcase(rp)
            if nc not in seen and len(rp) >= 8 and os.path.isdir(rp):
                seen.add(nc)
                roots.append(rp)
        if not roots:
            return "error", "Folder temp/cache Disk C tidak ditemukan."

        bundle_nc = os.path.normcase(os.path.realpath(BUNDLE_DIR))
        protected_dirs = {bundle_nc}
        for pdir in (os.environ.get("IHSANNX1_WEBVIEW_CACHE"),
                     os.path.join(local_app, "IHSANNX1") if local_app else ""):
            if pdir:
                try:
                    protected_dirs.add(os.path.normcase(os.path.realpath(pdir)))
                except OSError:
                    pass
        protected_prefixes = ("_mei", "ihsannx1_rt", "ebwebview", "webview2", "pywebview", "ccboot", "icafe", "gcafe", "smartbilling")
        removed = skipped = 0
        freed = 0
        for root in roots:
            all_dirs = []
            for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
                keep = []
                for d in dirnames:
                    full = os.path.join(dirpath, d)
                    dl = d.lower()
                    if os.path.normcase(os.path.realpath(full)) in protected_dirs or dl.startswith(protected_prefixes):
                        continue
                    try:
                        st = os.lstat(full)
                        if getattr(st, "st_file_attributes", 0) & 0x400 or os.path.islink(full):
                            continue
                        keep.append(d)
                    except OSError:
                        continue
                dirnames[:] = keep
                all_dirs.append(dirpath)
                for fn in filenames:
                    fp = os.path.join(dirpath, fn)
                    try:
                        st = os.lstat(fp)
                        if os.path.islink(fp):
                            continue
                        try:
                            os.chmod(fp, stat.S_IWRITE)
                        except OSError:
                            pass
                        os.remove(fp)
                        removed += 1
                        freed += st.st_size
                    except OSError:
                        skipped += 1
            for d in reversed(all_dirs):
                if d == root:
                    continue
                try:
                    if not os.listdir(d):
                        os.rmdir(d)
                except OSError:
                    pass
        # Kosongkan Recycle Bin secara permanen (SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND = 0x7)
        if IS_WINDOWS:
            try:
                ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x00000007)
            except Exception:  # noqa: BLE001
                pass
        try:
            free_gb = shutil.disk_usage(sys_drive).free / 1024 ** 3
            disk_note = f" Ruang kosong {sys_drive} kini {free_gb:.1f} GB."
        except OSError:
            disk_note = ""
        return "ok", (f"Disk C dibersihkan permanen: {removed} file dihapus ({freed / 1024 ** 2:.1f} MB) + Recycle Bin, "
                     f"{skipped} sedang dipakai/dilewati.{disk_note}")

    def _mod_aim_curve(self, en):
        items = self._items_for("aim_curve")
        if en:
            self._require_backup(extra_items=items)
            Native.set_mouse(0, 0, 0, persist=True)
            res = self._apply_reg_tweaks(items)
            return self._reg_result_status(res, "Linear Aim Curve 1:1 aktif")
        r = self._restore_reg_items(items)
        self._apply_live_input_from_registry()
        return "ok", f"Kurva mouse dikembalikan ke kondisi awal ({r['restored']} nilai)."

    def _mod_reg_input_queue(self, en):
        items = self._items_for("reg_input_queue")
        if en:
            st, msg = self._reg_result_status(self._apply_reg_tweaks(items), "Mouse & Keyboard Queue Size (20)")
            return st, msg + (" Restart PC untuk menerapkan penuh." if st == "ok" else "")
        r = self._restore_reg_items(items)
        return ("admin_required" if r["denied"] else "ok"), "Queue Size dikembalikan ke kondisi awal. Restart PC."

    def _mod_reg_priority_sep(self, en):
        items = self._items_for("reg_priority_sep")
        if en:
            st, msg = self._reg_result_status(self._apply_reg_tweaks(items), "Win32PrioritySeparation & PowerThrottling Off")
            return st, msg + (" Restart PC disarankan." if st == "ok" else "")
        r = self._restore_reg_items(items)
        return ("admin_required" if r["denied"] else "ok"), "PrioritySeparation & PowerThrottling dikembalikan."

    def _mod_reg_games_sched(self, en):
        items = self._items_for("reg_games_sched")
        if en:
            return self._reg_result_status(self._apply_reg_tweaks(items), "MMCSS Games GPU & CPU Priority")
        r = self._restore_reg_items(items)
        return ("admin_required" if r["denied"] else "ok"), "MMCSS Games Priority dikembalikan ke kondisi awal."

    def _act_emu_mem_trim(self):
        emu = self._scan_emulator(force=True)
        if not emu.get("running"):
            return "error", "Emulator belum berjalan. Buka BlueStacks/MSI terlebih dahulu."
        if not IS_WINDOWS:
            return "error", "Hanya untuk Windows."
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.SetProcessWorkingSetSize.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        trimmed, denied = 0, 0
        for pid in emu.get("pids", []):
            h = k32.OpenProcess(0x0100 | 0x0400, 0, int(pid))
            if not h:
                denied += 1
                continue
            try:
                if k32.SetProcessWorkingSetSize(h, ctypes.c_size_t(-1).value, ctypes.c_size_t(-1).value):
                    trimmed += 1
                else:
                    denied += 1
            finally:
                k32.CloseHandle(h)
        if trimmed:
            return "ok", f"Memori emulator distabilkan pada {trimmed} proses (anti-stutter)."
        return "ok", "Proses emulator dilindungi BstkProtect; gunakan FPS Uncap Engine atau Restart Emulator jika terasa berat."

    def _act_emu_cache(self):
        emu = self._scan_emulator(force=True)
        if emu["running"]:
            return "error", "Tutup emulator terlebih dahulu sebelum membersihkan cache."
        roots = []
        for fam in EMU_FAMILIES:
            roots += [os.path.join(PROGRAM_DATA, fam), os.path.join(os.environ.get("LOCALAPPDATA", ""), fam)]
        targets = []

        def collect(d, depth):
            if depth > 7:
                return
            try:
                for e in os.scandir(d):
                    if e.is_dir(follow_symlinks=False):
                        if e.name.lower() == "qmlcache":
                            targets.append(e.path)
                        else:
                            collect(e.path, depth + 1)
            except OSError:
                pass

        for r in roots:
            if r and os.path.isdir(r):
                collect(r, 0)
        if not targets:
            return "ok", "Tidak ada cache QML emulator yang perlu dibersihkan."
        freed = removed = locked = 0
        for t in targets:
            for dp, _, files in os.walk(t, followlinks=False):
                for fn in files:
                    fp = os.path.join(dp, fn)
                    try:
                        sz = os.path.getsize(fp)
                        os.remove(fp)
                        freed += sz
                        removed += 1
                    except OSError:
                        locked += 1
        return "ok", f"Cache QML dibersihkan: {removed} file ({freed / 1024 ** 2:.1f} MB) dari {len(targets)} folder" + (
            f", {locked} terkunci." if locked else ".")

    # ================================================================ MODULE API
    def _module_support(self, mid: str) -> dict:
        mod = MODULE_INDEX[mid]
        sup, reason = True, ""
        try:
            gpu = self._hw.get("gpu") or {"vendor": "GENERIC", "hags_capable": False, "hybrid": False, "name": "-"}
            osi = self._hw.get("os") or self._hw_get("os", self._detect_os)
            emu = self._monitor["emulator"]
            if not IS_WINDOWS:
                sup, reason = False, "Hanya untuk Windows"
            elif mid == "gpu_hags":
                if gpu["vendor"] == "GENERIC":
                    sup, reason = False, "GPU tidak teridentifikasi - HAGS tidak dipaksakan"
                elif osi.get("build", 0) < 19041:
                    sup, reason = False, "Butuh Windows 10 2004 (build 19041) atau lebih baru"
                elif not gpu["hags_capable"]:
                    sup, reason = False, f"{gpu['name']} tidak mendukung HAGS"
            elif mid == "gpu_pref_emulator":
                if not self._emu_exe_candidates(emu):
                    sup, reason = False, "HD-Player.exe tidak ditemukan"
            elif mid == "ff_smooth_frame":
                pass
            elif mid == "cpu_anti_stutter":
                pass
            elif mid == "emu_highfps":
                if not self._conf_paths():
                    sup, reason = False, "bluestacks.conf tidak ditemukan"
            elif mid == "emu_cache":
                if not emu.get("installed") and not self._conf_paths():
                    sup, reason = False, "Emulator tidak terinstal"
            elif mid == "emu_uncap":
                if not os.path.isfile(UNCAP_DLL):
                    sup, reason = False, "UncapEngine.dll tidak ditemukan"
                elif not emu.get("running"):
                    sup, reason = False, "Jalankan emulator terlebih dahulu"
            elif mid == "emu_mem_trim":
                if not emu.get("running"):
                    sup, reason = False, "Jalankan emulator terlebih dahulu"
            elif mid == "emu_priority":
                if not emu.get("running"):
                    reason = "Menunggu emulator berjalan"
            elif mid == "net_throttle":
                is_dl, dl_name = self._detect_diskless()
                if is_dl:
                    sup, reason = False, f"Dinonaktifkan otomatis pada PC Diskless ({dl_name}) demi mencegah crash jaringan"
            elif mid == "net_nagle":
                is_dl, dl_name = self._detect_diskless()
                if is_dl:
                    sup, reason = False, f"Dinonaktifkan otomatis pada PC Diskless ({dl_name}) demi mencegah crash LAN/iSCSI"
                elif not self._active_interfaces():
                    sup, reason = False, "Tidak ada adapter jaringan aktif (mode offline / router terputus)"
        except Exception as e:  # noqa: BLE001
            sup, reason = False, f"Pemeriksaan gagal: {e}"
        return {"supported": sup, "reason": reason, "needs_admin": bool(mod["admin"] and not self._is_admin)}

    def _probe(self, mid: str) -> bool:
        try:
            if mid == "gpu_profile":
                return (reg_value("HKCU", r"Software\Microsoft\GameBar", "AutoGameModeEnabled") == 1
                        and reg_value("HKCU", r"System\GameConfigStore", "GameDVR_Enabled") == 0
                        and reg_value("HKCU", r"Software\Microsoft\Windows\CurrentVersion\GameDVR", "AppCaptureEnabled") == 0)
            if mid == "gpu_hags":
                return reg_value("HKLM", r"SYSTEM\CurrentControlSet\Control\GraphicsDrivers", "HwSchMode") == 2
            if mid == "gpu_pref_emulator":
                return any("GpuPreference=2" in str(reg_value("HKCU", GPU_PREF_KEY, e, ""))
                           for e in self._emu_exe_candidates())
            if mid == "ff_smooth_frame":
                return (reg_value("HKLM", r"SOFTWARE\Microsoft\Windows\DWM", "OverlayTestMode") == 5
                        and reg_value("HKCU", r"System\GameConfigStore", "GameDVR_FSEBehaviorMode") == 2)
            if mid == "cpu_anti_stutter":
                return bool((self._state.get("enabled_modules") or {}).get("cpu_anti_stutter"))
            if mid == "mouse_raw":
                return Native.get_mouse()[2] == 0
            if mid == "aim_curve":
                return (Native.get_mouse()[2] == 0
                        and reg_value("HKCU", MOUSE_KEY, "SmoothMouseXCurve") == LINEAR_MOUSE_X)
            if mid == "keyboard_response":
                return Native.get_keyboard() == (0, 31)
            if mid == "reg_input_queue":
                return (reg_value("HKLM", r"SYSTEM\CurrentControlSet\Services\mouclass\Parameters", "MouseDataQueueSize") == 20
                        and reg_value("HKLM", r"SYSTEM\CurrentControlSet\Services\kbdclass\Parameters", "KeyboardDataQueueSize") == 20)
            if mid == "reg_priority_sep":
                return (reg_value("HKLM", r"SYSTEM\CurrentControlSet\Control\PriorityControl", "Win32PrioritySeparation") == 0x26
                        and reg_value("HKLM", r"SYSTEM\CurrentControlSet\Control\Power\PowerThrottling", "PowerThrottlingOff") == 1)
            if mid == "reg_games_sched":
                return reg_value("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile\Tasks\Games",
                                 "GPU Priority") == 8
            if mid == "emu_priority":
                emu = self._monitor["emulator"]
                if emu.get("running") and emu.get("priority") is not None:
                    return emu["priority"] in (HIGH_PRIORITY, ABOVE_NORMAL_PRIORITY)
                return bool(self._state.get("emu_priority"))
            if mid == "emu_highfps":
                paths = self._conf_paths()
                if not paths:
                    return False
                for p in paths:
                    inst = conf_parse(conf_read(p))
                    if not inst or not all(v.get("enable_high_fps") == "1" and v.get("enable_vsync") == "0"
                                           for v in inst.values()):
                        return False
                return True
            if mid == "emu_uncap":
                pid = (self._monitor["emulator"] or {}).get("pid") or 0
                tel = UncapEngine.read_telemetry(pid)
                return bool(tel["valid"] and (tel["hooked"] or tel["armed"]))
            if mid == "power_perf":
                cur = self._power_active()[0]
                data = self._backup_brief()
                created = []
                if data.get("exists"):
                    created = ((self._load_backup() or {}).get("power") or {}).get("created_schemes", [])
                return bool(cur) and (cur in (POWER_ULTIMATE, POWER_HIGH) or cur in created)
            if mid == "timer_res":
                return self._timer_held
            if mid == "net_throttle":
                return reg_value("HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Multimedia\SystemProfile",
                                 "NetworkThrottlingIndex") == 0xFFFFFFFF
            if mid == "net_nagle":
                ifs = self._active_interfaces()
                return bool(ifs) and all(
                    reg_value("HKLM", TCPIP_IF_KEY + "\\" + g, "TcpAckFrequency") == 1
                    and reg_value("HKLM", TCPIP_IF_KEY + "\\" + g, "TCPNoDelay") == 1 for g in ifs)
            if mid == "autostart_bg":
                return bool(reg_value("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run", APP_NAME))
        except Exception:  # noqa: BLE001
            return False
        return False

    def _is_module_active(self, mid: str, sup: dict) -> bool:
        if not sup.get("supported"):
            return False
        enabled_map = self._state.get("enabled_modules") or {}
        if not enabled_map.get(mid, False):
            return False
        return True if mid == "emu_priority" else self._probe(mid)

    def get_modules(self):
        try:
            mods = []
            for m in MODULES:
                sup = self._module_support(m["id"])
                active = self._is_module_active(m["id"], sup) if m["type"] == "toggle" else False
                mods.append({**m, **sup, "active": active})
            gpu = self._hw.get("gpu") or {}
            return {"status": "ok", "modules": mods, "is_admin": self._is_admin,
                    "active_count": sum(1 for x in mods if x["active"]),
                    "toggle_count": sum(1 for x in mods if x["type"] == "toggle"),
                    "gpu_profile": self._gpu_profile_text(gpu) if gpu else "-"}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e), "modules": []}

    def toggle_module(self, module_id, enabled):
        guard = self._license_guard()
        if guard:
            return guard
        mod = MODULE_INDEX.get(str(module_id))
        if not mod:
            return {"status": "error", "message": f"Modul tidak dikenal: {module_id}"}
        if mod["type"] == "action":
            return self.run_action(module_id) if enabled else {"status": "ok", "module": module_id, "enabled": False}
        enabled = bool(enabled)
        try:
            sup = self._module_support(module_id)
            if enabled and not sup["supported"]:
                msg = f"{mod['title']}: tidak didukung - {sup['reason']}."
                self.add_log("Modul", msg, "warn")
                return {"status": "unsupported", "module": module_id, "enabled": False, "message": msg}
            if sup["needs_admin"]:
                msg = f"{mod['title']} butuh hak Administrator. Klik 'Jalankan sebagai Admin' di sidebar."
                self.add_log("Hak Akses", msg, "warn")
                return {"status": "admin_required", "module": module_id,
                        "enabled": self._is_module_active(module_id, sup), "message": msg}
            handler = getattr(self, f"_mod_{module_id}")
            status, msg = handler(enabled)
            if status in ("ok", "partial"):
                self._state.setdefault("enabled_modules", {})[module_id] = enabled
                self._save_state()
        except BackupError as e:
            status, msg = "error", str(e)
        except PermissionError as e:
            status, msg = "admin_required", f"{mod['title']}: akses ditolak ({e}). Jalankan sebagai Administrator."
        except FriendlyError as e:
            status, msg = "error", str(e)
        except (OSError, ValueError, psutil.Error) as e:
            status, msg = "error", f"{mod['title']}: {e}"
        except Exception as e:  # noqa: BLE001
            status, msg = "error", f"{mod['title']}: kesalahan tak terduga ({e})"
        level = {"ok": "ok", "partial": "warn", "admin_required": "warn"}.get(status, "error")
        self.add_log(self._cat_label(mod["category"]), msg, level)
        sup_now = self._module_support(module_id)
        return {"status": status, "module": module_id, "enabled": self._is_module_active(module_id, sup_now),
                "message": msg}

    @staticmethod
    def _cat_label(cat: str) -> str:
        return {"gpu": "GPU & Display", "input": "Input & DPI", "emulator": "Emulator", "netos": "Jaringan & OS"}.get(cat, cat)

    def run_action(self, action_id):
        guard = self._license_guard()
        if guard:
            return guard
        mod = MODULE_INDEX.get(str(action_id))
        if not mod or mod["type"] != "action":
            return {"status": "error", "message": f"Aksi tidak dikenal: {action_id}"}
        try:
            sup = self._module_support(action_id)
            if not sup["supported"]:
                return {"status": "unsupported", "message": f"{mod['title']}: {sup['reason']}"}
            status, msg = getattr(self, f"_act_{action_id}")()
        except Exception as e:  # noqa: BLE001
            status, msg = "error", f"{mod['title']}: {e}"
        self.add_log(self._cat_label(mod["category"]), msg, "ok" if status == "ok" else "warn")
        return {"status": status, "module": action_id, "message": msg}

    def optimize_all(self):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            ok, msg = self._ensure_backup()
            if not ok:
                return {"status": "error", "message": msg}
            applied, skipped, failed = [], [], []
            for mid in OPTIMIZE_ALL_ORDER:
                mod = MODULE_INDEX[mid]
                sup = self._module_support(mid)
                if not sup["supported"]:
                    skipped.append(f"{mod['title']} ({sup['reason']})")
                    continue
                if sup["needs_admin"]:
                    skipped.append(f"{mod['title']} (butuh Admin)")
                    continue
                if mod["type"] == "toggle" and self._is_module_active(mid, sup):
                    applied.append(mod["title"])
                    continue
                r = self.run_action(mid) if mod["type"] == "action" else self.toggle_module(mid, True)
                (applied if r.get("status") in ("ok", "partial") else failed).append(mod["title"])
            msg = (f"Optimasi Penuh selesai: {len(applied)} modul aktif, {len(skipped)} dilewati, "
                   f"{len(failed)} gagal.")
            self.add_log("Optimasi Penuh", msg, "ok" if not failed else "warn")
            return {"status": "ok" if not failed else "partial", "message": msg, "applied": applied,
                    "skipped": skipped, "failed": failed}
        except Exception as e:  # noqa: BLE001
            self.add_log("Error", f"Optimasi penuh gagal: {e}", "error")
            return {"status": "error", "message": str(e)}

    # ================================================================ KALIBRASI DPI
    def get_calibration(self):
        try:
            disp = self._hw_get("display", self._detect_display)
            mouse = {"speed": None, "accel": None, "thresholds": None}
            try:
                t1, t2, acc = Native.get_mouse()
                mouse = {"speed": Native.get_mouse_speed(), "accel": acc != 0, "thresholds": [t1, t2], "accel_raw": acc}
            except Exception as e:  # noqa: BLE001
                mouse["error"] = str(e)
            kb = {}
            try:
                d, s = Native.get_keyboard()
                kb = {"delay": d, "speed": s}
            except Exception as e:  # noqa: BLE001
                kb = {"error": str(e)}
            inst_rows = []
            for path in self._conf_paths():
                try:
                    for name, kv in sorted(conf_parse(conf_read(path)).items()):
                        inst_rows.append({"conf": path, "family": self._emu_family(path), "instance": name,
                                          "dpi": kv.get("dpi", "-"),
                                          "resolution": f"{kv.get('fb_width', '?')}x{kv.get('fb_height', '?')}"})
                except OSError:
                    continue
            mult = WINDOWS_SENS_MULTIPLIER.get(mouse.get("speed") or 10, 1.0)
            return {"status": "ok", "display": disp, "mouse": mouse, "keyboard": kb, "instances": inst_rows,
                    "multiplier": mult, "multipliers": WINDOWS_SENS_MULTIPLIER,
                    "emulator_running": bool(self._monitor["emulator"].get("running"))}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def apply_dpi_calibration(self, mouse_sens, emu_dpi=None, disable_accel=True):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            sens = int(mouse_sens)
            dpi = int(emu_dpi) if emu_dpi not in (None, "", 0) else None
        except (TypeError, ValueError):
            return {"status": "error", "message": "Nilai sensitivitas / DPI tidak valid."}
        if not 1 <= sens <= 20:
            return {"status": "error", "message": "Sensitivitas mouse harus 1-20."}
        if dpi is not None and not 120 <= dpi <= 640:
            return {"status": "error", "message": "DPI emulator harus 120-640."}
        try:
            items = self._items_for("calibration") + (self._items_for("mouse_raw") if disable_accel else [])
            conf_keys = {}
            if dpi is not None:
                for path in self._conf_paths():
                    try:
                        conf_keys[path] = [f"bst.instance.{i}.dpi" for i in conf_parse(conf_read(path))]
                    except OSError:
                        continue
            self._require_backup(extra_items=items, conf_keys=conf_keys)
            Native.set_mouse_speed(sens, persist=True)
            reg_write("HKCU", MOUSE_KEY, "MouseSensitivity", str(sens), REG_SZ)
            parts = [f"Sensitivitas pointer {sens}/20 (x{WINDOWS_SENS_MULTIPLIER[sens]}) aktif"]
            if disable_accel:
                Native.set_mouse(0, 0, 0, persist=True)
                for root, path, name, val, typ in STATIC_REG_TWEAKS["mouse_raw"]:
                    reg_write(root, path, name, val, typ)
                parts.append("akselerasi OFF")
            updated, denied = 0, []
            for path, keys in conf_keys.items():
                try:
                    if keys:
                        self._conf_set(path, {k: str(dpi) for k in keys})
                        updated += len(keys)
                except PermissionError:
                    denied.append(path)
            if dpi is not None:
                if updated:
                    parts.append(f"DPI emulator {dpi} pada {updated} instance")
                elif not conf_keys:
                    parts.append(f"profil {dpi} DPI disimpan (emulator tidak terdeteksi di path default)")
                if self._monitor["emulator"].get("running") and updated:
                    parts.append("buka ulang emulator agar DPI berlaku")
            else:
                parts.append("DPI & resolusi emulator pengguna dipertahankan")
            status = "ok"
            if denied:
                status = "partial"
                parts.append(f"{len(denied)} config butuh Administrator")
            msg = "Kalibrasi: " + ", ".join(parts) + "."
            self.add_log("Kalibrasi DPI", msg, "ok" if status == "ok" else "warn")
            return {"status": status, "message": msg}
        except BackupError as e:
            return {"status": "error", "message": str(e)}
        except Exception as e:  # noqa: BLE001
            self.add_log("Error", f"Gagal kalibrasi DPI: {e}", "error")
            return {"status": "error", "message": f"Gagal kalibrasi DPI: {e}"}

    def apply_recommended_calibration(self):
        disp = self._hw_get("display", self._detect_display)
        # Hanya menyelaraskan Mouse Windows (10/20 + accel OFF) tanpa mengubah resolusi/DPI emulator milik pengguna.
        return self.apply_dpi_calibration(disp.get("rec_mouse_sens", 10), None, True)

    # ================================================================ AIM & REGEDIT
    @staticmethod
    def _recommend_mouse_dpi(emu_w: int, emu_h: int, emu_dpi: int) -> dict:
        """Menghitung saran Mouse Hardware DPI berdasarkan resolusi & DPI emulator pengguna (tanpa sensi FF)."""
        if emu_h >= 1400 or emu_dpi >= 440:
            rec_dpi, rng = 800, "800 - 1000 DPI"
            note = "Resolusi/DPI emulator tinggi: 800-1000 DPI menjaga drag vertikal ke kepala tetap konsisten tanpa pixel skipping."
        elif emu_h >= 1000 or emu_dpi >= 320:
            rec_dpi, rng = 800, "600 - 800 DPI"
            note = "Resolusi FullHD/Ultrawide: 600-800 DPI dengan Windows 10/20 (1:1) ideal untuk kontrol drag presisi."
        else:
            rec_dpi, rng = 600, "400 - 600 DPI"
            note = "Resolusi 720p/rendah: 400-600 DPI mencegah aim terlalu liar saat drag cepat."
        return {"recommended_mouse_dpi": rec_dpi, "range": rng, "note": note}

    def get_aim_status(self):
        try:
            cal = self.get_calibration()
            disp = cal.get("display", {})
            insts = cal.get("instances", [])
            emu_w, emu_h, emu_dpi = disp.get("width", 1920), disp.get("height", 1080), disp.get("rec_emu_dpi", 320)
            if insts:
                res_s = str(insts[0].get("resolution", ""))
                if "x" in res_s and "?" not in res_s:
                    w_s, h_s = res_s.split("x", 1)
                    emu_w, emu_h = int(w_s), int(h_s)
                if str(insts[0].get("dpi", "")).isdigit():
                    emu_dpi = int(insts[0]["dpi"])
            rec = self._recommend_mouse_dpi(emu_w, emu_h, emu_dpi)
            en_map = self._state.get("enabled_modules") or {}
            active = bool(en_map.get("mouse_raw") and en_map.get("aim_curve") and en_map.get("keyboard_response"))
            return {
                "status": "ok",
                "active": active,
                "mouse_raw": bool(en_map.get("mouse_raw")),
                "aim_curve": bool(en_map.get("aim_curve")),
                "keyboard_response": bool(en_map.get("keyboard_response")),
                "emu_resolution": f"{emu_w}x{emu_h}",
                "emu_dpi": emu_dpi,
                "mouse": cal.get("mouse", {}),
                "keyboard": cal.get("keyboard", {}),
                "advisor": rec,
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def apply_aim_preset(self, emu_width=None, emu_height=None, emu_dpi=None):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            ok, msg = self._ensure_backup()
            if not ok:
                return {"status": "error", "message": msg}
            for mid in ("mouse_raw", "aim_curve", "keyboard_response"):
                self.toggle_module(mid, True)
            # Set Windows pointer speed ke 10/20 (1:1 raw) tanpa menyentuh DPI emulator kecuali pengguna memilih manual
            Native.set_mouse_speed(10, persist=True)
            reg_write("HKCU", MOUSE_KEY, "MouseSensitivity", "10", REG_SZ)
            msg_out = "Aim Settings aktif: Raw Input 1:1, Linear Curve (drag-to-head), Keyboard Delay 0, Pointer 10/20."
            self.add_log("Aim Settings", msg_out, "ok")
            return {"status": "ok", "message": msg_out, "aim": self.get_aim_status()}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def get_regedit_status(self):
        try:
            active_id = self._state.get("active_regedit_tweak")
            items = []
            for tw in MOUSE_REGEDIT_TWEAKS:
                active = bool(active_id and tw["id"] == active_id)
                items.append({
                    "id": tw["id"],
                    "group": tw["group"],
                    "title": tw["title"],
                    "badge": tw["badge"],
                    "desc": tw["desc"],
                    "saran_dpi": tw["saran_dpi"],
                    "saran_x": tw["saran_x"],
                    "saran_y": tw["saran_y"],
                    "saran_catatan": tw["saran_catatan"],
                    "active": active,
                })
            return {
                "status": "ok",
                "is_admin": self._is_admin,
                "active_count": sum(1 for x in items if x["active"]),
                "active_id": active_id,
                "pointer_speed": reg_value("HKCU", MOUSE_KEY, "MouseSensitivity", "10"),
                "items": items,
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e), "items": []}

    def run_regedit_tweaks(self, tweak_id=None):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            ok, msg = self._ensure_backup()
            if not ok:
                return {"status": "error", "message": msg}
            target_id = tweak_id or "mouse_reg_16458"
            tw = next((x for x in MOUSE_REGEDIT_TWEAKS if x["id"] == target_id), None)
            if tw is None:
                return {"status": "error", "message": f"Regedit tweak '{target_id}' tidak dikenal."}
            for h, p, n, v, t in tw["specs"]:
                reg_write(h, p, n, v, t)
            if IS_WINDOWS:
                try:
                    if any(n == "MouseSpeed" for _, _, n, _, _ in tw["specs"]):
                        Native.set_mouse(0, 0, 0, persist=True)
                    if tw.get("live_speed") is not None:
                        Native.set_mouse_speed(int(tw["live_speed"]), persist=True)
                except Exception:  # noqa: BLE001
                    pass
            self._state["active_regedit_tweak"] = tw["id"]
            self._save_state()
            msg_out = f"{tw['title']} berhasil dijalankan & dibackup. Saran DPI: {tw['saran_dpi']} | Saran X/Y: {tw['saran_x']} / {tw['saran_y']}."
            self.add_log("Regedit Cursor & Mouse", msg_out, "ok")
            return {
                "status": "ok",
                "message": msg_out,
                "tweak_id": tw["id"],
                "restart_recommended": False,
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def restart_pc(self):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            if not IS_WINDOWS:
                return {"status": "error", "message": "Hanya untuk Windows."}
            ok, _, err = run_cmd(["shutdown", "/r", "/t", "5", "/c", "IHSANNX1: Menerapkan Regedit Tweaks"], timeout=5)
            if ok:
                return {"status": "ok", "message": "PC akan restart dalam 5 detik untuk menerapkan Regedit Tweaks."}
            return {"status": "error", "message": f"Gagal menjadwalkan restart: {err}"}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    # ================================================================ UTILITAS UI
    def export_logs(self):
        try:
            os.makedirs(LOG_DIR, exist_ok=True)
            path = os.path.join(LOG_DIR, f"report_{datetime.datetime.now():%Y%m%d_%H%M%S}.txt")
            hw = self._hardware(trigger=True)
            mods = self.get_modules().get("modules", [])
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"{APP_NAME} v{APP_VERSION} - Laporan {_now_iso()}\n{'=' * 60}\n")
                f.write(f"Admin: {self._is_admin}\nOS: {hw.get('os')}\nCPU: {hw.get('cpu')}\nRAM: {hw.get('ram')}\n")
                f.write(f"GPU: {hw.get('gpu')}\nDisplay: {hw.get('display')}\n\nModul:\n")
                for m in mods:
                    f.write(f"  [{'ON ' if m['active'] else 'OFF'}] {m['id']:<20} supported={m['supported']} {m['reason']}\n")
                f.write("\nLog:\n")
                for e in reversed(self.get_logs(200)):
                    f.write(f"  {e['time']} [{e['level']}] [{e['category']}] {e['message']}\n")
            self.add_log("Sistem", f"Laporan diekspor: {path}", "ok")
            return {"status": "ok", "message": f"Laporan disimpan: {path}", "path": path}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": f"Gagal mengekspor laporan: {e}"}

    def open_folder(self, which="backup"):
        try:
            target = {"backup": self._backup_dir, "logs": LOG_DIR, "app": BASE_DIR}.get(which, self._backup_dir)
            os.makedirs(target, exist_ok=True)
            os.startfile(target)  # type: ignore[attr-defined]
            return {"status": "ok", "message": target}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def relaunch_as_admin(self):
        try:
            if self._is_admin:
                return {"status": "ok", "message": "Aplikasi sudah berjalan sebagai Administrator."}
            launcher_exe = self._resolve_launcher_exe()
            if launcher_exe:
                exe, params = launcher_exe, ""
            else:
                exe, params = sys.executable, f'"{os.path.abspath(__file__)}"'
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, BASE_DIR, 1)
            if rc <= 32:
                return {"status": "error", "message": "Permintaan Administrator dibatalkan / ditolak (UAC)."}

            def close_later():
                time.sleep(0.8)
                try:
                    if self._window is not None:
                        self._window.destroy()
                except Exception:  # noqa: BLE001
                    os._exit(0)
            threading.Thread(target=close_later, daemon=True).start()
            return {"status": "ok", "message": "Membuka ulang sebagai Administrator..."}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def get_settings(self):
        try:
            autostart = self._probe("autostart_bg")
            return {
                "status": "ok",
                "autostart_bg": autostart,
                "unhook_on_close": bool(self._state.get("unhook_on_close", True)),
                "kill_emu_on_close": bool(self._state.get("kill_emu_on_close", False)),
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def update_setting(self, key, value):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            val = bool(value)
            if key == "autostart_bg":
                return self.toggle_module("autostart_bg", val)
            if key in ("unhook_on_close", "kill_emu_on_close"):
                self._state[key] = val
                self._save_state()
                label = ("Hentikan Booster saat Optimizer ditutup" if key == "unhook_on_close"
                         else "Ikut tutup/kill Emulator saat Optimizer ditutup")
                msg = f"{label}: {'AKTIF' if val else 'NONAKTIF (Emulator tetap berjalan)'}."
                self.add_log("Pengaturan", msg, "warn" if (key == "kill_emu_on_close" and val) else "ok")
                return {"status": "ok", "message": msg, "settings": self.get_settings()}
            return {"status": "error", "message": f"Pengaturan tidak dikenal: {key}"}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def _on_drag_hotkey_toggle(self, enabled: bool):
        self._state.setdefault("auto_drag", {})["enabled"] = bool(enabled)
        self._save_state()
        self.add_log("Aim Settings", f"Auto Drag to Head via Shortcut: {'AKTIF' if enabled else 'NONAKTIF'}",
                     "ok" if enabled else "info")

    def get_drag_status(self):
        try:
            return {"status": "ok", **self._drag.snapshot()}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def set_drag_config(self, enabled=None, hotkey_vk=None, hotkey_name=None,
                        drag_px=None, interval_ms=None, only_emulator=None, drag_mode=None):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            prev = self._drag.enabled
            self._drag.configure(enabled=enabled, hotkey_vk=hotkey_vk, hotkey_name=hotkey_name,
                                 drag_px=drag_px, interval_ms=interval_ms, only_emulator=only_emulator,
                                 drag_mode=drag_mode)
            snap = self._drag.snapshot()
            if enabled is not None and bool(enabled) != prev:
                _play_toggle_sound(bool(enabled))
            self._state["auto_drag"] = snap
            self._save_state()
            msg = (f"Auto Drag to Head: {'AKTIF' if snap['enabled'] else 'NONAKTIF'} | "
                   f"Shortcut: {snap['hotkey_name']} | Step: {snap['drag_px']}px/{snap['interval_ms']}ms")
            self.add_log("Aim Settings", msg, "ok" if snap["enabled"] else "info")
            return {"status": "ok", "message": msg, **snap}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def _on_stab_hotkey_toggle(self, enabled: bool):
        self._state.setdefault("shot_stabilizer", {})["stabilize_enabled"] = bool(enabled)
        self._save_state()
        self.add_log("Shot Stabilizer", f"Shot Stabilizer via Shortcut: {'AKTIF' if enabled else 'NONAKTIF'}",
                     "ok" if enabled else "info")

    def get_stabilizer_status(self):
        try:
            snap = self._drag.snapshot()
            return {
                "status": "ok",
                "stabilize_enabled": snap["stabilize_enabled"],
                "stabilize_level": snap["stabilize_level"],
                "head_lock_mode": snap["head_lock_mode"],
                "max_drag_cap": snap["max_drag_cap"],
                "stabilize_hotkey_vk": snap["stabilize_hotkey_vk"],
                "stabilize_hotkey_name": snap["stabilize_hotkey_name"],
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def set_stabilizer_config(self, stabilize_enabled=None, stabilize_level=None,
                              head_lock_mode=None, max_drag_cap=None,
                              stabilize_hotkey_vk=None, stabilize_hotkey_name=None):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            prev = self._drag.stabilize_enabled
            if stabilize_enabled:
                ok, msg_b = self._ensure_backup()
                if not ok:
                    return {"status": "error", "message": msg_b}
                if IS_WINDOWS:
                    try:
                        Native.set_mouse(0, 0, 0, persist=True)
                    except Exception:  # noqa: BLE001
                        pass
            self._drag.configure(
                stabilize_enabled=stabilize_enabled,
                stabilize_level=stabilize_level,
                head_lock_mode=head_lock_mode,
                max_drag_cap=max_drag_cap,
                stabilize_hotkey_vk=stabilize_hotkey_vk,
                stabilize_hotkey_name=stabilize_hotkey_name,
            )
            snap = self._drag.snapshot()
            if stabilize_enabled is not None and bool(stabilize_enabled) != prev:
                _play_toggle_sound(bool(stabilize_enabled))
            st_data = {
                "stabilize_enabled": snap["stabilize_enabled"],
                "stabilize_level": snap["stabilize_level"],
                "head_lock_mode": snap["head_lock_mode"],
                "max_drag_cap": snap["max_drag_cap"],
                "stabilize_hotkey_vk": snap["stabilize_hotkey_vk"],
                "stabilize_hotkey_name": snap["stabilize_hotkey_name"],
            }
            self._state["shot_stabilizer"] = st_data
            self._save_state()
            msg = (f"Shot Stabilizer & Headshot Precision: {'AKTIF' if st_data['stabilize_enabled'] else 'NONAKTIF'} | "
                   f"Shortcut: {st_data['stabilize_hotkey_name']} | Mode: {st_data['head_lock_mode']} | "
                   f"Level: {st_data['stabilize_level']}/10 | Anti-Overdrag: {st_data['max_drag_cap']}px")
            self.add_log("Shot Stabilizer", msg, "ok" if st_data["stabilize_enabled"] else "info")
            return {"status": "ok", "message": msg, **st_data}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def _on_nr_hotkey_toggle(self, enabled: bool):
        self._state.setdefault("no_recoil", {})["enabled"] = bool(enabled)
        self._save_state()
        self.add_log("No Recoil", f"Get Zero Recoil via Shortcut: {'AKTIF' if enabled else 'NONAKTIF'}",
                     "ok" if enabled else "info")

    def get_no_recoil_status(self):
        try:
            snap = self._drag.snapshot()
            nr = self._state.get("no_recoil") or {}
            curve_mode = nr.get("curve_mode", "linear")
            if curve_mode not in ("linear", "natural"):
                curve_mode = "linear"
            cur_x = reg_value("HKCU", MOUSE_KEY, "SmoothMouseXCurve")
            applied_curve = "linear" if cur_x == LINEAR_MOUSE_X else ("natural" if cur_x == NATURAL_MOUSE_X else "default")
            return {
                "status": "ok",
                "enabled": snap["no_recoil_enabled"],
                "curve_mode": curve_mode,
                "applied_curve": applied_curve,
                "strength": snap["no_recoil_strength"],
                "focus_mode": snap["no_recoil_focus"],
                "head_cap": snap["no_recoil_cap"],
                "hotkey_vk": snap["no_recoil_hotkey_vk"],
                "hotkey_name": snap["no_recoil_hotkey_name"],
            }
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def apply_no_recoil(self, enabled=True, curve_mode="linear", strength=7,
                        focus_mode="head_only", head_cap=110,
                        hotkey_vk=None, hotkey_name=None):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            cmode = "natural" if str(curve_mode).lower() == "natural" else "linear"
            fmode = "spray_control" if str(focus_mode).lower() == "spray_control" else "head_only"
            prev = self._drag.no_recoil_enabled
            ok, msg_b = self._ensure_backup()
            if not ok:
                return {"status": "error", "message": msg_b}
            cx, cy = (NATURAL_MOUSE_X, NATURAL_MOUSE_Y) if cmode == "natural" else (LINEAR_MOUSE_X, LINEAR_MOUSE_Y)
            specs = [
                ("HKCU", MOUSE_KEY, "MouseSpeed", "0", REG_SZ),
                ("HKCU", MOUSE_KEY, "MouseThreshold1", "0", REG_SZ),
                ("HKCU", MOUSE_KEY, "MouseThreshold2", "0", REG_SZ),
                ("HKCU", MOUSE_KEY, "SmoothMouseXCurve", cx, REG_BINARY),
                ("HKCU", MOUSE_KEY, "SmoothMouseYCurve", cy, REG_BINARY),
            ]
            self._apply_reg_tweaks(specs)
            if IS_WINDOWS:
                try:
                    Native.set_mouse(0, 0, 0, persist=True)
                except Exception:  # noqa: BLE001
                    pass
            self._drag.configure(
                no_recoil_enabled=bool(enabled),
                no_recoil_strength=strength,
                no_recoil_focus=fmode,
                no_recoil_cap=head_cap,
                no_recoil_hotkey_vk=hotkey_vk,
                no_recoil_hotkey_name=hotkey_name,
            )
            snap = self._drag.snapshot()
            if bool(enabled) != prev:
                _play_toggle_sound(bool(enabled))
            nr_data = {
                "enabled": snap["no_recoil_enabled"],
                "curve_mode": cmode,
                "strength": snap["no_recoil_strength"],
                "focus_mode": snap["no_recoil_focus"],
                "head_cap": snap["no_recoil_cap"],
                "hotkey_vk": snap["no_recoil_hotkey_vk"],
                "hotkey_name": snap["no_recoil_hotkey_name"],
            }
            self._state["no_recoil"] = nr_data
            self._state.setdefault("enabled_modules", {})["aim_curve"] = True
            self._state.setdefault("enabled_modules", {})["mouse_raw"] = True
            self._save_state()
            focus_lbl = "Head Only Precision" if fmode == "head_only" else "Spray Control"
            msg = (f"Get Zero Recoil ({cmode.upper()} // {focus_lbl}): "
                   f"{'AKTIF' if nr_data['enabled'] else 'KURVA DITERAPKAN'} | "
                   f"Strength {nr_data['strength']}/10 | Head Cap {nr_data['head_cap']}px | Shortcut {nr_data['hotkey_name']}")
            self.add_log("No Recoil", msg, "ok")
            return {"status": "ok", "message": msg, "applied_curve": cmode, **nr_data}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def revert_no_recoil(self):
        guard = self._license_guard()
        if guard:
            return guard
        try:
            self._drag.configure(no_recoil_enabled=False)
            self._restore_reg_items(self._items_for("aim_curve"))
            self._apply_live_input_from_registry()
            nr = self._state.setdefault("no_recoil", {})
            nr["enabled"] = False
            self._state.setdefault("enabled_modules", {})["aim_curve"] = False
            self._save_state()
            _play_toggle_sound(False)
            msg = "No Recoil & Kurva Mouse berhasil di-REVERT ke pengaturan baku Windows."
            self.add_log("No Recoil", msg, "ok")
            return {"status": "ok", "message": msg, **self.get_no_recoil_status()}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def open_url(self, url: str):
        try:
            u = str(url or "").strip()
            if not u.startswith("https://www.tiktok.com/@"):
                return {"status": "error", "message": "URL tidak diizinkan."}
            webbrowser.open(u)
            return {"status": "ok", "message": f"Membuka {u}"}
        except Exception as e:  # noqa: BLE001
            return {"status": "error", "message": str(e)}

    def _shutdown(self, *args):
        self._stop.set()
        try:
            self._drag.stop()
        except Exception:  # noqa: BLE001
            pass
        self._release_timer()
        try:
            emu = self._monitor.get("emulator") or {}
            pids = emu.get("pids") or []
            if self._state.get("unhook_on_close", True) and pids:
                for pid in pids:
                    if UncapEngine.read_telemetry(pid)["valid"]:
                        UncapEngine.unhook(pid)
            if self._state.get("kill_emu_on_close", False) and pids:
                for pid in pids:
                    try:
                        psutil.Process(pid).terminate()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
        except Exception:  # noqa: BLE001
            pass


def _start_asset_server(root_dir: str):
    """Server HTTP lokal (127.0.0.1) dengan dukungan HTTP Range agar <video> MP4 berjalan mulus di WebView2."""
    import http.server
    import mimetypes
    import socketserver
    import urllib.parse

    mimetypes.add_type("video/mp4", ".mp4")
    root_abs = os.path.abspath(root_dir)

    class RangeHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            pass

        def _resolve(self):
            req_path = urllib.parse.unquote(self.path.split("?", 1)[0]).lstrip("/")
            full = os.path.abspath(os.path.join(root_abs, req_path))
            if not (full == root_abs or full.startswith(root_abs + os.sep)) or not os.path.isfile(full):
                return None
            return full

        def do_HEAD(self):  # noqa: N802
            self._serve(head_only=True)

        def do_GET(self):  # noqa: N802
            self._serve(head_only=False)

        def _serve(self, head_only: bool):
            try:
                full = self._resolve()
                if not full:
                    self.send_error(404)
                    return
                size = os.path.getsize(full)
                ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
                rng = self.headers.get("Range")
                start, end = 0, size - 1
                status = 200
                if rng and rng.startswith("bytes="):
                    try:
                        spec = rng[6:].split(",")[0].strip()
                        s_part, _, e_part = spec.partition("-")
                        if s_part:
                            start = max(0, int(s_part))
                            end = min(size - 1, int(e_part)) if e_part else size - 1
                        elif e_part:
                            start = max(0, size - int(e_part))
                        if start > end or start >= size:
                            self.send_response(416)
                            self.send_header("Content-Range", f"bytes */{size}")
                            self.end_headers()
                            return
                        status = 206
                    except ValueError:
                        start, end, status = 0, size - 1, 200
                length = max(0, end - start + 1)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if head_only or length == 0:
                    return
                with open(full, "rb") as f:
                    f.seek(start)
                    rem = length
                    while rem > 0:
                        chunk = f.read(min(65536, rem))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        rem -= len(chunk)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                pass

    class ThreadedServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

        def handle_error(self, request, client_address):
            # Abaikan putus koneksi klien/socket lokal saat jaringan/router berubah agar tidak crash.
            pass

    srv = ThreadedServer(("127.0.0.1", 0), RangeHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, name="ihx-assets", daemon=True).start()
    return srv, port


def _unblock_runtime_files() -> None:
    """Menghapus Mark-of-the-Web (:Zone.Identifier) pada DLL kritis agar .NET/pythonnet tidak crash saat dibuka dari ZIP."""
    if not IS_WINDOWS:
        return
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.DeleteFileW.argtypes = [ctypes.c_wchar_p]
        k32.DeleteFileW.restype = ctypes.c_int
        rel_targets = [
            os.path.join("pythonnet", "runtime", "Python.Runtime.dll"),
            os.path.join("clr_loader", "ffi", "dlls", "amd64", "ClrLoader.dll"),
            os.path.join("clr_loader", "ffi", "dlls", "x86", "ClrLoader.dll"),
            os.path.join("webview", "lib", "Microsoft.Web.WebView2.Core.dll"),
            os.path.join("webview", "lib", "Microsoft.Web.WebView2.WinForms.dll"),
            os.path.join("webview", "lib", "runtimes", "win-x64", "native", "WebView2Loader.dll"),
            os.path.join("webview", "lib", "runtimes", "win-x86", "native", "WebView2Loader.dll"),
            os.path.join("assets", "UncapEngine.dll"),
        ]
        for rel in rel_targets:
            full = os.path.join(BUNDLE_DIR, rel)
            if os.path.isfile(full):
                k32.DeleteFileW(full + ":Zone.Identifier")
    except Exception:  # noqa: BLE001
        pass


def _prepare_offline_runtime_env() -> str:
    """Siapkan config .NET offline (tanpa cek CRL internet & izinkan load DLL lokal) + WebView2 tanpa proxy WPAD."""
    cache_base = os.path.join(os.environ.get("LOCALAPPDATA") or BASE_DIR, "IHSANNX1")
    try:
        os.makedirs(cache_base, exist_ok=True)
    except OSError:
        cache_base = os.path.join(BASE_DIR, "backup")
        try:
            os.makedirs(cache_base, exist_ok=True)
        except OSError:
            pass

    # 1. Config AppDomain .NET Framework untuk pythonnet/clr_loader agar tidak hang/crash saat router dicabut (offline CRL)
    #    dan tidak diblokir Mark-of-the-Web (loadFromRemoteSources).
    if not os.environ.get("PYTHONNET_NETFX_CONFIG_FILE"):
        cfg_path = os.path.join(cache_base, "netfx_offline.config")
        cfg_xml = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<configuration>\n'
            '  <runtime>\n'
            '    <loadFromRemoteSources enabled="true"/>\n'
            '    <generatePublisherEvidence enabled="false"/>\n'
            '  </runtime>\n'
            '</configuration>\n'
        )
        try:
            with open(cfg_path, "w", encoding="utf-8") as f:
                f.write(cfg_xml)
            os.environ["PYTHONNET_NETFX_CONFIG_FILE"] = cfg_path
        except OSError:
            pass

    # 2. Paksa WebView2 bypass proxy/WPAD warnet & matikan background networking agar tidak hang saat router dicabut.
    extra_args = "--no-proxy-server --disable-background-networking --disable-component-update"
    cur_args = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
    if "--no-proxy-server" not in cur_args:
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (cur_args + " " + extra_args).strip()

    # 3. Folder cache WebView2 permanen (di luar %TEMP% agar tidak terhapus saat Pembersih Disk C berjalan).
    wv_cache = os.path.join(cache_base, "webview_cache")
    try:
        os.makedirs(wv_cache, exist_ok=True)
        os.environ["IHSANNX1_WEBVIEW_CACHE"] = wv_cache
        return wv_cache
    except OSError:
        return ""


def main():
    if "--self-test" in sys.argv:
        _unblock_runtime_files()
        wv_cache = _prepare_offline_runtime_env()
        import clr  # noqa: F401
        import webview  # noqa: F401
        import webview.platforms.winforms as wf  # noqa: F401
        missing_assets = [p for p in (UI_FILE, VIDEO_FILE, ICON_FILE, UNCAP_DLL) if not os.path.isfile(p)]
        if missing_assets:
            raise FileNotFoundError(f"Aset hilang: {missing_assets}")
        api = Ihsannx1API(log_to_file=False, start_monitor=False, require_license=True)
        # Verifikasi lock screen memblokir panggilan fitur sebelum lisensi valid
        blocked = api.toggle_module("mouse_raw", True)
        if blocked.get("code") != "license_required":
            raise RuntimeError(f"License guard gagal memblokir: {blocked}")
        hwid = api._get_hwid()
        if not hwid.startswith("IHX-") or len(hwid) < 20:
            raise RuntimeError(f"HWID tidak valid: {hwid}")
        st = api.get_system_stats()
        mods = api.get_modules()
        prof = api.get_emulator_profile()
        api._shutdown()
        if st.get("status") != "ok" or mods.get("status") != "ok" or prof.get("status") != "ok":
            raise RuntimeError(f"Self-test gagal: stats={st.get('status')} mods={mods.get('status')} prof={prof.get('status')}")
        out_path = os.path.join(BASE_DIR, "selftest_ok.txt")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(f"OK v{APP_VERSION} renderer={wf.renderer} hwid={hwid} bundle={BUNDLE_DIR} modules={len(mods.get('modules', []))} locked_guard=PASS\n")
        return

    if IS_WINDOWS and not Native.is_admin() and "--background" not in sys.argv:
        try:
            exe = sys.executable
            params = " ".join(f'"{a}"' for a in ([os.path.abspath(__file__)] + sys.argv[1:]))
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
            if rc > 32:
                sys.exit(0)
        except Exception:  # noqa: BLE001
            pass
        ctypes.windll.user32.MessageBoxW(
            None,
            "IHSANNX1XVELZZXD wajib dijalankan sebagai Administrator agar seluruh fitur optimasi, registry, dan boost berfungsi.",
            "Akses Administrator Diperlukan",
            0x30,
        )
        sys.exit(1)
    _unblock_runtime_files()
    wv_cache = _prepare_offline_runtime_env()
    try:
        import webview  # pywebview
    except ImportError:
        print("pywebview belum terpasang. Jalankan: pip install -r requirements.txt")
        sys.exit(1)
    if IS_WINDOWS:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("IHSANNX1.PerformanceEngine")
        except Exception:  # noqa: BLE001
            pass
    api = Ihsannx1API()
    if "--background" in sys.argv:
        # Mode latar belakang saat Windows startup: wajib validasi lisensi online sebelum mengaktifkan boost
        lic = api.validate_saved_license()
        if not lic.get("licensed"):
            api._shutdown()
            return
        en_map = api._state.get("enabled_modules") or {}
        if en_map.get("timer_res"):
            try:
                api.toggle_module("timer_res", True)
            except Exception:  # noqa: BLE001
                pass
        try:
            while not api._stop.is_set():
                time.sleep(2.0)
        except KeyboardInterrupt:
            pass
        finally:
            api._shutdown()
        return
    if not os.path.isfile(UI_FILE):
        print(f"UI tidak ditemukan: {UI_FILE}")
        sys.exit(1)
    srv = None
    try:
        srv, port = _start_asset_server(BUNDLE_DIR)
        url = f"http://127.0.0.1:{port}/ui/index.html"
    except OSError as e:
        api.add_log("Jaringan", f"Server aset lokal 127.0.0.1 gagal ({e}) - beralih ke mode file lokal.", "warn")
        try:
            webview.settings["ALLOW_FILE_URLS"] = True
        except Exception:  # noqa: BLE001
            pass
        url = UI_FILE
    window = webview.create_window(
        title="IHSANNX1XVELZZXD // PERFORMANCE ENGINE",
        url=url,
        js_api=api,
        width=1320,
        height=840,
        min_size=(1120, 720),
        background_color="#070708",
    )
    api._window = window
    try:
        window.events.closed += api._shutdown
    except Exception:  # noqa: BLE001
        pass
    try:
        start_kwargs = {
            "icon": ICON_FILE if os.path.isfile(ICON_FILE) else None,
            "debug": "--debug" in sys.argv,
        }
        if wv_cache:
            start_kwargs["private_mode"] = False
            start_kwargs["storage_path"] = wv_cache
        webview.start(**start_kwargs)
    finally:
        api._shutdown()
        if srv is not None:
            try:
                srv.shutdown()
                srv.server_close()
            except Exception:  # noqa: BLE001
                pass


if __name__ == "__main__":
    main()
