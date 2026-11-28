# -*- coding: utf-8 -*-
"""
IHSANNX1 - SELF-TEST OTOMATIS
=============================
Menguji secara nyata (bukan mock) seluruh jalur kritis backend:

  A. Deteksi hardware: GPU (termasuk prioritas dual-GPU & fallback GENERIC), resolusi DPI-aware, CPU, RAM
  B. create_backup() -> restore_point.json valid, tidak kosong, menyimpan tipe REG_SZ/REG_DWORD
  C. Simulasi ubah setting -> verifikasi berubah -> restore_backup() -> verifikasi 100% identik
     (registry sandbox termasuk value/key yang sebelumnya TIDAK ada, mouse, keyboard, sensitivitas,
      bluestacks.conf palsu byte-per-byte, timer resolution, opsional power plan dengan --full)
  D. Ketersediaan aset (ui/index.html, assets/intro.mp4) + wiring frontend -> backend
  E. Keamanan: REALTIME ditolak, guard backup-gagal, tanpa admin, input tidak valid, JSON rusak

Seluruh pengujian memakai folder backup SEMENTARA, sehingga backup/restore_point.json milik Anda
tidak tersentuh. Setiap perubahan dikembalikan otomatis (juga saat terjadi error).

Pemakaian:
    python test_verify.py          # aman, hanya HKCU + file sementara
    python test_verify.py --full   # + uji power plan (powercfg) bolak-balik
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import shutil
import sys
import tempfile
import traceback

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
FULL = "--full" in sys.argv
RESULTS: list = []
SANDBOX = r"Software\IHSANNX1_SelfTest"

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def record(section, name, status, detail=""):
    RESULTS.append((section, name, status, str(detail)))
    print(f"  [{status}] {name}" + (f"  ->  {detail}" if detail != "" else ""))


def check(section, name, cond, detail="", warn=False):
    record(section, name, "PASS" if cond else ("WARN" if warn else "FAIL"), detail)
    return bool(cond)


def header(t):
    print("\n" + "=" * 78 + f"\n {t}\n" + "=" * 78)


def sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


FAKE_CONF = (
    'bst.feature.rooting="0"\r\n'
    'bst.instance.Pie64.dpi="240"\r\n'
    'bst.instance.Pie64.fb_height="900"\r\n'
    'bst.instance.Pie64.fb_width="1600"\r\n'
    'bst.instance.Pie64.enable_high_fps="0"\r\n'
    'bst.instance.Pie64.enable_vsync="1"\r\n'
    'bst.instance.Pie64.max_fps="60"\r\n'
    'bst.instance.Pie64_1.dpi="160"\r\n'
    'bst.instance.Pie64_1.fb_width="1280"\r\n'
    'bst.instance.Pie64_1.fb_height="720"\r\n'
    'bst.instance.Rvc64.fb_width="1920"\r\n'
    'bst.instance.Rvc64.fb_height="1080"\r\n'
    'bst.status.adb_port="5555"'  # sengaja TANPA newline akhir -> uji penambahan & pemulihan EOL
)
MANAGED_SUFFIX = (".dpi=", ".enable_high_fps=", ".enable_vsync=", ".max_fps=")


class FakeProc:
    """Proses palsu untuk menguji guard prioritas tanpa menyentuh proses nyata."""

    def __init__(self, deny_high=False):
        self.calls, self.deny_high = [], deny_high

    def nice(self, value=None):
        import psutil
        if value is None:
            return 0x20
        if self.deny_high and value == 0x80:
            raise psutil.AccessDenied(pid=0)
        self.calls.append(value)


def delete_sandbox(winreg):
    for sub in (SANDBOX + r"\Created", SANDBOX):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
        except OSError:
            pass


def main() -> int:
    print(f"IHSANNX1 SELF-TEST  |  Python {sys.version.split()[0]}  |  mode: {'FULL' if FULL else 'STANDAR'}")
    if os.name != "nt":
        print("Self-test ini membutuhkan Windows.")
        return 1

    # ------------------------------------------------------------------ IMPORT
    header("0. IMPORT MODUL")
    try:
        import psutil  # noqa: F401
        import winreg
        import backend as B
        check("0", "Import backend.py, psutil, winreg", True, f"backend v{B.APP_VERSION}")
    except Exception as e:  # noqa: BLE001
        record("0", "Import backend.py / dependensi", "FAIL", f"{e}  (jalankan: pip install -r requirements.txt)")
        return summarize()

    tmp = tempfile.mkdtemp(prefix="ihsannx1_test_")
    backup_dir = os.path.join(tmp, "backup")
    conf_path = os.path.join(tmp, "bluestacks.conf")
    with open(conf_path, "w", encoding="utf-8", newline="") as f:
        f.write(FAKE_CONF)
    conf_sha_orig = sha(conf_path)
    api = None
    restored = False
    try:
        api = B.Ihsannx1API(backup_dir=backup_dir, emulator_conf_paths=[conf_path],
                            log_to_file=False, start_monitor=False)
        print(f"  Hak akses saat ini: {'ADMINISTRATOR' if api._is_admin else 'STANDAR'}")

        # ============================================================== A. HARDWARE
        header("A. DETEKSI HARDWARE, GPU & RESOLUSI (aspek 1 & 2)")
        cpu = api._detect_cpu()
        check("A", "CPU terdeteksi", cpu["name"] and cpu["threads"] >= 1, f"{cpu['name']} {cpu['cores']}C/{cpu['threads']}T")
        ram = api._detect_ram()
        check("A", "RAM terdeteksi", ram["total_gb"] > 0, f"{ram['total_gb']} GB")
        gpu = api._detect_gpu()
        api._hw["gpu"] = gpu
        check("A", "GPU terdeteksi & vendor valid",
              gpu["name"] and gpu["vendor"] in ("NVIDIA", "AMD", "INTEL", "GENERIC"),
              f"{gpu['name']} [{gpu['vendor']}] via {gpu['source']}")
        if gpu["vendor"] == "GENERIC":
            record("A", "GPU vendor spesifik", "WARN", "WMI/CIM tidak tersedia -> profil GENERIC (aman)")

        cases = [
            ("NVIDIA GeForce RTX 3060 Laptop GPU", r"PCI\VEN_10DE&DEV_2560", "NVIDIA", True, True),
            ("NVIDIA GeForce GTX 960", r"PCI\VEN_10DE&DEV_1401", "NVIDIA", True, False),
            ("Intel(R) UHD Graphics 630", r"PCI\VEN_8086&DEV_3E92", "INTEL", False, False),
            ("Intel(R) Arc(TM) A770 Graphics", r"PCI\VEN_8086&DEV_56A0", "INTEL", True, True),
            ("Intel(R) Arc(TM) Graphics", r"PCI\VEN_8086&DEV_7D55", "INTEL", False, False),
            ("AMD Radeon(TM) Graphics", r"PCI\VEN_1002&DEV_1638", "AMD", False, False),
            ("AMD Radeon 780M Graphics", r"PCI\VEN_1002&DEV_15BF", "AMD", False, False),
            ("AMD Radeon RX 6700 XT", r"PCI\VEN_1002&DEV_73DF", "AMD", True, True),
            ("Radeon RX 580 Series", r"PCI\VEN_1002&DEV_67DF", "AMD", True, False),
        ]
        bad = []
        for name, pnp, ven, disc, hags in cases:
            c = B.Ihsannx1API._classify_gpu(name, pnp)
            if (c["vendor"], c["discrete"], c["hags_capable"]) != (ven, disc, hags):
                bad.append(f"{name}: {c['vendor']}/{c['discrete']}/{c['hags_capable']}")
        check("A", f"Klasifikasi vendor/diskrit/HAGS ({len(cases)} kasus)", not bad, "; ".join(bad) or "semua sesuai")
        v = B.Ihsannx1API._classify_gpu("Microsoft Basic Display Adapter", r"ROOT\BASICDISPLAY")
        check("A", "Adapter virtual tidak dijadikan GPU utama", v["virtual"] and v["score"] < 100)

        probe = B.Ihsannx1API(backup_dir=os.path.join(tmp, "probe"), emulator_conf_paths=[],
                              log_to_file=False, start_monitor=False)
        probe._gpu_from_cim = lambda: [
            {"name": "Intel(R) UHD Graphics 620", "pnp": r"PCI\VEN_8086&DEV_5917", "compat": "Intel", "driver": "", "vram": 0},
            {"name": "NVIDIA GeForce MX250", "pnp": r"PCI\VEN_10DE&DEV_1D13", "compat": "NVIDIA", "driver": "", "vram": 0}]
        g2 = probe._detect_gpu()
        check("A", "Laptop dual-GPU (Optimus) memprioritaskan GPU diskrit",
              g2["vendor"] == "NVIDIA" and g2["hybrid"], f"{g2['name']} hybrid={g2['hybrid']}")

        def boom():
            raise RuntimeError("diblokir")
        probe._gpu_from_cim = probe._gpu_from_wmic = probe._gpu_from_registry = boom
        g3 = probe._detect_gpu()
        check("A", "WMI/PowerShell gagal -> fallback GENERIC tanpa crash", g3["vendor"] == "GENERIC", g3["name"])
        probe._hw["gpu"] = g3
        probe._hw["os"] = probe._detect_os()
        s = probe._module_support("gpu_hags")
        check("A", "Profil GENERIC tidak memaksa HAGS", not s["supported"], s["reason"])

        disp = api._detect_display()
        api._hw["display"] = disp
        check("A", "Resolusi layar valid", disp["width"] > 0 and disp["height"] > 0,
              f"{disp['width']}x{disp['height']} @{disp['refresh']}Hz scale {disp['scale_percent']}%")
        check("A", "Proses DPI-aware (SetProcessDPIAware)", "DPI" in disp["method"] or "Dpi" in disp["method"], disp["method"])
        import ctypes
        check("A", "Struktur DEVMODEW = 220 byte & INPUT = 40 byte (layout Win32 benar)",
              ctypes.sizeof(B.DEVMODEW) == 220 and ctypes.sizeof(B._INPUT) == 40,
              f"DEVMODEW={ctypes.sizeof(B.DEVMODEW)}, INPUT={ctypes.sizeof(B._INPUT)}")
        check("A", "Resolusi logis = fisik (tidak meleset oleh scaling)",
              (disp["logical_width"], disp["logical_height"]) == (disp["width"], disp["height"]),
              f"logis {disp['logical_width']}x{disp['logical_height']}", warn=True)
        rec = [(B.Ihsannx1API._recommend(w, h)["rec_emu_dpi"]) for w, h in
               ((1366, 768), (1280, 720), (1920, 1080), (2560, 1440), (3840, 2160))]
        check("A", "Rekomendasi DPI emulator 720p/1080p/1440p/4K", rec == [240, 240, 320, 400, 480], rec)
        st = api.get_system_stats()
        check("A", "get_system_stats() data real-time valid",
              st["status"] == "ok" and 0 <= st["ram_percent"] <= 100 and st["ram_total_gb"] > 0,
              f"RAM {st.get('ram_used_gb')}/{st.get('ram_total_gb')} GB, timer {st.get('timer_ms')} ms")

        # ============================================================== B. BACKUP
        header("B. create_backup() & STRUKTUR restore_point.json (aspek 3)")
        r = api.create_backup()
        bf = os.path.join(backup_dir, "restore_point.json")
        check("B", "create_backup() status ok", r["status"] == "ok", r["message"])
        check("B", "restore_point.json ada & tidak kosong", os.path.isfile(bf) and os.path.getsize(bf) > 200,
              f"{os.path.getsize(bf) if os.path.isfile(bf) else 0} byte")
        with open(bf, "r", encoding="utf-8") as f:
            data = json.load(f)
        check("B", "JSON valid berisi registry/power/emulator_configs",
              all(k in data for k in ("registry", "power", "emulator_configs", "created_at")) and data["registry"],
              f"{len(data['registry'])} nilai registry")
        ms = data["registry"].get(r"HKCU\Control Panel\Mouse\MouseSpeed", {})
        check("B", "Tipe data REG_SZ tersimpan (MouseSpeed)", ms.get("type") == B.REG_SZ and ms.get("type_name") == "REG_SZ",
              f"{ms.get('type_name')} = {ms.get('value')!r}")
        dw = [e for e in data["registry"].values() if e.get("type") == B.REG_DWORD]
        check("B", "Tipe data REG_DWORD tersimpan", bool(dw) or all(not e["exists"] for e in data["registry"].values()
                                                                    if e["path"].endswith("GameBar")),
              f"{len(dw)} entri DWORD", warn=not dw)
        check("B", "Power plan GUID aktif tersimpan", bool(data["power"].get("active_scheme")),
              data["power"].get("active_name") or data["power"].get("active_scheme"), warn=True)
        meta = data["emulator_configs"].get(conf_path, {})
        check("B", "Salinan .conf emulator asli dibackup",
              meta and os.path.isfile(meta.get("backup_file", "")) and sha(meta["backup_file"]) == conf_sha_orig,
              os.path.basename(meta.get("backup_file", "-")))

        # ============================================================== C. SIMULASI
        header("C. SIMULASI UBAH -> CEK -> restore_backup() -> IDENTIK (aspek 2 & 3)")
        delete_sandbox(winreg)
        B.reg_write("HKCU", SANDBOX, "ExistingSz", "alpha", B.REG_SZ)
        B.reg_write("HKCU", SANDBOX, "ExistingDword", 7, B.REG_DWORD)
        B.reg_write("HKCU", SANDBOX, "ExistingBin", b"\x01\x02\x03", B.REG_BINARY)
        sb_before = {n: B.reg_read("HKCU", SANDBOX, n) for n in ("ExistingSz", "ExistingDword", "ExistingBin", "NewValue")}

        mouse_keys = ["MouseSpeed", "MouseThreshold1", "MouseThreshold2", "MouseSensitivity"]
        kb_keys = ["KeyboardDelay", "KeyboardSpeed"]
        reg_before = {k: B.reg_read("HKCU", B.MOUSE_KEY, k) for k in mouse_keys}
        reg_before.update({k: B.reg_read("HKCU", B.KEYBOARD_KEY, k) for k in kb_keys})
        live_before = (B.Native.get_mouse(), B.Native.get_mouse_speed(), B.Native.get_keyboard())
        print(f"  Kondisi awal: mouse={live_before[0]} speed={live_before[1]} keyboard={live_before[2]}")

        res = api._apply_reg_tweaks([
            ("HKCU", SANDBOX, "ExistingSz", "beta", B.REG_SZ),
            ("HKCU", SANDBOX, "ExistingDword", 99, B.REG_DWORD),
            ("HKCU", SANDBOX, "ExistingBin", b"\xff", B.REG_BINARY),
            ("HKCU", SANDBOX, "NewValue", 1, B.REG_DWORD),
            ("HKCU", SANDBOX + r"\Created", "Flag", "x", B.REG_SZ),
        ])
        check("C", "Tweak registry sandbox tertulis (5 nilai)", res["written"] == 5, res)
        check("C", "Nilai sandbox benar-benar berubah",
              B.reg_value("HKCU", SANDBOX, "ExistingSz") == "beta" and B.reg_value("HKCU", SANDBOX, "NewValue") == 1
              and B.reg_read("HKCU", SANDBOX + r"\Created", "Flag")["exists"])

        r = api.toggle_module("mouse_raw", True)
        check("C", "mouse_raw ON -> akselerasi OFF live (SystemParametersInfoW)",
              r["status"] == "ok" and B.Native.get_mouse()[2] == 0, f"{r['message']} live={B.Native.get_mouse()}")
        r = api.toggle_module("keyboard_response", True)
        check("C", "keyboard_response ON -> delay 0 / rate 31 live", r["status"] == "ok" and B.Native.get_keyboard() == (0, 31),
              B.Native.get_keyboard())
        target = 5 if live_before[1] != 5 else 15
        r = api.apply_dpi_calibration(target, 400, True)
        check("C", f"Kalibrasi sensitivitas {target}/20 langsung aktif tanpa restart",
              r["status"] == "ok" and B.Native.get_mouse_speed() == target, r["message"])
        with open(conf_path, "r", encoding="utf-8", newline="") as f:
            txt = f.read()
        check("C", "DPI emulator di bluestacks.conf diubah ke 400 (semua instance)",
              B.conf_get(txt, "bst.instance.Pie64.dpi") == "400" and B.conf_get(txt, "bst.instance.Pie64_1.dpi") == "400")
        r = api.toggle_module("emu_highfps", True)
        with open(conf_path, "r", encoding="utf-8", newline="") as f:
            txt2 = f.read()
        inst = B.conf_parse(txt2)
        check("C", "emu_highfps: high FPS=1 / vsync=0 pada semua instance",
              r["status"] == "ok" and all(v.get("enable_high_fps") == "1" and v.get("enable_vsync") == "0" for v in inst.values()),
              r["message"])
        orig_other = [ln for ln in FAKE_CONF.split("\r\n") if not any(s in ln for s in MANAGED_SUFFIX)]
        new_other = [ln for ln in txt2.split("\r\n") if ln and not any(s in ln for s in MANAGED_SUFFIX)]
        check("C", "Baris non-target .conf tidak tersentuh & EOL CRLF dipertahankan",
              orig_other == new_other and "\n" not in txt2.replace("\r\n", ""), f"{len(orig_other)} baris lain utuh")
        emu_now = api._scan_emulator(force=True)
        r = api.toggle_module("emu_priority", True)
        if emu_now["running"]:
            check("C", "emu_priority saat emulator berjalan -> sukses/ramah (tidak meng-error-kan pengguna)",
                  r["status"] in ("ok", "partial"), r["message"])
        else:
            check("C", "emu_priority tanpa emulator -> menunggu (tidak error)", r["status"] == "ok", r["message"])
        r = api.toggle_module("timer_res", True)
        check("C", "Timer resolution dikunci", r["status"] == "ok" and api._timer_held, r["message"])
        power_before = api._power_active()[0]
        if FULL:
            r = api.toggle_module("power_perf", True)
            check("C", "Power plan performa diaktifkan", r["status"] == "ok", r["message"], warn=True)

        # ---------------- RESTORE ----------------
        r = api.restore_backup()
        restored = True
        check("C", "restore_backup() status ok", r["status"] == "ok", r["message"])
        sb_after = {n: B.reg_read("HKCU", SANDBOX, n) for n in sb_before}
        check("C", "Registry REG_SZ/REG_DWORD/REG_BINARY kembali identik (nilai + tipe)",
              all(B.reg_entry_matches(sb_after[n], sb_before[n]) for n in sb_before),
              {n: (sb_after[n]["value"], sb_after[n]["type_name"]) for n in ("ExistingSz", "ExistingDword")})
        check("C", "Value yang sebelumnya TIDAK ada dihapus kembali", not sb_after["NewValue"]["exists"])
        check("C", "Key yang sebelumnya TIDAK ada dihapus kembali",
              not B.reg_read("HKCU", SANDBOX + r"\Created", "Flag")["key_existed"])
        reg_after = {k: B.reg_read("HKCU", B.MOUSE_KEY, k) for k in mouse_keys}
        reg_after.update({k: B.reg_read("HKCU", B.KEYBOARD_KEY, k) for k in kb_keys})
        diff = [k for k in reg_before if not B.reg_entry_matches(reg_after[k], reg_before[k])]
        check("C", "Registry mouse & keyboard identik 100% dengan kondisi awal", not diff, diff or "6/6 identik")
        live_after = (B.Native.get_mouse(), B.Native.get_mouse_speed(), B.Native.get_keyboard())
        check("C", "Sesi Windows live (mouse/speed/keyboard) kembali identik", live_after == live_before, live_after)
        check("C", "bluestacks.conf kembali identik byte-per-byte (SHA-256)", sha(conf_path) == conf_sha_orig,
              sha(conf_path)[:16])
        check("C", "Timer resolution dilepas saat restore", not api._timer_held)
        check("C", "Power plan sama dengan kondisi awal", api._power_active()[0] == power_before, power_before or "-",
              warn=not FULL)
        r2 = api.restore_backup()
        check("C", "Restore kedua idempoten (tanpa error, 0 perubahan)",
              r2["status"] == "ok" and r2["report"]["registry_restored"] == 0, r2["message"])

        r = api.toggle_module("mouse_raw", True)
        hist_dir = os.path.join(backup_dir, "history")
        check("C", "Tweak setelah restore membuat baseline baru (lama diarsipkan)",
              r["status"] == "ok" and os.path.isdir(hist_dir) and len(os.listdir(hist_dir)) >= 1)
        r = api.toggle_module("mouse_raw", False)
        diff = [k for k in mouse_keys if not B.reg_entry_matches(B.reg_read("HKCU", B.MOUSE_KEY, k), reg_before[k])]
        check("C", "Nonaktifkan modul = kembali ke nilai ASLI (bukan default tebakan)",
              r["status"] == "ok" and not diff and B.Native.get_mouse() == live_before[0], diff or B.Native.get_mouse())
        api.restore_backup()

        # ============================================================== D. ASET
        header("D. ASET, TAMPILAN & WIRING FRONTEND (aspek 4)")
        html_p = os.path.join(BASE, "ui", "index.html")
        vid_p = os.path.join(BASE, "assets", "intro.mp4")
        check("D", "ui/index.html tersedia", os.path.isfile(html_p), html_p)
        vid_ok = os.path.isfile(vid_p) and os.path.getsize(vid_p) > 0
        sig = b""
        if vid_ok:
            with open(vid_p, "rb") as f:
                sig = f.read(12)[4:8]
        check("D", "assets/intro.mp4 tersedia & berformat MP4", vid_ok and sig == b"ftyp",
              f"{os.path.getsize(vid_p) if vid_ok else 0} byte, signature {sig!r}")
        html = open(html_p, "r", encoding="utf-8").read() if os.path.isfile(html_p) else ""
        check("D", "3 tampilan ada (System Load, Home, Fitur & Filter)",
              all(x in html for x in ('id="splash"', 'id="page-home"', 'id="page-features"')))
        check("D", "Path video relatif benar (../assets/intro.mp4)", 'src="../assets/intro.mp4"' in html)
        check("D", "Video di-pause & dilepas setelah masuk Lobby", "video.pause()" in html and "video.load()" in html)
        public = {n for n, _ in inspect.getmembers(B.Ihsannx1API, predicate=inspect.isfunction) if not n.startswith("_")}
        used = set(re.findall(r"call\('([a-zA-Z_]+)'", html))
        missing = sorted(used - public)
        check("D", f"Semua {len(used)} panggilan UI -> backend tersedia", not missing and used, missing or sorted(used))
        check("D", "4 kategori filter + 'Semua' terdaftar",
              all(k in html for k in ("gpu:'GPU & Display'", "input:'Input & DPI'", "emulator:'Emulator'", "netos:'Jaringan & OS'")))
        src = open(os.path.join(BASE, "backend.py"), "r", encoding="utf-8").read()
        hygiene = [w for w in ("TODO", "FIXME", "NotImplementedError", "XXX") if w in src or w in html]
        check("D", "Tanpa placeholder / fungsi kosong (TODO/FIXME/NotImplemented)", not hygiene, hygiene or "bersih")
        req = open(os.path.join(BASE, "requirements.txt"), "r", encoding="utf-8").read().lower()
        check("D", "requirements.txt memuat pywebview & psutil", "pywebview" in req and "psutil" in req)

        # ============================================================== E. KEAMANAN
        header("E. ANTI-ERROR, HAK AKSES & KEAMANAN (aspek 5)")
        fp = FakeProc()
        try:
            api._safe_set_priority(fp, B.REALTIME_PRIORITY)
            check("E", "REALTIME_PRIORITY_CLASS ditolak", False, "tidak ditolak!")
        except ValueError:
            check("E", "REALTIME_PRIORITY_CLASS ditolak", not fp.calls)
        fp = FakeProc()
        check("E", "Prioritas maksimal HIGH diterapkan", api._safe_set_priority(fp, B.HIGH_PRIORITY) == B.HIGH_PRIORITY
              and fp.calls == [B.HIGH_PRIORITY])
        fp = FakeProc(deny_high=True)
        check("E", "HIGH ditolak proteksi -> fallback ABOVE_NORMAL", api._safe_set_priority(fp, B.HIGH_PRIORITY)
              == B.ABOVE_NORMAL_PRIORITY)
        check("E", "Tidak ada pemanggilan nice(REALTIME) di kode", not re.search(r"nice\([^)]*REALTIME", src))

        blocker = os.path.join(tmp, "not_a_dir")
        open(blocker, "w").close()
        kb0 = B.Native.get_keyboard()
        api_bad = B.Ihsannx1API(backup_dir=os.path.join(blocker, "x"), emulator_conf_paths=[],
                                log_to_file=False, start_monitor=False)
        r = api_bad.toggle_module("keyboard_response", True)
        check("E", "Backup gagal -> tweak DIBATALKAN, sistem tidak diubah",
              r["status"] == "error" and B.Native.get_keyboard() == kb0, r["message"][:90])

        api._is_admin = False
        r = api.toggle_module("net_throttle", True)
        check("E", "Tanpa admin -> peringatan ramah, bukan crash",
              r["status"] in ("admin_required", "unsupported"), r["message"][:90])
        api._is_admin = B.Native.is_admin()
        r = api.toggle_module("modul_palsu", True)
        check("E", "Modul tidak dikenal -> error terkendali", r["status"] == "error")
        r = api.apply_dpi_calibration("abc", 9999)
        check("E", "Input kalibrasi tidak valid ditolak", r["status"] == "error", r["message"])
        bad_dir = os.path.join(tmp, "corrupt")
        os.makedirs(bad_dir)
        with open(os.path.join(bad_dir, "restore_point.json"), "w") as f:
            f.write("{ rusak")
        api_c = B.Ihsannx1API(backup_dir=bad_dir, emulator_conf_paths=[], log_to_file=False, start_monitor=False)
        r = api_c.restore_backup()
        check("E", "restore_point.json rusak -> pesan error, tanpa crash", r["status"] == "error", r["message"][:80])
        r = api.get_emulator_profile()
        check("E", "Berjalan tanpa emulator terinstal -> aman", r["status"] == "ok")
        mods = api.get_modules()
        check("E", "get_modules() lengkap & semua toggle awal OFF (menunggu klik pengguna)",
              mods["status"] == "ok" and len(mods["modules"]) == len(B.MODULES) and mods["active_count"] == 0,
              f"{mods['active_count']} aktif")
    except Exception as e:  # noqa: BLE001
        record("X", "Exception tak terduga selama pengujian", "FAIL", f"{e}\n{traceback.format_exc()}")
    finally:
        try:
            if api is not None and not restored and os.path.isfile(os.path.join(backup_dir, "restore_point.json")):
                print("\n  [SAFETY] Memulihkan semua perubahan uji...")
                api.restore_backup()
            if api is not None:
                api._shutdown()
        except Exception as e:  # noqa: BLE001
            print(f"  [SAFETY] restore darurat gagal: {e}")
        try:
            import winreg
            delete_sandbox(winreg)
        except Exception:  # noqa: BLE001
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    return summarize()


def summarize() -> int:
    header("RINGKASAN")
    aspects = {"0": "Import", "A": "1-2 Deteksi Hardware/GPU/Resolusi", "B": "3 Backup JSON",
               "C": "2-3 Simulasi & Restore", "D": "4 Aset & Tampilan", "E": "5 Keamanan & Anti-Error",
               "X": "Runtime"}
    print(f"  {'BAGIAN':<38}{'PASS':>6}{'WARN':>6}{'FAIL':>6}")
    for sec, label in aspects.items():
        rows = [r for r in RESULTS if r[0] == sec]
        if rows:
            print(f"  {label:<38}{sum(r[2] == 'PASS' for r in rows):>6}{sum(r[2] == 'WARN' for r in rows):>6}"
                  f"{sum(r[2] == 'FAIL' for r in rows):>6}")
    fails = [r for r in RESULTS if r[2] == "FAIL"]
    total = len(RESULTS)
    print(f"\n  TOTAL: {total} cek | PASS {sum(r[2] == 'PASS' for r in RESULTS)} | "
          f"WARN {sum(r[2] == 'WARN' for r in RESULTS)} | FAIL {len(fails)}")
    print("  HASIL AKHIR:", "LULUS" if not fails else "GAGAL")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
