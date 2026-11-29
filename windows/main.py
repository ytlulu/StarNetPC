"""StarDevNett untuk Windows - penerima koneksi data seluler dari HP (StarNett)."""
import collections
import os
import queue
import socket
import sys
import threading
import time

import relay
import winnet
import wps

APP_NAME = "StarDevNett"
VERSION = "1.6-win"


def fmt_size(b):
    b = max(0, int(b))
    if b < 1024:
        return "%d B" % b
    v = b / 1024.0
    if v < 1024:
        return ("%.1f KB" if v < 100 else "%.0f KB") % v
    v /= 1024.0
    if v < 1024:
        return ("%.1f MB" if v < 100 else "%.0f MB") % v
    return "%.2f GB" % (v / 1024.0)


def fmt_speed(bps):
    return fmt_size(bps).replace(" B", " B/s").replace("KB", "KB/s").replace("MB", "MB/s").replace("GB", "GB/s")


class PingSeries:
    """10 sampel latensi terakhir (ms, -1 = gagal): rata-rata & jitter."""

    def __init__(self):
        self.s = collections.deque(maxlen=10)

    def add(self, ms):
        self.s.append(ms)

    def clear(self):
        self.s.clear()

    def avg(self):
        v = [x for x in list(self.s) if x >= 0]
        return int(sum(v) / len(v)) if v else -1

    def jitter(self):
        v = list(self.s)
        d = [abs(b - a) for a, b in zip(v, v[1:]) if a >= 0 and b >= 0]
        return int(sum(d) / len(d)) if d else 0


def ping_text(ms):
    return "-- ms" if ms < 0 else "%d ms" % ms


def ping_level(ms):
    """0 bagus, 1 sedang, 2 buruk, -1 belum ada."""
    if ms < 0:
        return -1
    return 0 if ms < 80 else (1 if ms < 160 else 2)


class Meter:
    """Kecepatan up/down (byte/detik, dihaluskan) dari penghitung total."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.t = None
        self.up0 = self.down0 = 0
        self.up = self.down = 0.0

    def update(self, up, down, now=None):
        now = time.time() if now is None else now
        if self.t is None or up < self.up0 or down < self.down0:
            self.t, self.up0, self.down0 = now, up, down
            self.up = self.down = 0.0
            return
        dt = now - self.t
        if dt < 0.4:
            return
        self.up = self.up * 0.35 + ((up - self.up0) / dt) * 0.65
        self.down = self.down * 0.35 + ((down - self.down0) / dt) * 0.65
        self.t, self.up0, self.down0 = now, up, down


def resource_path(rel):
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


class Controller:
    """Logika utama, terpisah dari GUI supaya bisa dipakai juga lewat --cli."""

    def __init__(self, log):
        self.log = log
        self.relay = None
        self.stats = relay.Stats()
        self.running = False
        self.cfg = None
        self.host = ""
        self.via = "wifi"              # wifi | usb (terdeteksi otomatis)
        self.ping_hop = PingSeries()   # ke HP sumber (WiFi Direct / USB)
        self.ping_net = PingSeries()   # internet lewat HP sumber
        self._up = None
        self._ping_gen = 0

    def _probe_candidates(self, cfg, port, timeout=1.2):
        """Coba HP terakhir, lalu 192.168.49.1 dan gateway. Return host atau None."""
        cands = []
        last = (cfg.get("last_host") or "").strip()
        if last:
            cands.append(last)
        for h in winnet.candidate_hosts():
            if h not in cands:
                cands.append(h)
        for h in cands:
            if relay.probe(h, port, timeout):
                return h
        return None

    def _join_hotspot(self, cfg, port):
        """WiFi PC -> hotspot HP sumber (otomatis). Return host bila HP ketemu."""
        ssid = (cfg.get("ssid") or "").strip()
        if not (winnet.IS_WIN and ssid and int(cfg.get("wifi_guard", 2)) == 2):
            return None
        if winnet.wlan_ssid() != ssid:
            self.log("Menyambungkan WiFi PC ke hotspot HP (%s)..." % ssid)
            ok, msg = winnet.wlan_connect(ssid, cfg.get("wifi_pass", ""))
            if not ok:
                self.log("Gagal menyambung WiFi: %s" % (msg or "hotspot HP belum menyala / di luar jangkauan"))
                return None
        for _ in range(10):                  # tunggu tersambung + dapat IP (DHCP), maks ~15 dtk
            time.sleep(1.5)
            if winnet.wlan_ssid() == ssid:
                h = self._probe_candidates(cfg, port)
                if h:
                    return h
        return None

    def resolve_host(self, cfg):
        """Otomatis: HP terakhir -> WiFi Direct/gateway -> sambung WiFi ke hotspot HP -> kabel USB (adb)."""
        port = int(cfg["port"])
        self.via = "wifi"
        self.log("Mencari HP sumber...")
        h = self._probe_candidates(cfg, port) or self._join_hotspot(cfg, port)
        if h:
            self.log("HP sumber ketemu: %s" % h)
            self._found = h
            return h, port
        if winnet.find_adb() or (winnet.IS_WIN and winnet.download_adb(self.log)):
            ok, msg = winnet.adb_forward(int(cfg["usb_port"]), port)
            if ok:
                self.via = "usb"
                self.log("HP sumber ketemu lewat kabel USB.")
                self._found = ""
                return "127.0.0.1", int(cfg["usb_port"])
        self.log("HP sumber tidak ketemu. Pastikan 'MULAI BAGIKAN' aktif di HP, lalu sambungkan WiFi PC ke hotspot HP "
                 "(%s) atau colok kabel USB (USB debugging aktif)." % (cfg.get("ssid") or "DIRECT-SS-..."))
        return None, 0

    def start(self, cfg):
        if self.running:
            return False
        if winnet.proxy_dirty():
            try:
                winnet.restore_system_proxy()
                self.log("Proxy sistem dari sesi sebelumnya dipulihkan.")
            except Exception:
                pass
        host, port = self.resolve_host(cfg)
        if not host:
            return False
        up = relay.Upstream(host, port, cfg["user"], cfg["pass"])
        ok, msg, ms = relay.self_test(up)
        if not ok and "password" in msg and cfg["pass"] == "starnett":
            # HP masih versi lama: password bawaannya "sockshare"
            up2 = relay.Upstream(host, port, cfg["user"], "sockshare")
            ok2, msg2, ms2 = relay.self_test(up2)
            if ok2:
                self.log("HP sumber versi lama terdeteksi (password lama dipakai). Update app HP ke versi terbaru.")
                up, ok, msg, ms = up2, ok2, msg2, ms2
        if not ok:
            self.log("Tes ke HP gagal: %s" % msg)
            if "password" in msg or "auth" in msg:
                self.log("Cek username/password SOCKS (bawaan: yt / starnett).")
            elif self.via == "usb":
                self.log("Pastikan 'MULAI BAGIKAN' aktif di HP dan USB debugging menyala.")
            return False
        self.log("Tes OK lewat HP (%s, %d ms)" % (msg, ms))
        self.stats = relay.Stats()
        self.relay = relay.Relay(int(cfg["local_port"]), up, self.stats)
        try:
            self.relay.start()
        except OSError as e:
            self.log("Port lokal %s tidak bisa dipakai: %s" % (cfg["local_port"], e))
            return False
        if cfg["set_proxy"]:
            try:
                if winnet.set_system_proxy(int(cfg["local_port"])):
                    self.log("Proxy sistem Windows aktif -> 127.0.0.1:%s" % cfg["local_port"])
            except Exception as e:
                self.log("Gagal set proxy sistem: %s" % e)
        self.cfg = cfg
        self.host = "%s:%d" % (host, port)
        if self.via == "wifi" and getattr(self, "_found", ""):
            try:
                c2 = winnet.load_cfg()
                c2["last_host"] = self._found
                winnet.save_cfg(c2)
            except Exception:
                pass
        self._up = up
        self.running = True
        self.ping_hop.clear()
        self.ping_net.clear()
        self._ping_gen += 1
        threading.Thread(target=self._ping_loop, args=(self._ping_gen,), daemon=True).start()
        threading.Thread(target=self._guard_loop, args=(self._ping_gen,), daemon=True).start()
        self.log("Tersambung. Relay lokal 127.0.0.1:%s (HTTP + SOCKS5)" % cfg["local_port"])
        return True

    def _guard_loop(self, gen):
        """Jaga WiFi PC: tetap di hotspot HP sumber, jangan pindah ke WiFi lain (hanya mode WiFi)."""
        next_try = 0.0
        warned = None
        while self.running and gen == self._ping_gen:
            for _ in range(8):              # tidur 4 dtk, tapi responsif saat stop
                if not self.running or gen != self._ping_gen:
                    return
                time.sleep(0.5)
            cfg = self.cfg or {}
            mode = int(cfg.get("wifi_guard", 2))
            ssid = (cfg.get("ssid") or "").strip()
            if self.via != "wifi" or mode == 0 or not ssid or not winnet.IS_WIN:
                continue
            cur = winnet.wlan_ssid()
            if cur == ssid:
                warned = None
                continue
            if mode == 2:
                if time.time() >= next_try:
                    next_try = time.time() + 12
                    self.log("WiFi PC %s. Menyambung ulang ke hotspot HP (%s)..."
                             % (("pindah ke '%s'" % cur) if cur else "terputus", ssid))
                    ok, msg = winnet.wlan_connect(ssid, cfg.get("wifi_pass", ""))
                    if not ok:
                        self.log("Gagal: %s" % (msg or "hotspot HP tidak terlihat"))
            elif cur and cur != warned:
                warned = cur
                self.log("Peringatan: WiFi PC tersambung ke '%s', bukan hotspot HP (%s). Sambungan bisa putus." % (cur, ssid))

    def _reconnect(self):
        """Cari HP sumber lagi dan arahkan relay ke alamat baru tanpa memutus proxy lokal."""
        cfg = self.cfg or {}
        self.log("Koneksi ke HP sumber putus. Menyambung ulang...")
        host, port = self.resolve_host(cfg)
        if not host or self._up is None:
            return False
        self._up.host, self._up.port = host, port
        self.host = "%s:%d" % (host, port)
        self.log("Tersambung kembali ke HP sumber (%s)." % self.host)
        return True

    def _ping_loop(self, gen):
        fails = 0
        while self.running and gen == self._ping_gen:
            up = self._up
            if up is None:
                break
            # 1) HP sumber: waktu TCP connect
            t0 = time.time()
            try:
                s = socket.create_connection((up.host, up.port), timeout=3)
                s.close()
                self.ping_hop.add(int((time.time() - t0) * 1000))
                fails = 0
            except OSError:
                self.ping_hop.add(-1)
                fails += 1
                if fails >= 3 and (self.cfg or {}).get("auto_reconnect", True):
                    if self._reconnect():
                        fails = 0
                    else:
                        fails = 0
                        for _ in range(10):     # jeda 5 dtk sebelum mencoba lagi
                            if not self.running or gen != self._ping_gen:
                                return
                            time.sleep(0.5)
                    continue
            # 2) internet: SOCKS5 CONNECT 1.1.1.1:443 lewat HP sumber (end-to-end)
            t1 = time.time()
            try:
                s = relay.socks5_connect(up, "1.1.1.1", 443, timeout=4)
                s.close()
                self.ping_net.add(int((time.time() - t1) * 1000))
            except Exception:
                self.ping_net.add(-1)
            for _ in range(8):  # tidur 4 dtk, tapi responsif saat stop
                if not self.running or gen != self._ping_gen:
                    return
                time.sleep(0.5)

    def stop(self):
        if not self.running and not winnet.proxy_dirty():
            return
        self.running = False
        if self.relay:
            self.relay.stop()
            self.relay = None
        try:
            winnet.restore_system_proxy()
        except Exception:
            pass
        if self.via == "usb" and self.cfg:
            winnet.adb_forward_remove(int(self.cfg["usb_port"]))
        self.log("Terputus. Proxy sistem dikembalikan.")


# ======================= CLI =======================

def run_cli(argv):
    import argparse
    ap = argparse.ArgumentParser(prog=APP_NAME, description="StarDevNett (CLI)")
    ap.add_argument("--cli", action="store_true")
    ap.add_argument("--port", type=int)
    ap.add_argument("--user")
    ap.add_argument("--password")
    ap.add_argument("--local-port", type=int)
    ap.add_argument("--no-system-proxy", action="store_true")
    a = ap.parse_args(argv)
    cfg = winnet.load_cfg()
    if a.port: cfg["port"] = a.port
    if a.user is not None: cfg["user"] = a.user
    if a.password is not None: cfg["pass"] = a.password
    if a.local_port: cfg["local_port"] = a.local_port
    if a.no_system_proxy: cfg["set_proxy"] = False
    c = Controller(lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
    if not c.start(cfg):
        return 1
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        c.stop()
    return 0


# ======================= GUI (tampilan sama dengan app HP) =======================

BG = "#060914"
CARD = "#10151D"             # kartu HP (#0D1117 transparan) di atas latar foto
CARD_STROKE = "#2B3038"
FIELD = "#1A1F28"
GHOST = "#1B2029"
GHOST_STROKE = "#3A4049"
ACCENT = "#E0A94A"
ACCENT_TXT = "#1A0F0A"
TXT = "#F4F2EE"
MUTED = "#B9B4AC"
OK = "#5FD08A"
BAD = "#FF6B6B"


def _rr(x1, y1, x2, y2, r):
    """Titik poligon persegi membulat (dipakai dengan smooth=True)."""
    return [x1 + r, y1, x1 + r, y1, x2 - r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y1 + r,
            x2, y2 - r, x2, y2 - r, x2, y2, x2 - r, y2, x2 - r, y2, x1 + r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y2 - r, x1, y1 + r, x1, y1 + r, x1, y1]


class CText:
    """Teks di Canvas dengan API .config(text=, fg=) seperti Label."""

    def __init__(self, cv, item):
        self.cv = cv
        self.item = item

    def config(self, text=None, fg=None, **kw):
        opts = {}
        if text is not None:
            opts["text"] = text
        if fg is not None:
            opts["fill"] = fg
        if opts:
            self.cv.itemconfig(self.item, **opts)

    configure = config


class CButton:
    """Tombol membulat di Canvas: primary (aksen) atau ghost (transparan), sama seperti di HP."""
    KINDS = {"primary": (ACCENT, ACCENT, ACCENT_TXT, "#F0BC62"),
             "ghost": (GHOST, GHOST_STROKE, TXT, "#252B36")}

    def __init__(self, cv, x, y, w, h, text, kind, cmd, size=11, radius=12):
        self.cv = cv
        self.cmd = cmd
        self.kind = kind
        self.enabled = True
        self.tag = "btn%d" % id(self)
        self.bg = cv.create_polygon(_rr(x, y, x + w, y + h, radius), smooth=True, tags=(self.tag,))
        self.tx = cv.create_text(x + w / 2.0, y + h / 2.0, text=text, tags=(self.tag,),
                                 font=("Segoe UI", size, "bold"))
        cv.tag_bind(self.tag, "<Button-1>", self._click)
        cv.tag_bind(self.tag, "<Enter>", lambda e: self._paint(True))
        cv.tag_bind(self.tag, "<Leave>", lambda e: self._paint(False))
        self._paint(False)

    def _paint(self, hover):
        fill, line, fg, hov = self.KINDS[self.kind]
        if not self.enabled:
            fill, line, fg = "#141922", "#242A33", "#6E7480"
        elif hover:
            fill = hov
        self.cv.itemconfig(self.bg, fill=fill, outline=line)
        self.cv.itemconfig(self.tx, fill=fg)
        try:
            self.cv.config(cursor="hand2" if (hover and self.enabled) else "")
        except Exception:
            pass

    def _click(self, _e):
        if self.enabled and self.cmd:
            self.cmd()

    def set(self, text=None, kind=None, enabled=None):
        if text is not None:
            self.cv.itemconfig(self.tx, text=text)
        if kind is not None:
            self.kind = kind
        if enabled is not None:
            self.enabled = enabled
        self._paint(False)


def run_gui():
    import tkinter as tk
    from tkinter import messagebox

    W = 460                      # lebar konten (px), sama proporsinya dengan layar HP
    PADX = 18
    CW = W - 2 * PADX
    H_CONTENT = 1044

    root = tk.Tk()
    root.title("%s - Berbagi data seluler" % APP_NAME)
    root.configure(bg=BG)
    root.geometry("%dx%d" % (W + 18, 860))
    root.minsize(W + 18, 560)
    root.resizable(False, True)
    try:
        root.iconbitmap(resource_path(os.path.join("assets", "icon.ico")))
    except Exception:
        pass

    cfg = winnet.load_cfg()
    logq = queue.Queue()
    ctl = Controller(lambda m: logq.put(m))
    busy = {"v": False}

    sb = tk.Scrollbar(root, orient="vertical")
    cv = tk.Canvas(root, width=W, bg=BG, highlightthickness=0, yscrollcommand=sb.set)
    sb.config(command=cv.yview)
    sb.pack(side="right", fill="y")
    cv.pack(side="left", fill="both", expand=True)
    cv.config(scrollregion=(0, 0, W, H_CONTENT))
    cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(int(-e.delta / 120), "units"))
    try:
        bg_img = tk.PhotoImage(file=resource_path(os.path.join("assets", "bg_main.png")))
        cv.create_image(0, 0, image=bg_img, anchor="nw")
        root._bg = bg_img
    except Exception:
        pass

    def T(x, y, text, size=10, color=TXT, bold=False, anchor="nw", width=None):
        kw = {"text": text, "fill": color, "anchor": anchor,
              "font": ("Segoe UI", size, "bold" if bold else "normal")}
        if width:
            kw["width"] = width
        return CText(cv, cv.create_text(x, y, **kw))

    def box(x, y, w, h, r=18):
        cv.create_polygon(_rr(x, y, x + w, y + h, r), smooth=True, fill=CARD, outline=CARD_STROKE)

    # ---- header: logo + judul + tombol Pengaturan ----
    try:
        img = tk.PhotoImage(file=resource_path(os.path.join("assets", "logo.png")))
        img = img.subsample(max(1, img.width() // 36))
        cv.create_image(PADX, 24, image=img, anchor="nw")
        root._logo = img
    except Exception:
        pass
    T(PADX + 46, 22, APP_NAME, 15, TXT, True)
    T(PADX + 46, 47, "Berbagi data seluler antar HP  \u00b7  v%s" % VERSION, 9, MUTED)
    CButton(cv, PADX, 80, CW, 40, "\u2699  PENGATURAN", "ghost", lambda: open_settings(), size=10)

    # ---- kartu SAMBUNG (PC penerima) ----
    y = 210
    box(PADX, y, CW, 216)
    T(PADX + 16, y + 16, "SAMBUNG \u00b7 PC PENERIMA", 10, TXT, True)
    tv_status = T(PADX + CW - 16, y + 16, "Terputus", 10, MUTED, True, anchor="ne")
    T(PADX + 16, y + 42, "HP sumber dicari otomatis lewat WiFi Direct atau kabel USB. "
      "Kalau WiFi hotspot HP tidak muncul di daftar WiFi, pakai tombol WPS.", 9, MUTED, width=CW - 32)
    btn = CButton(cv, PADX + 16, y + 100, CW - 32, 46, "SAMBUNG", "primary", lambda: toggle(), size=12)
    btn_wps = CButton(cv, PADX + 16, y + 156, CW - 32, 42, "SAMBUNG LEWAT WPS", "ghost",
                      lambda: start_wps(), size=10)

    # ---- kartu statistik ----
    SW = (CW - 10) // 2

    def stat(x, y, w, h, title, value, sub=None, vcolor=TXT):
        box(x, y, w, h, 14)
        T(x + 12, y + 9, title, 8, MUTED)
        tv = T(x + 12, y + 25, value, 13, vcolor, True)
        ts = T(x + 12, y + 52, sub, 9, MUTED) if sub is not None else None
        return tv, ts

    y = 438
    tv_dspeed, tv_dtotal = stat(PADX, y, SW, 76, "\u2193 Download", "0 B/s", "Total 0 B")
    tv_uspeed, tv_utotal = stat(PADX + SW + 10, y, SW, 76, "\u2191 Upload", "0 B/s", "Total 0 B")
    y += 86
    tv_conn, _ = stat(PADX, y, SW, 56, "Koneksi", "0 aktif")
    tv_all, _ = stat(PADX + SW + 10, y, SW, 56, "Total data", "0 B")
    y += 66
    tv_ping, tv_ping_sub = stat(PADX, y, CW, 78, "Ping", "-- ms", "Belum tersambung")

    # ---- kartu proxy lokal (tetap sama seperti sebelumnya) ----
    y += 90
    box(PADX, y, CW, 150)
    T(PADX + 16, y + 14, "PROXY LOKAL DI PC", 10, TXT, True)
    T(PADX + 16, y + 44, "Port lokal", 9, MUTED)
    v_local = tk.StringVar(value=str(cfg["local_port"]))
    v_sys = tk.BooleanVar(value=bool(cfg["set_proxy"]))
    e_local = tk.Entry(cv, textvariable=v_local, bg=FIELD, fg=TXT, insertbackground=TXT, relief="flat",
                       highlightthickness=1, highlightbackground=GHOST_STROKE, highlightcolor=ACCENT,
                       font=("Segoe UI", 10))
    cv.create_window(PADX + 92, y + 40, window=e_local, anchor="nw", width=84, height=26)
    chk = tk.Checkbutton(cv, text="Atur proxy sistem Windows otomatis (browser, Windows Update, dll)",
                         variable=v_sys, bg=CARD, fg=TXT, selectcolor=FIELD, activebackground=CARD,
                         activeforeground=TXT, font=("Segoe UI", 9), wraplength=CW - 44, justify="left")
    cv.create_window(PADX + 12, y + 72, window=chk, anchor="nw")
    T(PADX + 16, y + 114, "Aplikasi yang tidak ikut proxy sistem: set manual SOCKS5 127.0.0.1:port lokal "
      "(tanpa login).", 8, MUTED, width=CW - 32)

    # ---- kartu log ----
    y += 162
    box(PADX, y, CW, 190)
    T(PADX + 16, y + 14, "LOG", 10, TXT, True)
    logbox = tk.Text(cv, bg="#0A0E14", fg=MUTED, relief="flat", font=("Consolas", 9), wrap="word",
                     highlightthickness=1, highlightbackground=CARD_STROKE, state="disabled")
    cv.create_window(PADX + 12, y + 40, window=logbox, anchor="nw", width=CW - 24, height=138)

    def log(msg):
        logbox.config(state="normal")
        logbox.insert("end", time.strftime("%H:%M:%S ") + msg + "\n")
        logbox.see("end")
        logbox.config(state="disabled")

    def read_cfg(silent=False):
        try:
            c = winnet.load_cfg()          # termasuk pengaturan (WiFi, sambung ulang, port, dll)
            c.update({"local_port": int(v_local.get()), "set_proxy": bool(v_sys.get())})
            if not (0 < c["local_port"] < 65536):
                raise ValueError
            return c
        except ValueError:
            if not silent:
                messagebox.showerror(APP_NAME, "Port harus angka 1-65535.")
            return None

    def set_busy(b):
        busy["v"] = b
        btn.set(enabled=not b)
        btn_wps.set(enabled=(not b) and (not ctl.running))

    def after_state():
        if ctl.running:
            btn.set(text="PUTUSKAN", kind="ghost")
            btn_wps.set(enabled=False)
            tv_status.config(text="Tersambung", fg=OK)
        else:
            btn.set(text="SAMBUNG", kind="primary")
            btn_wps.set(enabled=True)
            tv_status.config(text="Terputus", fg=MUTED)

    def toggle():
        if busy["v"]:
            return
        if ctl.running:
            set_busy(True)

            def work_stop():
                ctl.stop()
                wps.disconnect()
                root.after(0, lambda: (set_busy(False), after_state()))
            threading.Thread(target=work_stop, daemon=True).start()
            return
        c = read_cfg()
        if not c:
            return
        winnet.save_cfg(c)
        set_busy(True)
        tv_status.config(text="Menyambung...", fg=ACCENT)

        def work_start():
            ctl.start(c)
            root.after(0, lambda: (set_busy(False), after_state()))
        threading.Thread(target=work_start, daemon=True).start()

    def start_wps():
        """WPS / WiFi Direct: sambung ke HP sumber tanpa nama & password WiFi, lalu jalankan relay."""
        if busy["v"] or ctl.running:
            return
        c = read_cfg()
        if not c:
            return
        winnet.save_cfg(c)
        set_busy(True)
        tv_status.config(text="Mencari HP (WPS)...", fg=ACCENT)
        log("WPS: mencari HP sumber lewat WiFi Direct (eksperimental). Terima undangan di HP sumber bila muncul.")

        def work():
            host = wps.connect(lambda m: logq.put(m), hint=c.get("wps_hint", ""))
            if host:
                d = winnet.load_cfg()
                d["last_host"] = host
                winnet.save_cfg(d)
                c["last_host"] = host
                if not ctl.start(c):
                    wps.disconnect()
            root.after(0, lambda: (set_busy(False), after_state()))
        threading.Thread(target=work, daemon=True).start()

    # ---- dialog Pengaturan ----
    GUARD_TXT = {2: "Otomatis: sambung ke hotspot HP, WiFi lain diputus",
                 1: "Hanya peringatan",
                 0: "Mati"}

    def open_settings():
        win = tk.Toplevel(root)
        win.title("Pengaturan")
        win.configure(bg=BG)
        win.resizable(False, False)
        win.transient(root)
        try:
            win.iconbitmap(resource_path(os.path.join("assets", "icon.ico")))
        except Exception:
            pass
        cur = winnet.load_cfg()

        def save(**kw):
            d = winnet.load_cfg()
            d.update(kw)
            winnet.save_cfg(d)
            if ctl.cfg:
                ctl.cfg.update(kw)      # langsung berlaku di sesi yang sedang berjalan

        def sec(title):
            f = tk.Frame(win, bg=CARD, highlightthickness=1, highlightbackground=CARD_STROKE)
            f.pack(fill="x", padx=16, pady=(10, 0), ipadx=12, ipady=10)
            tk.Label(f, text=title, bg=CARD, fg=TXT, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=12)
            return f

        def note(parent, text):
            tk.Label(parent, text=text, bg=CARD, fg=MUTED, font=("Segoe UI", 8), wraplength=390,
                     justify="left").pack(anchor="w", padx=12, pady=(4, 0))

        def field(parent, label, var, show=None, width=14):
            col = tk.Frame(parent, bg=CARD)
            col.pack(side="left", fill="x", expand=True, padx=(12, 0))
            tk.Label(col, text=label, bg=CARD, fg=MUTED, font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 2))
            tk.Entry(col, textvariable=var, show=show or "", width=width, bg=FIELD, fg=TXT,
                     insertbackground=TXT, relief="flat", highlightthickness=1,
                     highlightbackground=GHOST_STROKE, highlightcolor=ACCENT,
                     font=("Segoe UI", 10)).pack(fill="x", ipady=4)

        # -- Jaga WiFi --
        b1 = sec("JAGA WIFI PC")
        note(b1, "Bila WiFi PC pindah ke jaringan lain saat memakai HP sumber:")
        gv = {"v": int(cur.get("wifi_guard", 2))}
        gbtn = tk.Button(b1, text=GUARD_TXT[gv["v"]], bg=GHOST, fg=TXT, relief="flat",
                         activebackground="#252B36", activeforeground=TXT, font=("Segoe UI", 10),
                         cursor="hand2")

        def cycle():
            gv["v"] = {2: 1, 1: 0, 0: 2}[gv["v"]]
            gbtn.config(text=GUARD_TXT[gv["v"]])
            save(wifi_guard=gv["v"])
        gbtn.config(command=cycle)
        gbtn.pack(fill="x", padx=12, pady=(6, 0), ipady=5)
        v_ssid = tk.StringVar(value=cur.get("ssid", ""))
        v_wpass = tk.StringVar(value=cur.get("wifi_pass", ""))
        r1 = tk.Frame(b1, bg=CARD)
        r1.pack(fill="x", pady=(10, 0))
        field(r1, "Nama hotspot HP sumber", v_ssid)
        field(r1, "Password hotspot", v_wpass, "*")
        note(b1, "Samakan dengan nama & password WiFi di HP sumber (bawaan: DIRECT-SS-StarNett / starnett123).")

        # -- WPS --
        b2 = sec("WPS (WIFI DIRECT) \u00b7 EKSPERIMENTAL")
        v_hint = tk.StringVar(value=cur.get("wps_hint", ""))
        r2 = tk.Frame(b2, bg=CARD)
        r2.pack(fill="x", pady=(6, 0))
        field(r2, "Nama HP sumber (opsional)", v_hint, width=30)
        note(b2, "Dipakai tombol SAMBUNG LEWAT WPS untuk memilih HP bila ada beberapa perangkat WiFi Direct. "
                 "Kosongkan untuk memilih yang pertama ketemu.")

        # -- Sambungan --
        b3 = sec("SAMBUNGAN")
        v_re = tk.BooleanVar(value=bool(cur.get("auto_reconnect", True)))
        v_as = tk.BooleanVar(value=bool(cur.get("auto_start", False)))
        for text, var, key in (("Sambung ulang otomatis bila koneksi ke HP sumber putus", v_re, "auto_reconnect"),
                               ("Sambung otomatis saat aplikasi dibuka", v_as, "auto_start")):
            tk.Checkbutton(b3, text=text, variable=var, bg=CARD, fg=TXT, selectcolor=FIELD,
                           activebackground=CARD, activeforeground=TXT, font=("Segoe UI", 9),
                           command=lambda k=key, v=var: save(**{k: bool(v.get())}),
                           wraplength=390, justify="left").pack(anchor="w", padx=8, pady=(4, 0))

        # -- Lanjutan --
        b4 = sec("LANJUTAN \u00b7 LOGIN SOCKS KE HP SUMBER")
        v_port = tk.StringVar(value=str(cur.get("port", 1080)))
        v_user = tk.StringVar(value=cur.get("user", ""))
        v_pass = tk.StringVar(value=cur.get("pass", ""))
        r4 = tk.Frame(b4, bg=CARD)
        r4.pack(fill="x", pady=(6, 0))
        field(r4, "Port", v_port, width=8)
        field(r4, "Username", v_user, width=8)
        field(r4, "Password", v_pass, "*", width=8)
        note(b4, "Bawaan: 1080 / yt / starnett. Ubah hanya bila HP sumber memakai login berbeda.")

        def close():
            try:
                port = int(v_port.get())
                if not 0 < port < 65536:
                    raise ValueError
            except ValueError:
                messagebox.showerror(APP_NAME, "Port harus angka 1-65535.")
                return
            save(ssid=v_ssid.get().strip(), wifi_pass=v_wpass.get(), wps_hint=v_hint.get().strip(),
                 port=port, user=v_user.get(), **{"pass": v_pass.get()})
            win.destroy()
        tk.Button(win, text="SIMPAN & TUTUP", bg=ACCENT, fg=ACCENT_TXT, activebackground="#F0BC62",
                  relief="flat", font=("Segoe UI", 10, "bold"), cursor="hand2",
                  command=close).pack(fill="x", padx=16, pady=(12, 16), ipady=7)
        win.protocol("WM_DELETE_WINDOW", close)
        win.grab_set()

    meter = Meter()
    last = {"up": 0, "down": 0}

    def tick():
        try:
            while True:
                log(logq.get_nowait())
        except queue.Empty:
            pass
        if ctl.running:
            s_ = ctl.stats
            last["up"], last["down"] = s_.up, s_.down
            meter.update(s_.up, s_.down)
            tv_conn.config(text="%d aktif" % s_.conns)
        else:
            meter.reset()
            tv_conn.config(text="0 aktif")
        if ctl.running:
            a = ctl.ping_net.avg()
            col = {0: OK, 1: ACCENT, 2: BAD}.get(ping_level(a), TXT)
            tv_ping.config(text=ping_text(a), fg=col)
            tv_ping_sub.config(text="HP sumber %s  \u00b7  jitter %d ms"
                               % (ping_text(ctl.ping_hop.avg()), ctl.ping_net.jitter()))
        else:
            tv_ping.config(text="-- ms", fg=TXT)
            tv_ping_sub.config(text="Belum tersambung")
        tv_dspeed.config(text=fmt_speed(meter.down))
        tv_uspeed.config(text=fmt_speed(meter.up))
        tv_dtotal.config(text="Total " + fmt_size(last["down"]))
        tv_utotal.config(text="Total " + fmt_size(last["up"]))
        tv_all.config(text=fmt_size(last["up"] + last["down"]))
        # status mengikuti koneksi (mis. putus sendiri)
        if not busy["v"]:
            after_state()
        root.after(500, tick)

    def on_close():
        try:
            ctl.stop()
            wps.disconnect()
        finally:
            root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    log("%s %s siap. Tekan SAMBUNG (HP sumber dicari otomatis), atau SAMBUNG LEWAT WPS bila WiFi hotspot tidak muncul."
        % (APP_NAME, VERSION))
    if winnet.proxy_dirty():
        try:
            winnet.restore_system_proxy()
            log("Proxy sistem dari sesi sebelumnya dipulihkan.")
        except Exception:
            pass
    tick()
    if cfg.get("auto_start"):
        root.after(1200, toggle)     # Pengaturan: sambung otomatis saat dibuka
    root.mainloop()


if __name__ == "__main__":
    if "--cli" in sys.argv:
        sys.exit(run_cli(sys.argv[1:]))
    run_gui()
