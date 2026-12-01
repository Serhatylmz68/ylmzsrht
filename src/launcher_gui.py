#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AI Bridge (ylmzsrht) — sade, yüksek okunurluklu kontrol merkezi penceresi.

  ylmzsrht-bridge-gui [--prefill "..."]
      Projede aktif görev varsa İzleme ekranı, yoksa Yeni Görev formu açılır.
      Sağ kartta Uygulayıcı olarak Gemini veya Claude (sonnet/opus/haiku + efor) seçilebilir.
      Gelişmiş ayarlar açılır-kapanır çekmecededir; izleme ekranında canlı akış, Diff, PLAN.md,
      MEMORY.md ve tur ortası Model Değiştir desteği bulunur.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

CODE = Path(__file__).resolve().parent          # ~/.ai-bridge-ylmzsrht
FALLBACK_NOTICE: str | None = None


def _is_writable_dir(p: Path) -> bool:
    try:
        rp = p.resolve()
        win_dir = Path(os.environ.get("WINDIR", r"C:\Windows")).resolve()
        if rp == win_dir or win_dir in rp.parents:
            return False
        rp.mkdir(parents=True, exist_ok=True)
        probe = rp / ".bridge_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _project_root() -> Path:
    global FALLBACK_NOTICE
    if os.environ.get("AI_BRIDGE_ROOT"):
        return Path(os.environ["AI_BRIDGE_ROOT"]).resolve()
    cand = Path.cwd().resolve()
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, encoding="utf-8",
                           errors="replace", timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode == 0 and r.stdout.strip():
            cand = Path(r.stdout.strip()).resolve()
    except (OSError, subprocess.TimeoutExpired):
        pass
    if _is_writable_dir(cand):
        return cand
    fb = (Path.home() / "Desktop" / "ai-genel").resolve()
    fb.mkdir(parents=True, exist_ok=True)
    FALLBACK_NOTICE = f"Sistem klasörü yerine '{fb.name}' çalışma klasörü seçildi."
    return fb


ROOT = _project_root()
BRIDGE = ROOT / ".bridge"
LOGS = BRIDGE / "logs"
F_STATE = BRIDGE / "state.json"
F_MODELS = CODE / "models.json"
F_REQUEST = BRIDGE / "launch_request.json"
ORCH = CODE / "orchestrator.py"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def set_root(path: Path) -> None:
    global ROOT, BRIDGE, LOGS, F_STATE, F_REQUEST
    ROOT = Path(path).resolve()
    BRIDGE = ROOT / ".bridge"
    LOGS = BRIDGE / "logs"
    F_STATE = BRIDGE / "state.json"
    F_REQUEST = BRIDGE / "launch_request.json"


EFFORTS = ("low", "medium", "high", "xhigh", "max")
EFFORT_SUFFIX = re.compile(r"-(low|medium|high|xhigh|max)$")
PLAN_MODELS = ("opus", "sonnet")
REVIEW_MODELS = ("sonnet", "opus")
CLAUDE_EXEC_MODELS = ("sonnet", "opus", "haiku")
PLANNERS = (("claude", "Claude"), ("gemini", "Gemini"))
EXECUTORS = (("gemini", "Gemini"), ("claude", "Claude"))
CLAUDE_EXEC_PROFILE_DEFAULTS = {
    "ekonomik": ("sonnet", "low"),
    "dengeli": ("sonnet", "medium"),
    "agir": ("sonnet", "high"),
}
PROFILES = (("ekonomik", "Ekonomik"), ("dengeli", "Dengeli"), ("agir", "Ağır"))
LEVELS = (
    ("1 — Sadece Soru (En Tasarruflu)", 1),
    ("2 — Kritik Nokta Kontrolü", 2),
    ("3 — Tam Denetim Döngüsü", 3),
)
MODES = (("stateless (Her adımda yeni)", "stateless"), ("persistent (Tekil oturum)", "persistent"))
RUNNERS = (("cli (Otomatik)", "cli"), ("manual (Panoya Kopyala)", "manual"))
PLAN_MODES = (("Detaylı plan", "detayli"), ("Kısa plan — yalnızca gerekli iş", "kisa"))
BUDGET_OPTIONS = ("Limitsiz", "0.50", "1.00", "2.00", "5.00")
IN_SLUG = "Model adına dahil"
NO_EFFORT_LABEL = "Desteklenmiyor"
PLACEHOLDER = "Ne yapılmasını istiyorsun? Görevi, hatayı veya soruyu buraya yaz…"
IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
GEMINI_POINTER_MANUAL = ("AI Bridge sırası sende: `.bridge/NEXT_GEMINI_PROMPT.md` dosyasını oku ve "
                         "oradaki talimatları eksiksiz uygula. İş bitince MEMORY.md'ye imzanı atmayı unutma.")

STATUS_TR = {
    "PLANNING": ("Plan hazırlanıyor…", "#e59a4c"),
    "WAITING_APPROVAL": ("Plan onayını bekliyor", "#facc15"),
    "RUNNING_GEMINI": ("Uygulayıcı çalışıyor…", "#60a5fa"),
    "RUNNING_CLAUDE": ("Kontrol ediliyor…", "#e59a4c"),
    "RUNNING": ("Çalışıyor…", "#60a5fa"),
    "WAITING_GEMINI_MANUAL": ("Gemini'nin panelde çalışması bekleniyor", "#facc15"),
    "APPROVED": ("Onaylandı ✓", "#4ade80"),
    "STOPPED": ("Durduruldu", "#cbd5e1"),
    "ERROR": ("Hata oluştu", "#f87171"),
    "TIMEOUT": ("Zaman aşımı", "#f87171"),
    "LOOP_DETECTED": ("Döngü algılandı", "#f87171"),
    "MAX_ROUNDS_REACHED": ("Tur sınırı doldu", "#facc15"),
    "IDLE": ("Boşta", "#cbd5e1"),
    "WAITING_USER": ("Sana bir soru var", "#c084fc"),
}
ACTIVE = {"PLANNING", "RUNNING_GEMINI", "RUNNING_CLAUDE", "RUNNING"}

# Yüksek kontrastlı, yormayan koyu tema
BG = "#0f1218"
CARD = "#181d27"
CARD_ALT = "#12161f"
BORDER = "#2e3a4e"
INPUT = "#232b3b"
INPUT_HI = "#2d374b"
FG = "#f8fafc"
MUTED = "#cbd5e1"
SUBTLE = "#94a3b8"
ACCENT = "#3b82f6"
ACCENT_HI = "#2563eb"
CLAUDE_BTN = "#c87a28"
CLAUDE_BTN_HI = "#d98a36"
OK_BTN = "#16a34a"
OK_BTN_HI = "#15803d"
DANGER_BTN = "#b91c1c"
DANGER_BTN_HI = "#dc2626"
ERR = "#f87171"
OK = "#4ade80"
C_CLAUDE = "#e59a4c"
C_GEMINI = "#60a5fa"
C_USER = "#c084fc"

# En küçük yazı tipi 10pt — yüksek okunurluk
FONT_T = ("Segoe UI Semibold", 16)
FONT_H = ("Segoe UI Semibold", 12)
FONT_B = ("Segoe UI Semibold", 11)
FONT = ("Segoe UI", 11)
FONT_S = ("Segoe UI", 10)
FONT_SB = ("Segoe UI Semibold", 10)
FONT_M = ("Consolas", 10)


# ----------------------------------------------------------------------------- yardımcılar

def load_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def load_models() -> dict:
    return load_json(F_MODELS, {}) or {}


def save_models(m: dict) -> None:
    tmp = F_MODELS.with_name(F_MODELS.name + ".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, F_MODELS)


def gemini_models(m: dict) -> list[str]:
    slugs = list(m.get("available_gemini_models") or (m.get("gemini") or {}).get("known_models") or [])
    for p in (m.get("profiles") or {}).values():
        g = (p.get("gemini") or {}).get("model")
        if g and g not in slugs:
            slugs.append(g)
    return slugs


def gemini_families(m: dict) -> dict[str, list[str]]:
    """Gemini modellerini aile adına göre gruplar; her aile için seçilebilir efor listesini döndürür."""
    slugs = gemini_models(m)
    raw: dict[str, set[str]] = {}
    order: list[str] = []
    for s in slugs:
        mt = EFFORT_SUFFIX.search(s)
        base = s[:mt.start()] if mt else s
        if base not in raw:
            raw[base] = set()
            order.append(base)
        if mt:
            raw[base].add(mt.group(1))
    gcfg = m.get("gemini") or {}
    sup = gcfg.get("supports_effort", True)
    no_eff = gcfg.get("no_effort_models") or []
    out: dict[str, list[str]] = {}
    for base in order:
        if raw[base]:
            out[base] = [e for e in EFFORTS if e in raw[base]]
        elif sup and not any(base == pat or base.startswith(pat.rstrip("*")) for pat in no_eff):
            out[base] = list(EFFORTS)
        else:
            out[base] = []
    return out


def split_gemini_slug(slug: str | None, fams: dict[str, list[str]]) -> tuple[str, str]:
    """Tam slug veya aile adından (aile, efor) ikilisini çıkarır."""
    if not fams:
        return (slug or "", "high")
    mt = EFFORT_SUFFIX.search(slug or "")
    base = slug[:mt.start()] if mt and slug else (slug or "")
    if base not in fams:
        base = next(iter(fams))
    effs = fams.get(base) or []
    if mt and mt.group(1) in effs:
        return base, mt.group(1)
    if "high" in effs:
        return base, "high"
    return base, (effs[-1] if effs else "medium")


def compose_gemini_slug(fam: str, eff: str | None, m: dict) -> tuple[str, str | None]:
    """Seçilen aile + efordan known_models içindeki gerçek slug'ı üretir."""
    full = gemini_models(m)
    if fam and eff and f"{fam}-{eff}" in full:
        return f"{fam}-{eff}", eff
    return fam, (eff if eff in EFFORTS else None)


def dpi_aware() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def system_dpi() -> int:
    if os.name != "nt":
        return 96
    try:
        import ctypes
        dpi = int(ctypes.windll.user32.GetDpiForSystem())
        return dpi if dpi > 0 else 96
    except Exception:
        return 96


def rel(p: str) -> str:
    try:
        return Path(p).resolve().relative_to(ROOT).as_posix()
    except (ValueError, OSError):
        return Path(p).name or p


def short(s, n: int = 140) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def parse_ts(s: str) -> float:
    try:
        return dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").timestamp()
    except (ValueError, TypeError):
        return 0.0


def fmt_elapsed(sec: float) -> str:
    sec = max(0, int(sec))
    m, s = divmod(sec, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def clipboard_image_to(path: Path) -> bool:
    """Panodaki görüntüyü PNG olarak kaydeder (Windows PowerShell, STA)."""
    if os.name != "nt":
        return False
    p = str(path).replace("'", "''")
    ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
          "$i=[System.Windows.Forms.Clipboard]::GetImage(); "
          f"if($i){{$i.Save('{p}',[System.Drawing.Imaging.ImageFormat]::Png); 'OK'}}")
    try:
        r = subprocess.run(["powershell", "-STA", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=20,
                           creationflags=NO_WINDOW)
        return "OK" in r.stdout and path.exists()
    except (OSError, subprocess.TimeoutExpired):
        return False


def play_chime() -> None:
    if os.name != "nt":
        return
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        pass


# ----------------------------------------------------------------------------- akış okuyucu

class Feed:
    """Projenin .bridge/ dosyalarından 'kim ne yaptı' olaylarını artımlı okur."""

    SKIP = ("komutu:", "config güncellemesi", "STOP kaldırıldı", "Proje kökü:")

    def __init__(self, since: float):
        self.since = since
        self.offsets: dict[Path, int] = {}
        self.partial: dict[Path, str] = {}
        self.pending: dict[tuple, list] = {}
        self.last_change: dict[Path, float] = {}

    def _new_lines(self, p: Path) -> list[str]:
        try:
            size = p.stat().st_size
        except OSError:
            return []
        off = self.offsets.get(p, 0)
        if size < off:
            off = 0
        if size == off:
            return []
        with open(p, "rb") as f:
            f.seek(off)
            chunk = f.read(size - off)
        self.offsets[p] = size
        self.last_change[p] = time.time()
        text = self.partial.get(p, "") + chunk.decode("utf-8", "replace")
        lines = text.split("\n")
        self.partial[p] = lines.pop()
        return lines

    def poll(self) -> list[tuple]:
        ev: list[tuple] = []
        if not LOGS.is_dir():
            return ev
        for line in self._new_lines(LOGS / "bridge.log"):
            m = re.match(r"\[(\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d))\] (.*)", line)
            if not m or parse_ts(m.group(1)) < self.since - 1 or any(s in m.group(3) for s in self.SKIP):
                continue
            msg = m.group(3)
            kind = "deny" if msg.startswith("HATA") else "system"
            ev.append((m.group(2), kind, short(msg, 160), msg))
        for line in self._new_lines(LOGS / "guard.log"):
            m = re.match(r"\[(\d{4}-\d\d-\d\d (\d\d:\d\d:\d\d))\] (DENY|ok  ) .*?\| (.*)", line)
            if not m or parse_ts(m.group(1)) < self.since - 1:
                continue
            if m.group(3) == "DENY":
                ev.append((m.group(2), "deny", "⛔ engellendi: " + short(m.group(4), 150), m.group(4)))
            elif "arka plan → ön plan" in m.group(4):
                ev.append((m.group(2), "system", "↪ arka plan komutu ön plana alındı: " + short(m.group(4), 110),
                           m.group(4)))
        outs = [p for p in LOGS.glob("R*.out.txt") if p.stat().st_mtime >= self.since - 2]
        for p in sorted(outs, key=lambda x: x.stat().st_mtime):
            if "-CLAUDE-EXEC-" in p.name:
                who = "claude_exec"
            elif "-CLAUDE-" in p.name:
                who = "claude"
            else:
                who = "gemini"
            for line in self._new_lines(p):
                ev += self._parse(p, who, line)
        now = time.time()
        for key in list(self.pending):
            if now - self.last_change.get(key[0], 0) > 4:
                ev.append(self._flush(key))
        return [e for e in ev if e]

    def _flush(self, key):
        t, txt = self.pending.pop(key)
        first = " ".join(txt.strip().splitlines()[:2])
        return (t, "gemini", "💬 " + short(first, 170), txt.strip())

    def _parse(self, p: Path, who: str, line: str) -> list[tuple]:
        line = line.strip()
        if not line.startswith("{"):
            return []
        try:
            o = json.loads(line)
        except json.JSONDecodeError:
            return []
        t = dt.datetime.now().strftime("%H:%M:%S")
        out = []
        if who in ("claude", "claude_exec"):
            typ = o.get("type")
            if typ == "system" and o.get("subtype") == "init":
                out.append((t, who, f"oturum açıldı · {o.get('model', '')}", ""))
            elif typ == "assistant":
                for b in (o.get("message") or {}).get("content") or []:
                    if b.get("type") == "tool_use":
                        inp = b.get("input") or {}
                        arg = (inp.get("command") or inp.get("file_path") or inp.get("pattern")
                               or inp.get("path") or json.dumps(inp))
                        arg = rel(arg) if inp.get("file_path") else arg
                        icon = "⚙" if b.get("name") == "Bash" else "🔎"
                        out.append((t, who, f"{icon} {b.get('name')}: {short(arg, 120)}",
                                    json.dumps(inp, ensure_ascii=False, indent=1)))
                    elif b.get("type") == "text" and b.get("text", "").strip():
                        txt = b["text"].strip()
                        out.append((t, who, "💬 " + short(" ".join(txt.splitlines()[:2]), 170), txt))
            elif typ == "result":
                cost = o.get("total_cost_usd") or 0
                ok = o.get("subtype") == "success" and not o.get("is_error")
                out.append((t, who if ok else "deny",
                            f"{'tamamlandı' if ok else 'HATA: ' + str(o.get('subtype'))} · ${cost:.3f}", ""))
            return out
        if o.get("event") == "init":
            model = (o.get("init") or {}).get("model", "")
            out.append((t, "gemini", f"oturum açıldı · {model}", o.get("conversation_id", "")))
            return out
        su = o.get("step_update") or {}
        key = (p, su.get("step_index"))
        for k in [k for k in self.pending if k[0] == p and k != key]:
            out.append(self._flush(k))
        if su.get("step_type") == "agent_response" and su.get("text_delta"):
            cur = self.pending.setdefault(key, [t, ""])
            cur[1] += su["text_delta"]
        elif su.get("step_type") == "agent_response" and su.get("state") == "DONE" and key in self.pending:
            out.append(self._flush(key))
        elif su.get("step_type") == "tool" and su.get("state") == "ACTIVE":
            name = su.get("tool_name") or "araç"
            par = (su.get("tool_info") or {}).get("parameters") or {}
            if "CommandLine" in par:
                txt = f"⚙ komut: {short(par['CommandLine'], 130)}"
            elif "Path" in par or "AbsolutePath" in par:
                verb = {"read_file": "okudu", "write_file": "yazdı", "view_file": "okudu"}.get(name, name)
                txt = f"📄 {verb}: {rel(par.get('Path') or par.get('AbsolutePath'))}"
            elif name.startswith("browser"):
                txt = f"🌐 tarayıcı · {name.replace('browser_', '')}: {short(json.dumps(par, ensure_ascii=False), 100)}"
            else:
                txt = f"🛠 {name}: {short(json.dumps(par, ensure_ascii=False), 110)}"
            out.append((t, "gemini", txt, json.dumps(par, ensure_ascii=False, indent=1)))
        return out


# ----------------------------------------------------------------------------- pencere

class App:
    def __init__(self, prefill: str = "", out_path: Path | None = None,
                 force_form: bool = False, smoke_mode: bool = False):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.out_path = out_path
        self.smoke_mode = smoke_mode
        self.result: dict | None = None
        self.models = load_models()
        self.images: list[Path] = []
        self.thumbs: list = []
        self.proc: subprocess.Popen | None = None
        self.feed: Feed | None = None
        self.last_status = None
        self._prev_state_name: str | None = None
        self.full_texts: dict[str, str] = {}
        self.all_events: list[tuple] = []
        self.tl_filter = "all"
        self._placeholder_on = False
        self._mon_started = 0.0
        self._adv_open = False

        self.root = root = tk.Tk()
        dpi = system_dpi()
        try:
            root.tk.call("tk", "scaling", max(dpi / 72.0, 1.33))
        except Exception:
            pass
        root.title(f"ylmzsrht · AI Bridge — {ROOT.name}")
        root.configure(bg=BG)
        root.minsize(840, 620)
        self._style()

        self.vars = {k: tk.StringVar() for k in (
            "plan_model", "plan_effort", "review_model", "review_effort",
            "gemini_model", "gemini_effort", "runner", "level", "mode",
            "rounds", "profile_label", "msg", "m_status", "m_sub", "m_task",
            "m_msg", "plan_mode", "subtitle", "m_elapsed", "root_badge",
            "adv_summary", "budget_usd",
        )}
        self.vars["root_badge"].set(f" 📂 {ROOT.name} ▾ ")
        if FALLBACK_NOTICE:
            self.vars["msg"].set(FALLBACK_NOTICE)

        self.remember = tk.BooleanVar(value=True)
        self.ask_user = tk.BooleanVar(value=False)
        self.auto_approve = tk.BooleanVar(value=False)
        self.sound_on = tk.BooleanVar(value=True)
        self.m_ask = tk.BooleanVar(value=False)
        self.active_profile = "dengeli"
        self.active_planner = "claude"
        self.active_executor = "gemini"
        self._last_claude_plan_model = "opus"
        self._last_claude_plan_effort = "medium"
        self._last_gemini_plan_fam = ""
        self._last_gemini_plan_effort = "high"
        self._last_gemini_model = ""
        self._last_free_effort = "high"
        self._last_claude_exec_model = "sonnet"
        self._last_claude_exec_effort = "medium"

        # Kaydırılabilir form kapsayıcısı
        self.form_host = ttk.Frame(root)
        self.form_canvas = tk.Canvas(self.form_host, bg=BG, highlightthickness=0, bd=0)
        self.form_sb = ttk.Scrollbar(self.form_host, orient="vertical", command=self.form_canvas.yview)
        self.form = ttk.Frame(self.form_canvas, padding=(22, 16, 22, 18))
        self._form_win = self.form_canvas.create_window((0, 0), window=self.form, anchor="nw")
        self.form_canvas.configure(yscrollcommand=self.form_sb.set)
        self.form_canvas.pack(side="left", fill="both", expand=True)
        self.form.bind("<Configure>", self._sync_scroll)
        self.form_canvas.bind("<Configure>", self._sync_canvas_width)
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        self.mon = ttk.Frame(root, padding=(22, 16, 22, 18))
        self._build_form(prefill)
        self._build_monitor()
        self._load_defaults()
        self._update_adv_summary()

        root.bind("<Control-Return>", lambda e: self.start() if self.form_host.winfo_ismapped() else None)
        root.bind("<Escape>", lambda e: self.cancel())
        root.protocol("WM_DELETE_WINDOW", self.cancel)

        st = load_json(F_STATE)
        if not out_path and not force_form and st and st.get("status") not in ("IDLE", "APPROVED", None):
            self.show_monitor()
        else:
            self.show_form()
        self._present()

    # ------------------------------------------------------------------ kaydırma yardımcıları
    def _sync_scroll(self, _e=None):
        self.form_canvas.configure(scrollregion=self.form_canvas.bbox("all"))
        req_h = self.form.winfo_reqheight()
        vis_h = self.form_canvas.winfo_height()
        if req_h > vis_h + 4 and vis_h > 50:
            if not self.form_sb.winfo_ismapped():
                self.form_sb.pack(side="right", fill="y")
        else:
            if self.form_sb.winfo_ismapped():
                self.form_sb.pack_forget()
            self.form_canvas.yview_moveto(0)

    def _sync_canvas_width(self, e):
        self.form_canvas.itemconfigure(self._form_win, width=e.width)
        self._sync_scroll()

    def _on_mousewheel(self, e):
        if not self.form_host.winfo_ismapped():
            return
        w = e.widget
        if str(w).endswith("text") or isinstance(w, self.tk.Text):
            return
        if self.form.winfo_reqheight() > self.form_canvas.winfo_height() + 4:
            self.form_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units")

    # ------------------------------------------------------------------ stil
    def _style(self):
        root, ttk = self.root, self.ttk
        for k, v in (
            ("*TCombobox*Listbox.background", INPUT),
            ("*TCombobox*Listbox.foreground", FG),
            ("*TCombobox*Listbox.selectBackground", ACCENT),
            ("*TCombobox*Listbox.selectForeground", "#ffffff"),
            ("*TCombobox*Listbox.font", FONT),
        ):
            root.option_add(k, v)
        s = ttk.Style(root)
        s.theme_use("clam")
        s.configure(".", background=BG, foreground=FG, font=FONT, bordercolor=BORDER, focuscolor=ACCENT)
        s.configure("TFrame", background=BG)
        s.configure("Card.TFrame", background=CARD)
        s.configure("CardAlt.TFrame", background=CARD_ALT)
        s.configure("TLabel", background=BG, foreground=FG)
        s.configure("Card.TLabel", background=CARD, foreground=FG)
        s.configure("Muted.TLabel", background=BG, foreground=MUTED, font=FONT_S)
        s.configure("CardMuted.TLabel", background=CARD, foreground=MUTED, font=FONT_S)
        s.configure("CardTitle.TLabel", background=CARD, foreground="#ffffff", font=FONT_H)
        s.configure("Title.TLabel", background=BG, foreground="#ffffff", font=FONT_T)
        s.configure("Err.TLabel", background=CARD, foreground=ERR, font=FONT_SB)
        s.configure("Status.TLabel", background=BG, foreground=MUTED, font=FONT_S)
        s.configure("Chip.TFrame", background=INPUT)
        s.configure("Chip.TLabel", background=INPUT, foreground=FG, font=FONT_S)
        s.configure("ChipX.TLabel", background=INPUT, foreground=ERR, font=FONT_B)

        s.configure("TCombobox", fieldbackground=INPUT, background=INPUT, foreground=FG, arrowcolor=MUTED,
                    bordercolor=BORDER, lightcolor=INPUT, darkcolor=INPUT, padding=(10, 6))
        s.map("TCombobox",
              fieldbackground=[("disabled", CARD_ALT), ("readonly", INPUT)],
              foreground=[("disabled", SUBTLE)],
              arrowcolor=[("disabled", BORDER), ("active", FG)],
              selectbackground=[("readonly", INPUT)],
              selectforeground=[("readonly", FG)],
              bordercolor=[("focus", ACCENT), ("active", "#475569")])

        s.configure("TSpinbox", fieldbackground=INPUT, background=INPUT, foreground=FG, arrowcolor=MUTED,
                    bordercolor=BORDER, lightcolor=INPUT, darkcolor=INPUT, padding=(10, 6))
        s.map("TSpinbox", background=[("active", INPUT_HI)], fieldbackground=[("readonly", INPUT)],
              foreground=[("readonly", FG)])

        s.configure("TButton", background=INPUT, foreground=FG, bordercolor=BORDER, padding=(14, 7),
                    lightcolor=INPUT, darkcolor=INPUT)
        s.map("TButton", background=[("active", INPUT_HI), ("disabled", CARD_ALT)],
              foreground=[("disabled", SUBTLE)])

        s.configure("Ghost.TButton", background=CARD, foreground=MUTED, bordercolor=BORDER, padding=(11, 5),
                    lightcolor=CARD, darkcolor=CARD, font=FONT_S)
        s.map("Ghost.TButton", background=[("active", INPUT)], foreground=[("active", FG)])

        s.configure("Folder.TButton", background=CARD, foreground=FG, bordercolor=BORDER, padding=(11, 5),
                    lightcolor=CARD, darkcolor=CARD, font=FONT_S)
        s.map("Folder.TButton", background=[("active", INPUT)], foreground=[("active", "#ffffff")])

        s.configure("Adv.TButton", background=CARD_ALT, foreground=MUTED, bordercolor=BORDER, padding=(14, 8),
                    lightcolor=CARD_ALT, darkcolor=CARD_ALT, font=FONT_S, anchor="w")
        s.map("Adv.TButton", background=[("active", CARD)], foreground=[("active", FG)])

        s.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", lightcolor=ACCENT, darkcolor=ACCENT,
                    bordercolor=ACCENT, font=FONT_H, padding=(20, 9))
        s.map("Accent.TButton", background=[("active", ACCENT_HI), ("disabled", CARD_ALT)])

        s.configure("Success.TButton", background=OK_BTN, foreground="#ffffff", lightcolor=OK_BTN, darkcolor=OK_BTN,
                    bordercolor=OK_BTN, font=FONT_B, padding=(16, 8))
        s.map("Success.TButton", background=[("active", OK_BTN_HI), ("disabled", CARD_ALT)])

        s.configure("Danger.TButton", background=DANGER_BTN, foreground="#ffffff", lightcolor=DANGER_BTN,
                    darkcolor=DANGER_BTN, bordercolor=DANGER_BTN, font=FONT_B, padding=(14, 8))
        s.map("Danger.TButton", background=[("active", DANGER_BTN_HI), ("disabled", CARD_ALT)])

        s.configure("Profile.TButton", background=INPUT, foreground=FG, bordercolor=BORDER, padding=(14, 6),
                    lightcolor=INPUT, darkcolor=INPUT, font=FONT_S)
        s.map("Profile.TButton", background=[("active", INPUT_HI)])
        s.configure("ProfileOn.TButton", background=ACCENT, foreground="#ffffff", lightcolor=ACCENT,
                    darkcolor=ACCENT, bordercolor=ACCENT, padding=(14, 6), font=FONT_SB)
        s.map("ProfileOn.TButton", background=[("active", ACCENT_HI)])

        s.configure("ClaudePreset.TButton", background="#2d2217", foreground=C_CLAUDE, bordercolor="#6b451c",
                    padding=(14, 6), lightcolor="#2d2217", darkcolor="#2d2217", font=FONT_SB)
        s.map("ClaudePreset.TButton", background=[("active", "#3e2e1d")])
        s.configure("ClaudePresetOn.TButton", background=CLAUDE_BTN, foreground="#ffffff", lightcolor=CLAUDE_BTN,
                    darkcolor=CLAUDE_BTN, bordercolor=CLAUDE_BTN, padding=(14, 6), font=FONT_SB)
        s.map("ClaudePresetOn.TButton", background=[("active", CLAUDE_BTN_HI)])

        s.configure("Exec.TButton", background=INPUT, foreground=MUTED, bordercolor=BORDER, padding=(12, 4),
                    lightcolor=INPUT, darkcolor=INPUT, font=FONT_S)
        s.map("Exec.TButton", background=[("active", INPUT_HI)], foreground=[("active", FG)])
        s.configure("ExecGeminiOn.TButton", background=ACCENT, foreground="#ffffff", lightcolor=ACCENT,
                    darkcolor=ACCENT, bordercolor=ACCENT, padding=(12, 4), font=FONT_SB)
        s.map("ExecGeminiOn.TButton", background=[("active", ACCENT_HI)])
        s.configure("ExecClaudeOn.TButton", background=CLAUDE_BTN, foreground="#ffffff", lightcolor=CLAUDE_BTN,
                    darkcolor=CLAUDE_BTN, bordercolor=CLAUDE_BTN, padding=(12, 4), font=FONT_SB)
        s.map("ExecClaudeOn.TButton", background=[("active", CLAUDE_BTN_HI)])

        s.configure("Filter.TButton", background=CARD_ALT, foreground=MUTED, bordercolor=BORDER, padding=(10, 3),
                    lightcolor=CARD_ALT, darkcolor=CARD_ALT, font=FONT_S)
        s.map("Filter.TButton", background=[("active", INPUT)], foreground=[("active", FG)])
        s.configure("FilterOn.TButton", background=ACCENT, foreground="#ffffff", lightcolor=ACCENT,
                    darkcolor=ACCENT, bordercolor=ACCENT, padding=(10, 3), font=FONT_SB)

        s.configure("TCheckbutton", background=BG, foreground=FG, indicatorbackground=INPUT,
                    indicatorforeground="#ffffff")
        s.map("TCheckbutton", background=[("active", BG)], indicatorbackground=[("selected", ACCENT)])
        s.configure("Card.TCheckbutton", background=CARD, foreground=FG, indicatorbackground=INPUT,
                    indicatorforeground="#ffffff")
        s.map("Card.TCheckbutton", background=[("active", CARD)], indicatorbackground=[("selected", ACCENT)])
        s.configure("Vertical.TScrollbar", background=INPUT, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED,
                    lightcolor=INPUT, darkcolor=INPUT, gripcount=0)
        s.map("Vertical.TScrollbar", background=[("active", INPUT_HI)])

    def _card(self, parent, title: str, subtitle: str | None = None, accent: str | None = None):
        tk, ttk = self.tk, self.ttk
        shell = tk.Frame(parent, bg=BORDER, bd=0, highlightthickness=0)
        if accent:
            stripe = tk.Frame(shell, bg=accent, height=3)
            stripe.pack(fill="x", side="top")
            shell.accent_bar = stripe
        else:
            shell.accent_bar = None
        inner = ttk.Frame(shell, style="Card.TFrame", padding=(16, 12, 16, 14))
        inner.pack(fill="both", expand=True, padx=1, pady=(0 if accent else 1, 1))
        head = ttk.Frame(inner, style="Card.TFrame")
        head.pack(fill="x", pady=(0, 10))
        title_lbl = ttk.Label(head, text=title, style="CardTitle.TLabel")
        title_lbl.pack(side="left")
        sub_lbl = None
        if subtitle:
            sub_lbl = ttk.Label(head, text=subtitle, style="CardMuted.TLabel")
            sub_lbl.pack(side="left", padx=(8, 0))
        shell.body = inner
        shell.head = head
        shell.title_lbl = title_lbl
        shell.sub_lbl = sub_lbl
        return shell

    def _combo(self, parent, row, label, var, values, width=22, on_change=None, col=0):
        ttk = self.ttk
        padx_l = (20, 12) if col > 0 else (0, 12)
        ttk.Label(parent, text=label, style="Card.TLabel").grid(row=row, column=col, sticky="w", pady=5, padx=padx_l)
        cb = ttk.Combobox(parent, textvariable=var, values=list(values), state="readonly", width=width)
        cb.grid(row=row, column=col + 1, sticky="ew", pady=5)
        if on_change:
            cb.bind("<<ComboboxSelected>>", on_change)
        return cb

    # ------------------------------------------------------------------ placeholder yardımcıları
    def _set_placeholder(self):
        if self.text.get("1.0", "end-1c") == "":
            self._placeholder_on = True
            self.text.insert("1.0", PLACEHOLDER)
            self.text.configure(fg=SUBTLE)

    def _clear_placeholder(self, _e=None):
        if self._placeholder_on:
            self._placeholder_on = False
            self.text.delete("1.0", "end")
            self.text.configure(fg=FG)

    def _on_text_focus_out(self, _e=None):
        if not self.text.get("1.0", "end-1c").strip():
            self.text.delete("1.0", "end")
            self._set_placeholder()

    def _get_task_text(self) -> str:
        if self._placeholder_on:
            return ""
        return self.text.get("1.0", "end-1c").strip()

    # ------------------------------------------------------------------ gelişmiş ayarlar özeti & çekmece
    def _update_adv_summary(self, _e=None):
        rm = self.vars["review_model"].get() or "-"
        re_ = self.vars["review_effort"].get() or "-"
        lvl = dict(LEVELS).get(self.vars["level"].get(), 2)
        pm = "Kısa plan" if dict(PLAN_MODES).get(self.vars["plan_mode"].get()) == "kisa" else "Detaylı plan"
        rds = self.vars["rounds"].get() or "3"
        bgt = self.vars["budget_usd"].get() or "Limitsiz"
        bgt_txt = "" if bgt == "Limitsiz" else f" · Bütçe ${bgt}"
        arrow = "▾" if self._adv_open else "▸"
        self.vars["adv_summary"].set(
            f"{arrow} Gelişmiş Ayarlar   (Kontrol: {rm}/{re_} · Kademe {lvl} · {pm} · {rds} tur{bgt_txt})"
        )

    def toggle_advanced(self):
        self._adv_open = not self._adv_open
        if self._adv_open:
            self.adv_card.pack(fill="x", pady=(6, 0), before=self.bottom_bar)
        else:
            self.adv_card.pack_forget()
        self._update_adv_summary()
        self.root.after(20, self._sync_scroll)

    # ------------------------------------------------------------------ form ekranı
    def _build_form(self, prefill):
        tk, ttk = self.tk, self.ttk
        outer = self.form

        # 1. Yalın başlık
        head = ttk.Frame(outer)
        head.pack(fill="x", pady=(0, 12))
        ttk.Label(head, text="AI Bridge", style="Title.TLabel").pack(side="left")
        ttk.Button(head, textvariable=self.vars["root_badge"], style="Folder.TButton",
                   command=self.pick_folder).pack(side="left", padx=(14, 0))
        self.watch_btn = ttk.Button(head, text="Son Görevi İzle →", style="Ghost.TButton", command=self.show_monitor)
        self._sync_watch_btn()

        # 2. Geniş ve okunaklı Görev kartı
        c = self._card(outer, "Görev")
        c.pack(fill="x")
        ttk.Button(c.head, text="Temizle", style="Ghost.TButton", command=self.clear_task).pack(side="right", padx=(6, 0))
        self.recent_btn = ttk.Button(c.head, text="↺ Geçmiş", style="Ghost.TButton", command=self.show_recent_tasks)
        self.recent_btn.pack(side="right")

        box = ttk.Frame(c.body, style="Card.TFrame")
        box.pack(fill="x")
        self.text = tk.Text(box, height=5, wrap="word", bg=INPUT, fg=FG, insertbackground="#ffffff",
                            relief="flat", font=FONT, padx=12, pady=10, highlightthickness=1,
                            highlightbackground=BORDER, highlightcolor=ACCENT, selectbackground=ACCENT,
                            selectforeground="#ffffff", undo=True, spacing1=4, spacing2=2, spacing3=4)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=sb.set)
        self.text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        if prefill:
            self.text.insert("1.0", prefill)
        else:
            self._set_placeholder()
        self.text.bind("<FocusIn>", self._clear_placeholder)
        self.text.bind("<FocusOut>", self._on_text_focus_out)
        self.text.bind("<Control-Return>", lambda e: (self.start(), "break")[1])
        self.text.bind("<Control-v>", self._on_paste)
        self.text.bind("<Control-V>", self._on_paste)
        self.text.bind("<Key>", lambda e: (self._clear_placeholder() if e.char and e.char.isprintable() else None,
                                           self.err.configure(text="") if self.err.cget("text") else None)[1])

        imgrow = ttk.Frame(c.body, style="Card.TFrame")
        imgrow.pack(fill="x", pady=(10, 0))
        ttk.Button(imgrow, text="📎 Görsel Ekle", style="Ghost.TButton", command=self.pick_images).pack(side="left")
        self.chips = ttk.Frame(imgrow, style="Card.TFrame")
        self.chips.pack(side="left", fill="x", expand=True, padx=(10, 0))
        ttk.Label(self.chips, text="Ctrl+V ile ekran görüntüsü eklenebilir", style="CardMuted.TLabel").pack(side="left")
        self.err = ttk.Label(c.body, text="", style="Err.TLabel")
        self.err.pack(anchor="w", pady=(6, 0))

        # 3. Kompakt tek satır Hızlı Profil çubuğu
        prow = ttk.Frame(outer)
        prow.pack(fill="x", pady=(14, 0))
        ttk.Label(prow, text="Hızlı seçim:", style="Muted.TLabel").pack(side="left", padx=(0, 10))
        self.profile_btns = {}
        for key, label in PROFILES:
            b = ttk.Button(prow, text=label, style="Profile.TButton", command=lambda k=key: self.apply_profile(k))
            b.pack(side="left", padx=(0, 8))
            self.profile_btns[key] = b
        self.claude_preset_btn = ttk.Button(prow, text="★ Opus Max → Sonnet", style="ClaudePreset.TButton",
                                            command=self.apply_opus_sonnet_preset)
        self.claude_preset_btn.pack(side="left", padx=(4, 8))
        ttk.Label(prow, textvariable=self.vars["profile_label"], style="Muted.TLabel").pack(side="right")

        # 4. Yan yana iki sade AI kartı (yalnızca Model + Efor)
        mid = ttk.Frame(outer)
        mid.pack(fill="x", pady=(12, 0))
        mid.columnconfigure(0, weight=1, uniform="m")
        mid.columnconfigure(1, weight=1, uniform="m")

        self.plan_card_ui = cc = self._card(mid, "Planlayıcı", accent=C_CLAUDE)
        cc.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.plan_btns = {}
        plan_bar = ttk.Frame(cc.head, style="Card.TFrame")
        plan_bar.pack(side="right")
        for key, label in PLANNERS:
            b = ttk.Button(plan_bar, text=label, style="Exec.TButton",
                           command=lambda k=key: self.set_planner(k))
            b.pack(side="left", padx=(6, 0))
            self.plan_btns[key] = b
        g = ttk.Frame(cc.body, style="Card.TFrame")
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        mark = self._on_manual_change
        self.plan_cb = self._combo(g, 0, "Model", self.vars["plan_model"], PLAN_MODELS,
                                   on_change=lambda e: (self._on_plan_model_change(), mark()))
        self.plan_eff_cb = self._combo(g, 1, "Efor", self.vars["plan_effort"], EFFORTS,
                                       on_change=lambda e: (self._on_plan_effort_change(), mark()))

        self.exec_card = gc = self._card(mid, "Uygulayıcı", accent=C_GEMINI)
        gc.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        self.exec_btns = {}
        exec_bar = ttk.Frame(gc.head, style="Card.TFrame")
        exec_bar.pack(side="right")
        for key, label in EXECUTORS:
            b = ttk.Button(exec_bar, text=label, style="Exec.TButton",
                           command=lambda k=key: self.set_executor(k))
            b.pack(side="left", padx=(6, 0))
            self.exec_btns[key] = b
        g = ttk.Frame(gc.body, style="Card.TFrame")
        g.pack(fill="x")
        g.columnconfigure(1, weight=1)
        fams = gemini_families(self.models)
        self.gemini_cb = self._combo(g, 0, "Model", self.vars["gemini_model"], list(fams.keys()),
                                     on_change=lambda e: (self._on_exec_model_change(), mark()))
        self.gemini_eff_cb = self._combo(g, 1, "Efor", self.vars["gemini_effort"], EFFORTS,
                                         on_change=lambda e: (self._on_exec_effort_change(), mark()))
        self.gemini_note = ttk.Label(g, text="", style="CardMuted.TLabel", wraplength=340, justify="left")
        self.gemini_note.grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # 5. Açılır-kapanır Gelişmiş Ayarlar çekmecesi (varsayılan kapalı)
        self.adv_btn = ttk.Button(outer, textvariable=self.vars["adv_summary"], style="Adv.TButton",
                                  command=self.toggle_advanced)
        self.adv_btn.pack(fill="x", pady=(12, 0))

        self.adv_card = self._card(outer, "Gelişmiş Ayarlar", "kontrol, oturum ve bütçe seçenekleri")
        ag = ttk.Frame(self.adv_card.body, style="Card.TFrame")
        ag.pack(fill="x")
        ag.columnconfigure(1, weight=1)
        ag.columnconfigure(3, weight=1)
        self.review_cb = self._combo(ag, 0, "Kontrol modeli", self.vars["review_model"],
                                     list(REVIEW_MODELS) + list(fams.keys()), width=20,
                                     on_change=lambda e: (self._sync_review_effort(), mark(), self._update_adv_summary()))
        self.review_eff_cb = self._combo(ag, 0, "Kontrol eforu", self.vars["review_effort"], EFFORTS, width=20, col=2,
                                         on_change=lambda e: (mark(), self._update_adv_summary()))
        self._combo(ag, 1, "Kontrol yoğunluğu", self.vars["level"], [d for d, _ in LEVELS], width=24,
                    on_change=self._update_adv_summary)
        self._combo(ag, 1, "Plan detayı", self.vars["plan_mode"], [d for d, _ in PLAN_MODES], width=24, col=2,
                    on_change=self._update_adv_summary)
        self._combo(ag, 2, "Sohbet modu", self.vars["mode"], [d for d, _ in MODES], width=24)
        self.runner_cb = self._combo(ag, 2, "Çalıştırıcı", self.vars["runner"], [d for d, _ in RUNNERS], width=20, col=2)

        ttk.Label(ag, text="Maksimum tur", style="Card.TLabel").grid(row=3, column=0, sticky="w", pady=5, padx=(0, 12))
        spn = ttk.Spinbox(ag, from_=1, to=5, textvariable=self.vars["rounds"], width=6, state="readonly",
                          wrap=False, command=self._update_adv_summary)
        spn.grid(row=3, column=1, sticky="w", pady=5)
        self._combo(ag, 3, "Bütçe sınırı ($)", self.vars["budget_usd"], BUDGET_OPTIONS, width=16, col=2,
                    on_change=self._update_adv_summary)

        arow = ttk.Frame(self.adv_card.body, style="Card.TFrame")
        arow.pack(fill="x", pady=(10, 0))
        ttk.Checkbutton(arow, text="Ayarları hatırla", variable=self.remember, style="Card.TCheckbutton").pack(side="left")
        self.refresh_btn = ttk.Button(arow, text="↻ Gemini Modellerini Yenile", style="Ghost.TButton",
                                      command=self.refresh_models)
        self.refresh_btn.pack(side="right")

        # 6. Sade alt eylem çubuğu
        self.bottom_bar = bar = ttk.Frame(outer)
        bar.pack(fill="x", pady=(16, 0))
        ttk.Checkbutton(bar, text="Planı otomatik onayla", variable=self.auto_approve).pack(side="left", padx=(0, 16))
        ttk.Checkbutton(bar, text="Gerekirse bana danış", variable=self.ask_user).pack(side="left")
        ttk.Button(bar, text="▶ Başlat (Ctrl+Enter)", style="Accent.TButton", command=self.start).pack(side="right")
        ttk.Button(bar, text="Kapat (Esc)" if not self.out_path else "İptal (Esc)",
                   command=self.cancel).pack(side="right", padx=(0, 10))
        ttk.Label(outer, textvariable=self.vars["msg"], style="Status.TLabel").pack(anchor="w", pady=(8, 0))

    # ------------------------------------------------------------------ izleme ekranı
    def _build_monitor(self):
        tk, ttk = self.tk, self.ttk
        outer = self.mon

        head = ttk.Frame(outer)
        head.pack(fill="x", pady=(0, 12))
        ttk.Label(head, text="AI Bridge · İzleme", style="Title.TLabel").pack(side="left")
        tk.Label(head, textvariable=self.vars["root_badge"], bg=CARD, fg=MUTED, font=FONT_S,
                 padx=9, pady=4, highlightthickness=1, highlightbackground=BORDER).pack(side="left", padx=(12, 0))
        ttk.Label(head, textvariable=self.vars["m_elapsed"], style="Muted.TLabel").pack(side="right", pady=(4, 0))

        # Durum özet kartı
        st_shell = tk.Frame(outer, bg=BORDER)
        st_shell.pack(fill="x")
        self.m_stripe = tk.Frame(st_shell, bg=ACCENT, width=5)
        self.m_stripe.pack(side="left", fill="y", pady=1, padx=(1, 0))
        c = ttk.Frame(st_shell, style="Card.TFrame", padding=(16, 12, 16, 12))
        c.pack(side="left", fill="both", expand=True, padx=(0, 1), pady=1)

        top_st = ttk.Frame(c, style="Card.TFrame")
        top_st.pack(fill="x")
        self.m_status = tk.Label(top_st, textvariable=self.vars["m_status"], bg=CARD, fg="#ffffff",
                                 font=("Segoe UI Semibold", 14), anchor="w")
        self.m_status.pack(side="left")
        ttk.Checkbutton(top_st, text="Bana danış", variable=self.m_ask,
                        style="Card.TCheckbutton", command=self.toggle_ask).pack(side="right")
        ttk.Checkbutton(top_st, text="🔔 Ses", variable=self.sound_on,
                        style="Card.TCheckbutton").pack(side="right", padx=(0, 14))
        ttk.Label(c, textvariable=self.vars["m_sub"], style="CardMuted.TLabel").pack(anchor="w", pady=(4, 0))
        ttk.Label(c, textvariable=self.vars["m_task"], style="Card.TLabel", wraplength=780,
                  justify="left").pack(anchor="w", pady=(8, 0))

        self.plan_card = self._card(outer, "Plan Özeti", "tamamı: PLAN.md", accent=C_CLAUDE)
        self.plan_text = ttk.Label(self.plan_card.body, text="", style="Card.TLabel", wraplength=780, justify="left")
        self.plan_text.pack(anchor="w")

        self.q_card = self._card(outer, "Sana Bir Soru Var", "yanıtın soran tarafa iletilir", accent=C_USER)
        self.q_text = tk.Text(self.q_card.body, height=5, wrap="word", bg=CARD_ALT, fg=FG, relief="flat", font=FONT,
                              padx=12, pady=10, highlightthickness=1, highlightbackground=BORDER,
                              spacing1=4, spacing2=2, spacing3=4)
        self.q_text.pack(fill="x")
        self.a_text = tk.Text(self.q_card.body, height=3, wrap="word", bg=INPUT, fg=FG, insertbackground="#ffffff",
                              relief="flat", font=FONT, padx=12, pady=10, highlightthickness=1,
                              highlightbackground=BORDER, highlightcolor=ACCENT, spacing1=4, spacing2=2, spacing3=4)
        self.a_text.pack(fill="x", pady=(10, 0))
        self.a_text.bind("<Control-Return>", lambda e: (self.send_answer(), "break")[1])
        qb = ttk.Frame(self.q_card.body, style="Card.TFrame")
        qb.pack(fill="x", pady=(10, 0))
        ttk.Button(qb, text="Yanıtla (Ctrl+Enter)", style="Accent.TButton", command=self.send_answer).pack(side="left")

        self.r_card = self._card(outer, "Sonuç Özeti", "merge + push Claude sohbetinde, kullanıcı onayıyla", accent=OK)
        ttk.Button(self.r_card.head, text="Kopyala", style="Ghost.TButton", command=self.copy_raw_summary).pack(side="right")
        self.r_text = tk.Text(self.r_card.body, height=8, wrap="word", bg=CARD_ALT, fg=FG, relief="flat", font=FONT_M,
                              padx=12, pady=10, highlightthickness=1, highlightbackground=BORDER,
                              spacing1=3, spacing2=2, spacing3=3)
        self.r_text.pack(fill="x")

        ttk.Label(outer, textvariable=self.vars["m_msg"], style="Status.TLabel").pack(side="bottom", anchor="w",
                                                                                       pady=(6, 0))
        self.actions = ttk.Frame(outer)
        self.actions.pack(side="bottom", fill="x", pady=(12, 0))

        self.tl_card = self._card(outer, "Canlı Akış", "çift tıkla → ayrıntı")
        self.tl_card.pack(fill="both", expand=True, pady=(12, 0))
        fbar = ttk.Frame(self.tl_card.head, style="Card.TFrame")
        fbar.pack(side="right")
        ttk.Button(fbar, text="MEMORY.md", style="Ghost.TButton",
                   command=lambda: self.show_doc(BRIDGE / "MEMORY.md", "MEMORY.md")).pack(side="right", padx=(6, 0))
        ttk.Button(fbar, text="PLAN.md", style="Ghost.TButton",
                   command=lambda: self.show_doc(BRIDGE / "PLAN.md", "PLAN.md")).pack(side="right", padx=(6, 0))
        ttk.Button(fbar, text="Diff", style="Ghost.TButton", command=self.show_diff).pack(side="right", padx=(12, 0))
        self.filter_btns = {}
        for fkey, flbl in (("all", "Tümü"), ("msg", "Mesajlar"), ("tool", "Araçlar"), ("deny", "Engeller")):
            b = ttk.Button(fbar, text=flbl, style="FilterOn.TButton" if fkey == "all" else "Filter.TButton",
                           command=lambda k=fkey: self.set_tl_filter(k))
            b.pack(side="left", padx=(4, 0))
            self.filter_btns[fkey] = b

        box = ttk.Frame(self.tl_card.body, style="Card.TFrame")
        box.pack(fill="both", expand=True)
        self.tl = tk.Text(box, height=10, wrap="word", bg=CARD_ALT, fg=FG, relief="flat", font=FONT_S, padx=12, pady=10,
                          highlightthickness=1, highlightbackground=BORDER, cursor="arrow",
                          spacing1=4, spacing2=2, spacing3=4)
        sb = ttk.Scrollbar(box, orient="vertical", command=self.tl.yview)
        self.tl.configure(yscrollcommand=sb.set, state="disabled")
        self.tl.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        for tag, col in (("time", SUBTLE), ("claude", C_CLAUDE), ("claude_exec", C_GEMINI), ("gemini", C_GEMINI),
                         ("system", MUTED), ("user", C_USER), ("deny", ERR)):
            self.tl.tag_configure(tag, foreground=col)
        self.tl.tag_configure("who", font=FONT_SB)

    def _event_matches(self, who: str, text: str) -> bool:
        if self.tl_filter == "all":
            return True
        if self.tl_filter == "deny":
            return who == "deny"
        if self.tl_filter == "msg":
            return who == "user" or text.startswith("💬") or "tamamlandı" in text or "oturum açıldı" in text
        if self.tl_filter == "tool":
            return any(text.startswith(ic) for ic in ("🔎", "⚙", "📄", "🌐", "🛠"))
        return True

    def set_tl_filter(self, key: str):
        self.tl_filter = key
        for k, b in self.filter_btns.items():
            b.configure(style="FilterOn.TButton" if k == key else "Filter.TButton")
        self._redraw_timeline()

    def _redraw_timeline(self):
        tl = self.tl
        tl.configure(state="normal")
        tl.delete("1.0", "end")
        self.full_texts.clear()
        for t, who, text, full in self.all_events:
            if self._event_matches(who, text):
                self._insert_event_row(t, who, text, full)
        tl.configure(state="disabled")
        tl.see("end")

    def _insert_event_row(self, t: str, who: str, text: str, full: str = ""):
        tl = self.tl
        tag = f"ev{len(self.full_texts)}"
        self.full_texts[tag] = full or text
        label = {"claude": "Claude", "claude_exec": "Uyg(Cl)", "gemini": "Gemini",
                 "system": "Sistem", "user": "Sen", "deny": "⛔"}[who]
        tl.insert("end", f"{t}  ", ("time", tag))
        tl.insert("end", f"{label:<8}", (who, "who", tag))
        tl.insert("end", f" {text}\n", ((tag, "deny") if who == "deny" else (tag,)))
        tl.tag_bind(tag, "<Double-Button-1>", lambda e, k=tag: self.show_full(k))

    def add_event(self, t: str, who: str, text: str, full: str = ""):
        self.all_events.append((t, who, text, full))
        if not self._event_matches(who, text):
            return
        tl = self.tl
        at_bottom = tl.yview()[1] > 0.98
        tl.configure(state="normal")
        self._insert_event_row(t, who, text, full)
        tl.configure(state="disabled")
        if at_bottom:
            tl.see("end")

    # ------------------------------------------------------------------ modal pencereler
    def _center_modal(self, w, width: int, height: int):
        self.root.update_idletasks()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        x = max(0, rx + (rw - width) // 2)
        y = max(0, ry + (rh - height) // 2)
        w.geometry(f"{width}x{height}+{x}+{y}")

    @staticmethod
    def _insert_inline(t, text: str, base_tags: tuple = ()):
        pos = 0
        pat = re.compile(r"(\[KRİTİK\]|`[^`\n]+`|\*\*[^*\n]+\*\*)")
        for m in pat.finditer(text):
            if m.start() > pos:
                t.insert("end", text[pos:m.start()], base_tags)
            tok = m.group(0)
            if tok == "[KRİTİK]":
                t.insert("end", tok, base_tags + ("crit",))
            elif tok.startswith("`") and tok.endswith("`"):
                t.insert("end", tok[1:-1], base_tags + ("inline_code",))
            elif tok.startswith("**") and tok.endswith("**"):
                t.insert("end", tok[2:-2], base_tags + ("bold",))
            pos = m.end()
        if pos < len(text):
            t.insert("end", text[pos:], base_tags)

    def _render_md_doc(self, t, txt: str, raw: bool = False):
        t.configure(state="normal")
        t.delete("1.0", "end")
        if raw:
            t.configure(font=FONT_M, spacing1=3, spacing2=2, spacing3=3)
            t.insert("1.0", txt)
            t.configure(state="disabled")
            return

        t.configure(font=FONT, spacing1=3, spacing2=3, spacing3=3)
        # Temel stiller
        t.tag_configure("h1", font=("Segoe UI Semibold", 14), foreground="#ffffff", spacing1=8, spacing3=6)
        t.tag_configure("h2", font=FONT_H, foreground="#93c5fd", spacing1=12, spacing3=4)
        t.tag_configure("h3", font=FONT_B, foreground="#fde68a", spacing1=8, spacing3=3)
        t.tag_configure("quote", foreground=MUTED, background="#182030", lmargin1=14, lmargin2=14)
        t.tag_configure("rule", foreground=SUBTLE, spacing1=6, spacing3=6)
        t.tag_configure("bullet_key", font=FONT_B, foreground="#e2e8f0")
        t.tag_configure("code_block", font=FONT_M, background="#182030", foreground="#e2e8f0",
                        lmargin1=16, lmargin2=16)
        t.tag_configure("inline_code", font=FONT_M, background=INPUT, foreground="#93c5fd")
        t.tag_configure("bold", font=FONT_B, foreground="#ffffff")
        t.tag_configure("crit", background="#4c1d1d", foreground="#fca5a5", font=FONT_SB)
        t.tag_configure("sig_line", foreground=SUBTLE, font=FONT_S, spacing1=4, spacing3=10, lmargin1=12)

        # Aktör tur başlıkları + durum renkleri (arka plan şeridiyle uyumlu)
        actor_cfg = {
            "turn_claude": ("#2d2012", "#fbbf24"),
            "turn_claude_exec": ("#122834", "#38bdf8"),
            "turn_gemini": ("#16233b", "#60a5fa"),
            "turn_user": ("#271936", "#c084fc"),
        }
        for tag, (bg_c, fg_c) in actor_cfg.items():
            t.tag_configure(tag, background=bg_c, foreground=fg_c, font=FONT_H,
                            spacing1=14, spacing3=6, lmargin1=10, lmargin2=10)
            t.tag_configure(f"{tag}_ok", background=bg_c, foreground=OK, font=FONT_H,
                            spacing1=14, spacing3=6)
            t.tag_configure(f"{tag}_err", background=bg_c, foreground=ERR, font=FONT_H,
                            spacing1=14, spacing3=6)
            t.tag_configure(f"{tag}_warn", background=bg_c, foreground="#facc15", font=FONT_H,
                            spacing1=14, spacing3=6)

        # BRIDGE_SIGNATURE bloklarını tek satır özete dönüştür
        def _collapse_sig(m):
            fields = {}
            for ln in m.group(1).splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    fields[k.strip().upper()] = v.strip()
            tid = fields.get("TURN_ID", "-")
            st_ = fields.get("STATUS", "-")
            sm = fields.get("SUMMARY", "").replace("|", "/")
            return f"@@SIG@@{tid}|{st_}|{sm}"

        processed = re.sub(r"<!--\s*BRIDGE_SIGNATURE\s*(.*?)-->", _collapse_sig, txt, flags=re.S)
        turn_re = re.compile(r"^##\s+R(\d+)\s*·\s*([A-Z_ÇĞİÖŞÜ]+)\s*·\s*(.+)$")
        bullet_re = re.compile(r"^(\s*[-*•]\s+)([^:\n]{2,35}:)(.*)$")
        in_code = False

        for line in processed.splitlines():
            s = line.strip()
            if s.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                t.insert("end", line + "\n", ("code_block",))
                continue
            if line.startswith("@@SIG@@"):
                parts = line[7:].split("|", 2)
                tid = parts[0] if len(parts) > 0 else "-"
                st_ = parts[1] if len(parts) > 1 else "-"
                sm = parts[2] if len(parts) > 2 else ""
                sig_txt = f"✓ İmza [{tid}] · {st_}" + (f" — {sm}" if sm else "")
                t.insert("end", sig_txt + "\n", ("sig_line",))
                continue

            m_turn = turn_re.match(s)
            if m_turn:
                rnd, actor, status = m_turn.group(1), m_turn.group(2).upper(), m_turn.group(3).strip()
                if actor == "CLAUDE":
                    tag, label = "turn_claude", f"🟠  Tur {rnd} · Claude (Plan / Kontrol)  —  "
                elif actor == "CLAUDE_EXEC":
                    tag, label = "turn_claude_exec", f"🔵  Tur {rnd} · Claude (Uygulayıcı)  —  "
                elif actor == "GEMINI_PLAN":
                    tag, label = "turn_gemini", f"🔷  Tur {rnd} · Gemini (Plan)  —  "
                elif actor == "GEMINI_REVIEW":
                    tag, label = "turn_gemini", f"🔷  Tur {rnd} · Gemini (Kontrol)  —  "
                elif actor == "GEMINI":
                    tag, label = "turn_gemini", f"🔷  Tur {rnd} · Gemini (Uygulayıcı)  —  "
                else:
                    tag, label = "turn_user", f"🟣  Tur {rnd} · {actor}  —  "
                st_up = status.upper()
                if any(x in st_up for x in ("APPROVED", "WORK_DONE", "PLAN_READY")):
                    st_tag = f"{tag}_ok"
                elif any(x in st_up for x in ("FIX_REQUIRED", "ERROR")):
                    st_tag = f"{tag}_err"
                else:
                    st_tag = f"{tag}_warn"
                t.insert("end", label, (tag,))
                t.insert("end", status + "\n", (st_tag,))
                continue

            if s == "---":
                t.insert("end", "─" * 64 + "\n", ("rule",))
            elif line.startswith("# "):
                t.insert("end", line[2:].strip() + "\n", ("h1",))
            elif line.startswith("## "):
                t.insert("end", line[3:].strip() + "\n", ("h2",))
            elif line.startswith("### "):
                t.insert("end", line[4:].strip() + "\n", ("h3",))
            elif line.startswith("> "):
                self._insert_inline(t, line[2:] + "\n", ("quote",))
            else:
                mb = bullet_re.match(line)
                if mb:
                    t.insert("end", mb.group(1))
                    t.insert("end", mb.group(2), ("bullet_key",))
                    self._insert_inline(t, mb.group(3) + "\n")
                else:
                    self._insert_inline(t, line + "\n")

        t.configure(state="disabled")

    def show_doc(self, path: Path, title: str):
        tk, ttk = self.tk, self.ttk
        state = {"txt": path.read_text(encoding="utf-8", errors="replace") if path.is_file() else "(dosya henüz oluşturulmadı)"}
        w = tk.Toplevel(self.root, bg=BG)
        w.title(f"{title} — {ROOT.name}")
        w.transient(self.root)
        box = ttk.Frame(w, padding=(14, 14, 14, 8))
        box.pack(fill="both", expand=True)
        t = tk.Text(box, wrap="word", bg=CARD_ALT, fg=FG, font=FONT, relief="flat", padx=16, pady=14,
                    highlightthickness=1, highlightbackground=BORDER, spacing1=3, spacing2=3, spacing3=3)
        sb = ttk.Scrollbar(box, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        raw_var = tk.BooleanVar(value=False)

        def render(scroll_end: bool = False):
            self._render_md_doc(t, state["txt"], raw=raw_var.get())
            if scroll_end:
                t.see("end")

        def refresh_doc():
            state["txt"] = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else "(dosya henüz oluşturulmadı)"
            render(scroll_end=("MEMORY" in title.upper()))

        render(scroll_end=("MEMORY" in title.upper()))

        bar = ttk.Frame(w, padding=(14, 0, 14, 14))
        bar.pack(fill="x")

        def cp():
            self.root.clipboard_clear()
            self.root.clipboard_append(state["txt"])
        ttk.Button(bar, text="Kopyala", command=cp).pack(side="left")
        ttk.Button(bar, text="↻ Yenile", command=refresh_doc).pack(side="left", padx=(8, 0))
        if path.is_file():
            ttk.Button(bar, text="Harici Aç", command=lambda: self._open(path)).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(bar, text="Ham metin", variable=raw_var, command=lambda: render(False)).pack(side="left", padx=(14, 0))
        ttk.Button(bar, text="Kapat (Esc)", command=w.destroy).pack(side="right")
        w.bind("<Escape>", lambda e: w.destroy())
        self._center_modal(w, 880, 640)

    def show_diff(self):
        tk, ttk = self.tk, self.ttk
        st = load_json(F_STATE) or {}
        base = st.get("base_commit") or "HEAD"
        try:
            r = subprocess.run(["git", "diff", base], cwd=ROOT, capture_output=True, encoding="utf-8",
                               errors="replace", timeout=20, creationflags=NO_WINDOW)
            diff_txt = r.stdout.strip() if r.returncode == 0 else ""
            if not diff_txt:
                rs = subprocess.run(["git", "status", "--short"], cwd=ROOT, capture_output=True, encoding="utf-8",
                                    errors="replace", timeout=10, creationflags=NO_WINDOW)
                diff_txt = rs.stdout.strip() or "(çalışma ağacında değişiklik yok)"
        except (OSError, subprocess.TimeoutExpired) as e:
            diff_txt = f"(git diff alınamadı: {e})"

        w = tk.Toplevel(self.root, bg=BG)
        w.title(f"Değişiklikler (Diff) — {ROOT.name}")
        w.transient(self.root)
        box = ttk.Frame(w, padding=(14, 14, 14, 8))
        box.pack(fill="both", expand=True)
        t = tk.Text(box, wrap="none", bg=CARD_ALT, fg=FG, font=FONT_M, relief="flat", padx=12, pady=10,
                    highlightthickness=1, highlightbackground=BORDER, spacing1=2, spacing3=2)
        sb = ttk.Scrollbar(box, orient="vertical", command=t.yview)
        t.configure(yscrollcommand=sb.set)
        t.tag_configure("add", foreground=OK)
        t.tag_configure("del", foreground=ERR)
        t.tag_configure("hunk", foreground=C_USER)
        t.tag_configure("hdr", foreground=C_GEMINI)
        for line in diff_txt.splitlines():
            tag = None
            if line.startswith(("diff --git", "--- ", "+++ ", "index ")):
                tag = "hdr"
            elif line.startswith("@@"):
                tag = "hunk"
            elif line.startswith("+"):
                tag = "add"
            elif line.startswith("-"):
                tag = "del"
            t.insert("end", line + "\n", (tag,) if tag else ())
        t.configure(state="disabled")
        t.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        bar = ttk.Frame(w, padding=(14, 0, 14, 14))
        bar.pack(fill="x")

        def cp():
            self.root.clipboard_clear()
            self.root.clipboard_append(diff_txt)
        ttk.Button(bar, text="Kopyala", command=cp).pack(side="left")
        ttk.Button(bar, text="Kapat (Esc)", command=w.destroy).pack(side="right")
        w.bind("<Escape>", lambda e: w.destroy())
        self._center_modal(w, 840, 580)

    def show_full(self, tag):
        tk, ttk = self.tk, self.ttk
        txt = self.full_texts.get(tag, "")
        w = tk.Toplevel(self.root, bg=BG)
        w.title("Olay Ayrıntısı")
        w.transient(self.root)
        t = tk.Text(w, wrap="word", bg=CARD_ALT, fg=FG, font=FONT_M, relief="flat", padx=12, pady=10,
                    highlightthickness=1, highlightbackground=BORDER, spacing1=3, spacing2=2, spacing3=3)
        t.insert("1.0", txt)
        t.configure(state="disabled")
        t.pack(fill="both", expand=True, padx=14, pady=(14, 8))
        bar = ttk.Frame(w, padding=(14, 0, 14, 14))
        bar.pack(fill="x")

        def cp():
            self.root.clipboard_clear()
            self.root.clipboard_append(txt)
        ttk.Button(bar, text="Kopyala", command=cp).pack(side="left")
        ttk.Button(bar, text="Kapat (Esc)", command=w.destroy).pack(side="right")
        w.bind("<Escape>", lambda e: w.destroy())
        self._center_modal(w, 760, 480)

    def open_reconfig(self):
        """Tur ortasında sonraki turun uygulayıcı / model / efor ayarını değiştirir."""
        tk, ttk = self.tk, self.ttk
        st = load_json(F_STATE) or {}
        w = tk.Toplevel(self.root, bg=BG)
        w.title("Sonraki Tur Modelini Değiştir")
        w.transient(self.root)
        w.grab_set()
        frm = ttk.Frame(w, padding=16)
        frm.pack(fill="both", expand=True)
        frm.columnconfigure(1, weight=1)

        ex_var = tk.StringVar(value=st.get("executor") or "gemini")
        md_var = tk.StringVar()
        ef_var = tk.StringVar()

        ttk.Label(frm, text="Uygulayıcı").grid(row=0, column=0, sticky="w", pady=6, padx=(0, 12))
        ex_cb = ttk.Combobox(frm, textvariable=ex_var, values=["gemini", "claude"], state="readonly")
        ex_cb.grid(row=0, column=1, sticky="ew", pady=6)
        ttk.Label(frm, text="Model").grid(row=1, column=0, sticky="w", pady=6, padx=(0, 12))
        md_cb = ttk.Combobox(frm, textvariable=md_var, state="readonly")
        md_cb.grid(row=1, column=1, sticky="ew", pady=6)
        ttk.Label(frm, text="Efor").grid(row=2, column=0, sticky="w", pady=6, padx=(0, 12))
        ef_cb = ttk.Combobox(frm, textvariable=ef_var, values=list(EFFORTS), state="readonly")
        ef_cb.grid(row=2, column=1, sticky="ew", pady=6)

        def sync_fields(_e=None):
            if ex_var.get() == "claude":
                md_cb.configure(values=list(CLAUDE_EXEC_MODELS))
                if md_var.get() not in CLAUDE_EXEC_MODELS:
                    md_var.set(st.get("claude_exec_model") or "sonnet")
                ef_cb.configure(values=list(EFFORTS), state="disabled" if md_var.get() == "haiku" else "readonly")
                if ef_var.get() not in EFFORTS:
                    ef_var.set(st.get("claude_exec_effort") or "medium")
            else:
                fams = gemini_families(self.models)
                fam_names = list(fams.keys())
                md_cb.configure(values=fam_names)
                if md_var.get() not in fam_names:
                    fam, ef = split_gemini_slug(st.get("gemini_model"), fams)
                    md_var.set(fam)
                    if st.get("gemini_effort") in (fams.get(fam) or []):
                        ef = st["gemini_effort"]
                    ef_var.set(ef)
                effs = fams.get(md_var.get(), list(EFFORTS))
                if effs:
                    ef_cb.configure(values=effs, state="readonly")
                    if ef_var.get() not in effs:
                        ef_var.set("high" if "high" in effs else effs[-1])
                else:
                    ef_var.set(NO_EFFORT_LABEL)
                    ef_cb.configure(state="disabled")

        ex_cb.bind("<<ComboboxSelected>>", sync_fields)
        md_cb.bind("<<ComboboxSelected>>", sync_fields)
        sync_fields()

        def apply_cfg():
            ex = ex_var.get()
            md = md_var.get()
            ef = ef_var.get() if ef_var.get() in EFFORTS else "medium"
            cmd = [sys.executable, str(ORCH), "config", "--executor", ex]
            if ex == "claude":
                cmd += ["--claude-exec-model", md]
                if md != "haiku":
                    cmd += ["--claude-exec-effort", ef]
            else:
                g_slug, g_eff = compose_gemini_slug(md, ef, self.models)
                cmd += ["--gemini-model", g_slug]
                if g_eff:
                    cmd += ["--gemini-effort", g_eff]
            env = dict(os.environ, AI_BRIDGE_ROOT=str(ROOT))
            r = subprocess.run(cmd, cwd=ROOT, capture_output=True, encoding="utf-8", errors="replace",
                               env=env, timeout=30, creationflags=NO_WINDOW)
            if r.returncode == 0:
                self.add_event(dt.datetime.now().strftime("%H:%M:%S"), "user",
                               f"sonraki tur modeli: {ex} {md}/{ef}")
                self.vars["m_msg"].set(f"Güncellendi: {ex} {md}/{ef}")
                w.destroy()
            else:
                self.vars["m_msg"].set(f"config hatası: {(r.stderr or r.stdout).strip()[:120]}")

        bar = ttk.Frame(frm)
        bar.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        ttk.Button(bar, text="Uygula", style="Accent.TButton", command=apply_cfg).pack(side="right")
        ttk.Button(bar, text="Vazgeç", command=w.destroy).pack(side="right", padx=(0, 8))
        w.bind("<Escape>", lambda e: w.destroy())
        self._center_modal(w, 420, 220)

    def copy_raw_summary(self):
        txt = self.r_text.get("1.0", "end-1c").strip()
        if not txt:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(txt)
        self.vars["m_msg"].set("Sonuç özeti panoya kopyalandı.")

    def _sync_watch_btn(self):
        if not hasattr(self, "watch_btn"):
            return
        if F_STATE.exists() and not self.out_path:
            if not self.watch_btn.winfo_ismapped():
                self.watch_btn.pack(side="right")
        else:
            if self.watch_btn.winfo_ismapped():
                self.watch_btn.pack_forget()

    def pick_folder(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(parent=self.root, initialdir=str(ROOT), title="Çalışma klasörü seç")
        if not d:
            return
        p = Path(d)
        if not _is_writable_dir(p):
            self.err.configure(text=f"Bu klasöre yazılamıyor: {p}")
            return
        set_root(p)
        self.root.title(f"ylmzsrht · AI Bridge — {ROOT.name}")
        self.vars["root_badge"].set(f" 📂 {ROOT.name} ▾ ")
        self.feed = None
        self._sync_watch_btn()
        self.err.configure(text="")
        self.vars["msg"].set(f"Çalışma klasörü: {ROOT}")

    def clear_task(self):
        self._placeholder_on = False
        self.text.delete("1.0", "end")
        self._set_placeholder()
        self.err.configure(text="")
        self.text.focus_set()

    def show_recent_tasks(self):
        recent = (load_models().get("recent_tasks") or [])[:5]
        if not recent:
            self.vars["msg"].set("Henüz kayıtlı önceki görev yok.")
            return
        m = self.tk.Menu(self.root, tearoff=0, bg=INPUT, fg=FG, activebackground=ACCENT,
                         activeforeground="#ffffff", font=FONT_S, bd=1)
        for task in recent:
            def pick(t=task):
                self._clear_placeholder()
                self.text.delete("1.0", "end")
                self.text.insert("1.0", t)
                self.err.configure(text="")
                self.text.focus_set()
            m.add_command(label=short(task, 70), command=pick)
        x = self.recent_btn.winfo_rootx()
        y = self.recent_btn.winfo_rooty() + self.recent_btn.winfo_height() + 2
        m.tk_popup(x, y)

    # ------------------------------------------------------------------ ekran geçişleri
    def show_form(self):
        self.mon.pack_forget()
        self.form_host.pack(fill="both", expand=True)
        self._sync_watch_btn()
        self.root.after(40, self._sync_scroll)
        self.root.after(60, self._focus_text)

    def show_monitor(self, since: float | None = None):
        self.form_host.pack_forget()
        self.mon.pack(fill="both", expand=True)
        st = load_json(F_STATE) or {}
        if self.feed is None or since is not None:
            self.all_events.clear()
            self.full_texts.clear()
            self.tl.configure(state="normal")
            self.tl.delete("1.0", "end")
            self.tl.configure(state="disabled")
            t0 = since if since is not None else parse_ts(st.get("started_at", "")) or time.time()
            self._mon_started = t0
            self.feed = Feed(t0)
        self.last_status = None
        self._poll_once()

    def _present(self):
        root = self.root
        root.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w = min(max(root.winfo_reqwidth() + 28, 880), sw - 60)
        h = min(max(self.form.winfo_reqheight() + 24, 700), sh - 90)
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 3)
        root.geometry(f"{w}x{h}+{x}+{y}")
        root.attributes("-topmost", True)
        root.deiconify()
        root.lift()
        root.focus_force()
        if os.name == "nt":
            try:
                import ctypes
                ctypes.windll.user32.SetForegroundWindow(int(root.wm_frame(), 16))
            except Exception:
                pass
        root.after(300, lambda: root.attributes("-topmost", False))

    def _focus_text(self):
        self.text.focus_set()
        if not self._placeholder_on:
            self.text.mark_set("insert", "end-1c")

    # ------------------------------------------------------------------ görseller
    def add_image(self, path: Path) -> bool:
        path = Path(path)
        if not path.is_file() or path.suffix.lower() not in IMG_EXT:
            self.err.configure(text=f"Desteklenmeyen dosya: {path.name}")
            return False
        if path in self.images:
            return False
        self.images.append(path)
        self._render_chips()
        return True

    def _render_chips(self):
        tk, ttk = self.tk, self.ttk
        for w in self.chips.winfo_children():
            w.destroy()
        self.thumbs.clear()
        if not self.images:
            ttk.Label(self.chips, text="Ctrl+V ile ekran görüntüsü eklenebilir",
                      style="CardMuted.TLabel").pack(side="left")
            return
        for p in self.images:
            chip = ttk.Frame(self.chips, style="Chip.TFrame", padding=(7, 3))
            chip.pack(side="left", padx=(0, 6))
            if p.suffix.lower() in (".png", ".gif"):
                try:
                    im = tk.PhotoImage(file=str(p))
                    f = max(1, im.width() // 28, im.height() // 20)
                    im = im.subsample(f, f)
                    self.thumbs.append(im)
                    tk.Label(chip, image=im, bg=INPUT).pack(side="left", padx=(0, 5))
                except tk.TclError:
                    pass
            ttk.Label(chip, text=short(p.name, 22), style="Chip.TLabel").pack(side="left")
            x = ttk.Label(chip, text=" ✕", style="ChipX.TLabel", cursor="hand2")
            x.pack(side="left")
            x.bind("<Button-1>", lambda e, q=p: self.remove_image(q))

    def remove_image(self, p: Path):
        self.images = [i for i in self.images if i != p]
        self._render_chips()

    def pick_images(self):
        from tkinter import filedialog
        files = filedialog.askopenfilenames(parent=self.root, title="Görsel seç",
                                            filetypes=[("Görseller", " ".join("*" + e for e in IMG_EXT))])
        for f in files:
            self.add_image(Path(f))

    def _on_paste(self, _e=None):
        self._clear_placeholder()
        try:
            self.root.clipboard_get()
            return None
        except self.tk.TclError:
            pass
        tmp = CODE / "tmp"
        tmp.mkdir(exist_ok=True)
        dest = tmp / f"yapistir_{dt.datetime.now():%Y%m%d_%H%M%S}.png"
        if clipboard_image_to(dest):
            self.add_image(dest)
            self.vars["msg"].set("Panodaki ekran görüntüsü eklendi.")
            return "break"
        return None

    # ------------------------------------------------------------------ profil / uygulayıcı ayarları
    def _set_profile_label(self, key: str | None, custom_label: str | None = None):
        self.active_profile = key or "ozel"
        lbl = custom_label or dict(PROFILES).get(key, "Özel")
        self.vars["profile_label"].set(lbl)
        for k, b in self.profile_btns.items():
            b.configure(style="ProfileOn.TButton" if k == key else "Profile.TButton")
        if hasattr(self, "claude_preset_btn"):
            is_cp = custom_label == "Opus Max → Sonnet"
            self.claude_preset_btn.configure(style="ClaudePresetOn.TButton" if is_cp else "ClaudePreset.TButton")

    def _mark_custom(self, _e=None):
        self._set_profile_label(None)
        self._update_adv_summary()

    def _on_manual_change(self, _e=None):
        self._mark_custom()

    def _on_plan_model_change(self):
        if self.active_planner == "gemini":
            self._last_gemini_plan_fam = self.vars["plan_model"].get()
        else:
            self._last_claude_plan_model = self.vars["plan_model"].get()
        self._sync_plan_effort()
        self._update_adv_summary()

    def _on_plan_effort_change(self):
        eff = self.vars["plan_effort"].get()
        if eff in EFFORTS:
            if self.active_planner == "gemini":
                self._last_gemini_plan_effort = eff
            else:
                self._last_claude_plan_effort = eff
        self._update_adv_summary()

    def _sync_plan_effort(self):
        if self.active_planner == "claude":
            self.plan_eff_cb.configure(values=list(EFFORTS), state="readonly")
            if self.vars["plan_effort"].get() not in EFFORTS:
                self.vars["plan_effort"].set(self._last_claude_plan_effort or "medium")
            return
        fams = gemini_families(self.models)
        fam = self.vars["plan_model"].get()
        effs = fams.get(fam, list(EFFORTS))
        if effs:
            self.plan_eff_cb.configure(values=effs, state="readonly")
            cur = self.vars["plan_effort"].get()
            if cur not in effs:
                pref = self._last_gemini_plan_effort
                self.vars["plan_effort"].set(pref if pref in effs else ("high" if "high" in effs else effs[-1]))
        else:
            self.vars["plan_effort"].set(NO_EFFORT_LABEL)
            self.plan_eff_cb.configure(state="disabled")

    def set_planner(self, key: str, mark_custom: bool = True):
        if key not in ("claude", "gemini"):
            key = "claude"
        cur_m = self.vars["plan_model"].get()
        cur_e = self.vars["plan_effort"].get()
        if self.active_planner == "claude":
            if cur_m in PLAN_MODELS:
                self._last_claude_plan_model = cur_m
            if cur_e in EFFORTS:
                self._last_claude_plan_effort = cur_e
        else:
            if cur_m and cur_m not in PLAN_MODELS:
                self._last_gemini_plan_fam = cur_m
            if cur_e in EFFORTS:
                self._last_gemini_plan_effort = cur_e

        self.active_planner = key
        for k, b in self.plan_btns.items():
            if k == key:
                b.configure(style="ExecClaudeOn.TButton" if k == "claude" else "ExecGeminiOn.TButton")
            else:
                b.configure(style="Exec.TButton")
        if hasattr(self, "plan_card_ui") and self.plan_card_ui.accent_bar:
            self.plan_card_ui.accent_bar.configure(bg=C_CLAUDE if key == "claude" else C_GEMINI)

        if key == "claude":
            self.plan_cb.configure(values=list(PLAN_MODELS))
            mdl = self._last_claude_plan_model if self._last_claude_plan_model in PLAN_MODELS else "opus"
            self.vars["plan_model"].set(mdl)
            self.vars["plan_effort"].set(self._last_claude_plan_effort or "medium")
        else:
            fams = gemini_families(self.models)
            fam_names = list(fams.keys())
            self.plan_cb.configure(values=fam_names)
            fam = self._last_gemini_plan_fam if self._last_gemini_plan_fam in fams else (fam_names[0] if fam_names else "")
            self.vars["plan_model"].set(fam)
            self.vars["plan_effort"].set(self._last_gemini_plan_effort or "high")
        self._sync_plan_effort()
        if mark_custom:
            self._mark_custom()
        else:
            self._update_adv_summary()

    def _sync_review_effort(self):
        rm = self.vars["review_model"].get()
        if rm in REVIEW_MODELS:
            self.review_eff_cb.configure(values=list(EFFORTS), state="readonly")
            if self.vars["review_effort"].get() not in EFFORTS:
                self.vars["review_effort"].set("medium")
            return
        fams = gemini_families(self.models)
        effs = fams.get(rm, list(EFFORTS))
        if effs:
            self.review_eff_cb.configure(values=effs, state="readonly")
            if self.vars["review_effort"].get() not in effs:
                self.vars["review_effort"].set("high" if "high" in effs else effs[-1])
        else:
            self.vars["review_effort"].set(NO_EFFORT_LABEL)
            self.review_eff_cb.configure(state="disabled")

    def _on_exec_model_change(self):
        if self.active_executor == "claude":
            self._last_claude_exec_model = self.vars["gemini_model"].get()
        else:
            self._last_gemini_model = self.vars["gemini_model"].get()
        self._sync_gemini_effort()
        self._update_adv_summary()

    def _on_exec_effort_change(self):
        eff = self.vars["gemini_effort"].get()
        if eff in EFFORTS:
            if self.active_executor == "claude":
                self._last_claude_exec_effort = eff
            else:
                self._last_free_effort = eff
        self._update_adv_summary()

    def set_executor(self, key: str, mark_custom: bool = True):
        if key not in ("gemini", "claude"):
            key = "gemini"
        cur_m = self.vars["gemini_model"].get()
        cur_e = self.vars["gemini_effort"].get()
        if self.active_executor == "claude":
            if cur_m in CLAUDE_EXEC_MODELS:
                self._last_claude_exec_model = cur_m
            if cur_e in EFFORTS:
                self._last_claude_exec_effort = cur_e
        else:
            if cur_m and cur_m not in CLAUDE_EXEC_MODELS:
                self._last_gemini_model = cur_m
            if cur_e in EFFORTS:
                self._last_free_effort = cur_e

        self.active_executor = key
        for k, b in self.exec_btns.items():
            if k == key:
                b.configure(style="ExecClaudeOn.TButton" if k == "claude" else "ExecGeminiOn.TButton")
            else:
                b.configure(style="Exec.TButton")

        if hasattr(self, "exec_card") and self.exec_card.accent_bar:
            self.exec_card.accent_bar.configure(bg=C_CLAUDE if key == "claude" else C_GEMINI)

        if key == "claude":
            self.gemini_cb.configure(values=list(CLAUDE_EXEC_MODELS))
            mdl = self._last_claude_exec_model if self._last_claude_exec_model in CLAUDE_EXEC_MODELS else "sonnet"
            self.vars["gemini_model"].set(mdl)
            self.vars["gemini_effort"].set(self._last_claude_exec_effort or "medium")
            self.vars["runner"].set(RUNNERS[0][0])
            self.runner_cb.configure(state="disabled")
        else:
            fams = gemini_families(self.models)
            fam_names = list(fams.keys())
            self.gemini_cb.configure(values=fam_names)
            mdl = self._last_gemini_model if self._last_gemini_model in fams else (fam_names[0] if fam_names else "")
            self.vars["gemini_model"].set(mdl)
            self.vars["gemini_effort"].set(self._last_free_effort or "high")
            self.runner_cb.configure(state="readonly")
        self._sync_gemini_effort()
        if mark_custom:
            self._mark_custom()
        else:
            self._update_adv_summary()

    def apply_opus_sonnet_preset(self):
        """Tek tıkla: Opus (max) ile plan, Sonnet (medium) ile uygulama ve kontrol."""
        self._last_claude_plan_model = "opus"
        self._last_claude_plan_effort = "max"
        self.set_planner("claude", mark_custom=False)
        self.vars["plan_model"].set("opus")
        self.vars["plan_effort"].set("max")
        self.vars["review_model"].set("sonnet")
        self.vars["review_effort"].set("medium")
        self._sync_review_effort()
        self._last_claude_exec_model = "sonnet"
        self._last_claude_exec_effort = "medium"
        self.set_executor("claude", mark_custom=False)
        self._set_profile_label(None, custom_label="Opus Max → Sonnet")
        self._update_adv_summary()
        self.vars["msg"].set("Opus (max) plan + Sonnet (medium) uygulama seçildi.")

    def apply_profile(self, key: str):
        p = (self.models.get("profiles") or {}).get(key)
        if not p:
            self.vars["msg"].set(f"models.json içinde '{key}' profili yok.")
            return
        fams = gemini_families(self.models)
        gfam, geff = split_gemini_slug(p["gemini"]["model"], fams)
        if p["gemini"].get("effort") in (fams.get(gfam) or []):
            geff = p["gemini"]["effort"]
        self._last_claude_plan_model = p["claude_plan"]["model"]
        self._last_claude_plan_effort = p["claude_plan"].get("effort") or "medium"
        self._last_gemini_plan_fam = gfam
        self._last_gemini_plan_effort = geff
        if self.active_planner == "gemini":
            self.vars["plan_model"].set(gfam)
            self.vars["plan_effort"].set(geff)
        else:
            self.vars["plan_model"].set(self._last_claude_plan_model)
            self.vars["plan_effort"].set(self._last_claude_plan_effort)
        self._sync_plan_effort()

        self.vars["review_model"].set(p["claude_review"]["model"])
        self.vars["review_effort"].set(p["claude_review"].get("effort") or "medium")
        self._sync_review_effort()

        self._last_gemini_model = gfam
        self._last_free_effort = geff
        cm, ce = CLAUDE_EXEC_PROFILE_DEFAULTS.get(key, ("sonnet", "medium"))
        self._last_claude_exec_model, self._last_claude_exec_effort = cm, ce
        if self.active_executor == "claude":
            self.vars["gemini_model"].set(cm)
            self.vars["gemini_effort"].set(ce)
        else:
            self.vars["gemini_model"].set(gfam)
            self.vars["gemini_effort"].set(geff)
        self._sync_gemini_effort()
        self._set_profile_label(key)
        self._update_adv_summary()

    def _sync_gemini_effort(self):
        slug = self.vars["gemini_model"].get()
        if self.active_executor == "claude":
            self.gemini_eff_cb.configure(values=list(EFFORTS))
            if slug == "haiku" or (slug or "").startswith("claude-haiku"):
                cur = self.vars["gemini_effort"].get()
                if cur in EFFORTS:
                    self._last_claude_exec_effort = cur
                self.vars["gemini_effort"].set(NO_EFFORT_LABEL)
                self.gemini_eff_cb.configure(state="disabled")
                self.gemini_note.configure(text="haiku --effort desteklemiyor")
            else:
                self.gemini_eff_cb.configure(state="readonly")
                if self.vars["gemini_effort"].get() not in EFFORTS:
                    self.vars["gemini_effort"].set(self._last_claude_exec_effort or "medium")
                self.gemini_note.configure(text="")
            return
        fams = gemini_families(self.models)
        effs = fams.get(slug, list(EFFORTS))
        if effs:
            self.gemini_eff_cb.configure(values=effs, state="readonly")
            cur = self.vars["gemini_effort"].get()
            if cur not in effs:
                pref = getattr(self, "_last_free_effort", "high")
                self.vars["gemini_effort"].set(pref if pref in effs else ("high" if "high" in effs else effs[-1]))
            self.gemini_note.configure(text="")
        else:
            self.vars["gemini_effort"].set(NO_EFFORT_LABEL)
            self.gemini_eff_cb.configure(state="disabled")
            self.gemini_note.configure(text="Bu model efor seçeneği desteklemiyor.")

    def _load_defaults(self):
        m = self.models
        last = m.get("launcher_last_used") or {}
        fams = gemini_families(m)
        if last.get("claude_exec_model") in CLAUDE_EXEC_MODELS:
            self._last_claude_exec_model = last["claude_exec_model"]
        if last.get("claude_exec_effort") in EFFORTS:
            self._last_claude_exec_effort = last["claude_exec_effort"]
        self.apply_profile(last.get("profile") if last.get("profile") in dict(PROFILES)
                           else m.get("default_profile", "dengeli"))
        planner = last.get("planner") or (
            "gemini" if (last.get("plan_model") or "").startswith("gemini") else "claude")
        if last.get("profile") == "ozel":
            if planner == "gemini":
                pfam, peff = split_gemini_slug(last.get("plan_model"), fams)
                if last.get("plan_effort") in (fams.get(pfam) or []):
                    peff = last["plan_effort"]
                self._last_gemini_plan_fam, self._last_gemini_plan_effort = pfam, peff
            else:
                if last.get("plan_model") in PLAN_MODELS:
                    self._last_claude_plan_model = last["plan_model"]
                if last.get("plan_effort") in EFFORTS:
                    self._last_claude_plan_effort = last["plan_effort"]
            rm = last.get("review_model") or "sonnet"
            if rm.startswith("gemini"):
                rfam, reff = split_gemini_slug(rm, fams)
                if last.get("review_effort") in (fams.get(rfam) or []):
                    reff = last["review_effort"]
                self.vars["review_model"].set(rfam)
                self.vars["review_effort"].set(reff)
            elif rm in REVIEW_MODELS:
                self.vars["review_model"].set(rm)
                if last.get("review_effort") in EFFORTS:
                    self.vars["review_effort"].set(last["review_effort"])
            self._sync_review_effort()
            if last.get("gemini_model"):
                gfam, geff = split_gemini_slug(last["gemini_model"], fams)
                if last.get("gemini_effort") in (fams.get(gfam) or []):
                    geff = last["gemini_effort"]
                self._last_gemini_model, self._last_free_effort = gfam, geff
            self._set_profile_label(None)
        if last.get("claude_exec_model") in CLAUDE_EXEC_MODELS:
            self._last_claude_exec_model = last["claude_exec_model"]
        if last.get("claude_exec_effort") in EFFORTS:
            self._last_claude_exec_effort = last["claude_exec_effort"]
        runner = last.get("runner") or m.get("default_runner", "manual")
        self.vars["runner"].set(next((d for d, v in RUNNERS if v == runner), RUNNERS[0][0]))
        self.set_planner(planner, mark_custom=False)
        self.set_executor(last.get("executor") or "gemini", mark_custom=False)
        if last.get("profile") == "ozel":
            is_cp = (planner == "claude" and last.get("executor") == "claude"
                     and last.get("plan_model") == "opus" and last.get("plan_effort") == "max"
                     and last.get("claude_exec_model") == "sonnet")
            self._set_profile_label(None, custom_label="Opus Max → Sonnet" if is_cp else None)
        lvl = int(last.get("level") or 2)
        self.vars["level"].set(next((d for d, v in LEVELS if v == lvl), LEVELS[1][0]))
        mode = last.get("mode") or "persistent"
        self.vars["mode"].set(next((d for d, v in MODES if v == mode), MODES[1][0]))
        self.vars["rounds"].set(str(last.get("max_rounds") or 3))
        pm = {"dogrudan": "kisa"}.get(last.get("plan_mode") or "detayli", last.get("plan_mode") or "detayli")
        self.vars["plan_mode"].set(next((d for d, v in PLAN_MODES if v == pm), PLAN_MODES[0][0]))
        bgt = last.get("task_budget_usd")
        bgt_str = f"{float(bgt):.2f}" if bgt else "Limitsiz"
        self.vars["budget_usd"].set(bgt_str if bgt_str in BUDGET_OPTIONS else "Limitsiz")
        self.ask_user.set(bool(last.get("ask_user")))
        self.auto_approve.set(bool(last.get("auto_approve")))
        self._update_adv_summary()

    def refresh_models(self):
        self.refresh_btn.configure(state="disabled")
        self.vars["msg"].set("agy modelleri taranıyor (discover)…")

        def work():
            try:
                r = subprocess.run([sys.executable, str(ORCH), "discover"], capture_output=True, encoding="utf-8",
                                   errors="replace", timeout=180, creationflags=NO_WINDOW)
                ok, out = r.returncode == 0, (r.stderr or r.stdout).strip()
            except Exception as e:  # noqa: BLE001
                ok, out = False, str(e)
            self.root.after(0, lambda: self._refresh_done(ok, out))
        threading.Thread(target=work, daemon=True).start()

    def _refresh_done(self, ok: bool, out: str):
        self.refresh_btn.configure(state="normal")
        self.models = load_models()
        fams = gemini_families(self.models)
        fam_names = list(fams.keys())
        self.review_cb.configure(values=list(REVIEW_MODELS) + fam_names)
        if self.active_planner == "gemini":
            cur = self.vars["plan_model"].get()
            self.plan_cb.configure(values=fam_names)
            if cur not in fam_names and fam_names:
                self.vars["plan_model"].set(fam_names[0])
                self._last_gemini_plan_fam = fam_names[0]
            self._sync_plan_effort()
        if self.active_executor == "gemini":
            cur = self.vars["gemini_model"].get()
            self.gemini_cb.configure(values=fam_names)
            if cur not in fam_names and fam_names:
                self.vars["gemini_model"].set(fam_names[0])
                self._last_gemini_model = fam_names[0]
            self._sync_gemini_effort()
        self._update_adv_summary()
        self.vars["msg"].set(f"Modeller yenilendi: {len(fam_names)} Gemini ailesi." if ok
                             else f"discover başarısız: {out[-160:]}")

    def collect(self) -> dict:
        v = {k: var.get() for k, var in self.vars.items()}
        if self.active_planner == "gemini":
            p_model, p_eff = compose_gemini_slug(v["plan_model"], v["plan_effort"], self.models)
        else:
            p_model, p_eff = v["plan_model"], v["plan_effort"]

        if v["review_model"] not in REVIEW_MODELS:
            r_model, r_eff = compose_gemini_slug(v["review_model"], v["review_effort"], self.models)
            reviewer_val = "gemini"
        else:
            r_model, r_eff = v["review_model"], v["review_effort"]
            reviewer_val = "claude"

        is_claude_exec = self.active_executor == "claude"
        if is_claude_exec:
            ce_model = v["gemini_model"] if v["gemini_model"] in CLAUDE_EXEC_MODELS else "sonnet"
            ce_eff = None if ce_model == "haiku" else (v["gemini_effort"] if v["gemini_effort"] in EFFORTS else "medium")
            g_slug, g_eff = compose_gemini_slug(self._last_gemini_model, self._last_free_effort, self.models)
            runner_val = "cli"
        else:
            g_slug, g_eff = compose_gemini_slug(v["gemini_model"], v["gemini_effort"], self.models)
            ce_model = self._last_claude_exec_model or "sonnet"
            ce_eff = self._last_claude_exec_effort or "medium"
            runner_val = dict(RUNNERS)[v["runner"]]
        bgt_raw = v.get("budget_usd", "Limitsiz")
        try:
            bgt_val = None if bgt_raw in ("", "Limitsiz") else float(bgt_raw)
        except ValueError:
            bgt_val = None
        selected = {
            "claude_plan_model": p_model, "claude_plan_effort": p_eff,
            "claude_review_model": r_model, "claude_review_effort": r_eff,
            "gemini_model": g_slug or None, "gemini_effort": g_eff,
            "claude_exec_model": ce_model, "claude_exec_effort": ce_eff,
        }
        custom = self.active_profile == "ozel"
        return {
            "task": self._get_task_text(),
            "profile": self.active_profile,
            "planner": self.active_planner,
            "executor": self.active_executor,
            "reviewer": reviewer_val,
            "runner": runner_val,
            "level": dict(LEVELS)[v["level"]],
            "mode": dict(MODES)[v["mode"]],
            "max_rounds": int(v["rounds"] or 3),
            **{k: (val if (custom or k.startswith("claude_exec_")
                           or (self.active_planner == "gemini" and k.startswith("claude_plan_"))
                           or (reviewer_val == "gemini" and k.startswith("claude_review_"))) else None)
               for k, val in selected.items()},
            "selected": selected,
            "images": [str(p) for p in self.images],
            "plan_mode": dict(PLAN_MODES).get(v["plan_mode"], "detayli"),
            "ask_user": bool(self.ask_user.get()),
            "auto_approve": bool(self.auto_approve.get()),
            "task_budget_usd": bgt_val,
            "remember": bool(self.remember.get()),
            "created_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def _remember(self, req: dict):
        if not req["remember"]:
            return
        m = load_models()
        sel = req["selected"]
        m["launcher_last_used"] = {
            "profile": req["profile"], "planner": req["planner"],
            "executor": req["executor"], "reviewer": req["reviewer"], "runner": req["runner"],
            "plan_model": sel["claude_plan_model"], "plan_effort": sel["claude_plan_effort"],
            "review_model": sel["claude_review_model"], "review_effort": sel["claude_review_effort"],
            "gemini_model": sel["gemini_model"], "gemini_effort": sel["gemini_effort"],
            "claude_exec_model": sel["claude_exec_model"], "claude_exec_effort": sel["claude_exec_effort"],
            "plan_mode": req["plan_mode"], "ask_user": req["ask_user"],
            "auto_approve": req["auto_approve"], "task_budget_usd": req["task_budget_usd"],
        }
        task = (req.get("task") or "").strip()
        if task:
            recent = [t for t in (m.get("recent_tasks") or []) if t != task]
            m["recent_tasks"] = ([task] + recent)[:5]
        save_models(m)

    # ------------------------------------------------------------------ eylemler
    def start(self, confirm: bool = True):
        req = self.collect()
        if not req["task"]:
            self.err.configure(text="Görev metni boş olamaz — ne yapılacağını yaz.")
            self.text.focus_set()
            return
        self._remember(req)
        if self.out_path:
            self.result = req
            self.root.destroy()
            return
        st = load_json(F_STATE) or {}
        args = ["start", "--request", str(F_REQUEST)]
        if st.get("status") and st["status"] not in ("IDLE", "APPROVED", "STOPPED", "ERROR", "TIMEOUT",
                                                       "LOOP_DETECTED", "MAX_ROUNDS_REACHED"):
            from tkinter import messagebox
            if confirm and not messagebox.askyesno(
                    "Aktif görev var", f"Bu projede aktif bir görev var ({st['status']}).\n"
                    "Arşivlenip yeni görev başlatılsın mı?", parent=self.root):
                return
            args.append("--force")
        BRIDGE.mkdir(parents=True, exist_ok=True)
        F_REQUEST.write_text(json.dumps(req, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.show_monitor(since=time.time())
        exec_lbl = f"Claude {req['selected']['claude_exec_model']}" if req["executor"] == "claude" else f"Gemini {req['selected']['gemini_model']}"
        self.add_event(dt.datetime.now().strftime("%H:%M:%S"), "user",
                       f"görev başlatıldı ({exec_lbl}): " + short(req["task"], 120)
                       + (f" · {len(req['images'])} görsel" if req["images"] else ""), req["task"])
        self.run_orch(*args)

    def run_orch(self, *args: str):
        LOGS.mkdir(parents=True, exist_ok=True)
        logf = open(LOGS / "gui_run.log", "a", encoding="utf-8")
        logf.write(f"\n=== {dt.datetime.now():%Y-%m-%d %H:%M:%S} orchestrator {' '.join(args)}\n")
        logf.flush()
        flags = NO_WINDOW | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", AI_BRIDGE_ROOT=str(ROOT))
        self.proc = subprocess.Popen([sys.executable, str(ORCH), *args], cwd=ROOT, stdout=logf,
                                     stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env,
                                     creationflags=flags)
        logf.close()
        self.proc_args = args
        self.vars["m_msg"].set(f"çalıştırıldı: ylmzsrht-bridge {' '.join(a if ' ' not in a else repr(a) for a in args)}")
        self.last_status = None
        self.poll(reschedule=False)

    def do_stop(self):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", AI_BRIDGE_ROOT=str(ROOT))
        r = subprocess.run([sys.executable, str(ORCH), "stop"], cwd=ROOT, capture_output=True, encoding="utf-8",
                           errors="replace", env=env, timeout=60, creationflags=NO_WINDOW)
        self.add_event(dt.datetime.now().strftime("%H:%M:%S"), "user", "DURDUR'a basıldı",
                       (r.stdout + r.stderr).strip())
        self.last_status = None
        self.poll(reschedule=False)

    def toggle_ask(self):
        env = dict(os.environ, PYTHONIOENCODING="utf-8", AI_BRIDGE_ROOT=str(ROOT))
        val = "on" if self.m_ask.get() else "off"
        subprocess.run([sys.executable, str(ORCH), "config", "--ask-user", val], cwd=ROOT, capture_output=True,
                       env=env, timeout=60, creationflags=NO_WINDOW)
        self.add_event(dt.datetime.now().strftime("%H:%M:%S"), "user",
                       f"danış {'AÇIK' if val == 'on' else 'KAPALI'} (sonraki adımlardan itibaren)")

    def send_answer(self):
        ans = self.a_text.get("1.0", "end-1c").strip()
        if not ans:
            self.vars["m_msg"].set("Yanıt boş olamaz.")
            return
        self.a_text.delete("1.0", "end")
        self.add_event(dt.datetime.now().strftime("%H:%M:%S"), "user", "yanıt: " + short(ans, 140), ans)
        self.run_orch("answer", "--text", ans)

    def summary(self) -> str:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", AI_BRIDGE_ROOT=str(ROOT))
        try:
            r = subprocess.run([sys.executable, str(ORCH), "summary"], cwd=ROOT, capture_output=True,
                               encoding="utf-8", errors="replace", env=env, timeout=60, creationflags=NO_WINDOW)
            return r.stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            return f"(özet alınamadı: {e})"

    def ask_note(self, title: str, prompt: str) -> str | None:
        tk, ttk = self.tk, self.ttk
        w = tk.Toplevel(self.root, bg=BG)
        w.title(title)
        w.transient(self.root)
        w.grab_set()
        ttk.Label(w, text=prompt, padding=(14, 12, 14, 6)).pack(anchor="w")
        t = tk.Text(w, height=5, width=68, wrap="word", bg=INPUT, fg=FG, insertbackground="#ffffff", relief="flat",
                    font=FONT, padx=12, pady=10, highlightthickness=1, highlightbackground=BORDER,
                    highlightcolor=ACCENT, spacing1=4, spacing2=2, spacing3=4)
        t.pack(fill="both", expand=True, padx=14)
        res = {"v": None}

        def ok(_e=None):
            res["v"] = t.get("1.0", "end-1c").strip() or None
            w.destroy()
        bar = ttk.Frame(w, padding=14)
        bar.pack(fill="x")
        ttk.Button(bar, text="Gönder (Ctrl+Enter)", style="Accent.TButton", command=ok).pack(side="right")
        ttk.Button(bar, text="Vazgeç", command=w.destroy).pack(side="right", padx=(0, 8))
        t.bind("<Control-Return>", lambda e: (ok(), "break")[1])
        w.bind("<Escape>", lambda e: w.destroy())
        self._center_modal(w, 560, 240)
        t.focus_set()
        self.root.wait_window(w)
        return res["v"]

    def act(self, name: str):
        st = load_json(F_STATE) or {}
        if name == "approve":
            self.run_orch("approve")
        elif name == "revise":
            note = self.ask_note("Planı Revize Et", "Claude'a revizyon notu:")
            if note:
                self.add_event(dt.datetime.now().strftime("%H:%M:%S"), "user", "revize: " + short(note, 140), note)
                self.run_orch("revise", "--note", note)
        elif name == "next":
            self.run_orch("next")
        elif name == "next_force":
            self.run_orch("next", "--force")
        elif name == "note":
            who = "Claude uygulayıcıya" if st.get("executor") == "claude" else "Gemini'ye"
            note = self.ask_note("Not ile Devam", f"{who} iletilecek not (ör. \"ek kontrolü atla, imzala\"):")
            if note:
                self.run_orch("next", "--note", note)
        elif name == "more_round":
            env = dict(os.environ, AI_BRIDGE_ROOT=str(ROOT))
            subprocess.run([sys.executable, str(ORCH), "config", "--max-rounds", str(int(st.get("max_rounds", 3)) + 1)],
                           cwd=ROOT, capture_output=True, env=env, creationflags=NO_WINDOW)
            self.run_orch("next")
        elif name == "reconfig":
            self.open_reconfig()
        elif name == "copy":
            self.root.clipboard_clear()
            self.root.clipboard_append(GEMINI_POINTER_MANUAL)
            self.vars["m_msg"].set("Prompt panoya kopyalandı — Antigravity paneline yapıştır.")
        elif name == "plan":
            self.show_doc(BRIDGE / "PLAN.md", "PLAN.md")
        elif name == "copy_summary":
            text = ("AI Bridge görevi tamamlandı. Aşağıdaki özete göre son kontrol ve merge/push akışını başlat (önce kontrol et, "
                    "bana göster; merge + push benim onayımla):\n\n" + self.summary())
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.vars["m_msg"].set("Özet panoya kopyalandı — Claude sohbetine yapıştır.")
        elif name == "folder":
            self._open(BRIDGE)
        elif name == "new":
            self.show_form()
        elif name == "stop":
            self.do_stop()

    @staticmethod
    def _open(p: Path):
        try:
            os.startfile(str(p))  # type: ignore[attr-defined]
        except (OSError, AttributeError):
            pass

    def _buttons_for(self, status: str, busy: bool) -> list[tuple]:
        if busy or status in ACTIVE:
            return [("■ Durdur", "stop", "Danger.TButton"), ("Klasörü aç", "folder", None)]
        return {
            "WAITING_APPROVAL": [("Onayla ✓", "approve", "Success.TButton"), ("Revize…", "revise", None),
                                 ("⚙ Model Değiştir", "reconfig", None), ("Durdur", "stop", "Danger.TButton")],
            "WAITING_GEMINI_MANUAL": [("Prompt'u kopyala", "copy", None),
                                      ("Gemini bitirdi → Devam", "next", "Accent.TButton"),
                                      ("Durdur", "stop", "Danger.TButton")],
            "LOOP_DETECTED": [("Yine de devam", "next_force", "Accent.TButton"), ("Not ile devam…", "note", None),
                              ("⚙ Model Değiştir", "reconfig", None), ("Yeni görev", "new", None)],
            "MAX_ROUNDS_REACHED": [("+1 tur ve devam", "more_round", "Accent.TButton"),
                                   ("⚙ Model Değiştir", "reconfig", None), ("Yeni görev", "new", None)],
            "APPROVED": [("Claude'a kopyala", "copy_summary", "Accent.TButton"),
                         ("Yeni görev", "new", None), ("Klasörü aç", "folder", None)],
            "WAITING_USER": [("Durdur", "stop", "Danger.TButton")],
        }.get(status, [("Devam", "next", "Accent.TButton"), ("Not ile devam…", "note", None),
                       ("⚙ Model Değiştir", "reconfig", None), ("Yeni görev", "new", None)])

    def _render_actions(self, status: str, busy: bool):
        ttk = self.ttk
        for w in self.actions.winfo_children():
            w.destroy()
        for label, name, style in self._buttons_for(status, busy):
            kw = {"style": style} if style else {}
            ttk.Button(self.actions, text=label, command=lambda n=name: self.act(n), **kw).pack(side="left",
                                                                                                padx=(0, 8))
        ttk.Button(self.actions, text="Kapat (iş sürer)", command=self.cancel).pack(side="right")

    def poll(self, reschedule: bool = True):
        try:
            self._poll_once()
        finally:
            if reschedule:
                self.root.after(1000, self.poll)

    def _poll_once(self):
        if not self.mon.winfo_ismapped() or self.feed is None:
            return
        for e in self.feed.poll():
            self.add_event(*e)
        st = load_json(F_STATE) or {}
        status = st.get("status", "IDLE")
        busy = self.proc is not None and self.proc.poll() is None
        if self.proc is not None and not busy:
            rc = self.proc.returncode
            if rc not in (0, None):
                tail = (LOGS / "gui_run.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()[-3:]
                self.add_event(dt.datetime.now().strftime("%H:%M:%S"), "deny",
                               f"orkestratör hata ile bitti (rc={rc}): {short(' '.join(tail), 140)}", "\n".join(tail))
            self.proc = None

        # Aktif durumdan bekleme/onay durumuna geçince hafif ses bildirimi
        if (not self.smoke_mode and self.sound_on.get()
                and self._prev_state_name in ACTIVE
                and status in ("WAITING_APPROVAL", "WAITING_USER", "APPROVED")):
            play_chime()
        self._prev_state_name = status

        label, color = STATUS_TR.get(status, (status, "#ffffff"))
        if busy and status not in ACTIVE:
            label, color = "Başlatılıyor…", ACCENT
        self.vars["m_status"].set(label)
        self.m_status.configure(fg=color)
        self.m_stripe.configure(bg=color)

        if busy or status in ACTIVE:
            t0 = parse_ts(st.get("started_at", "")) or self._mon_started or time.time()
            self.vars["m_elapsed"].set(f"⏱ {fmt_elapsed(time.time() - t0)}")
        else:
            self.vars["m_elapsed"].set("")

        tl = st.get("timeline") or []
        last = tl[-1]["t"][11:] if tl else "-"
        prof = st.get("profile", "-")
        exec_lbl = "Claude" if st.get("executor") == "claude" else "Gemini"
        bgt = f" / ${st['task_budget_usd']:.2f}" if st.get("task_budget_usd") else ""
        self.vars["m_sub"].set(
            f"Tur {st.get('current_round', 0)}/{st.get('max_rounds', '-')} · Kademe {st.get('level', '-')} · "
            f"Uygulayıcı: {exec_lbl} · Profil: {prof} · Maliyet: ${st.get('total_cost_usd', 0):.3f}{bgt} · Son: {last}"
            + (f" · {len(st.get('images') or [])} görsel" if st.get("images") else ""))
        note = st.get("status_note", "")
        self.vars["m_task"].set(short(st.get("task", ""), 260) + (f"\n→ {short(note, 200)}" if note else ""))

        key = (status, busy)
        if key != self.last_status:
            self.last_status = key
            self._render_actions(status, busy)
            self.m_ask.set(bool(st.get("ask_user")))
            if status == "WAITING_APPROVAL" and st.get("plan_summary"):
                self.plan_text.configure(text="\n".join(b if b.startswith(("-", "*", "•")) else f"• {b}"
                                                        for b in st["plan_summary"]))
                self.plan_card.pack(fill="x", pady=(10, 0), before=self.tl_card)
            else:
                self.plan_card.pack_forget()
            if status == "WAITING_USER" and not busy:
                who = {
                    "GEMINI": "Gemini",
                    "GEMINI_PLAN": "Gemini (plan)",
                    "GEMINI_REVIEW": "Gemini (kontrol)",
                    "CLAUDE_EXEC": "Claude (uygulayıcı)",
                    "CLAUDE_PLAN": "Claude (plan)",
                    "CLAUDE_REVIEW": "Claude (kontrol)",
                }.get(st.get("user_question_from"), "Ajan")
                self.q_card.title_lbl.configure(text=f"{who} sana danışıyor")
                self._set_text(self.q_text, st.get("user_question") or "")
                self.q_card.pack(fill="x", pady=(10, 0), before=self.tl_card)
                self.a_text.focus_set()
            else:
                self.q_card.pack_forget()
            if status == "APPROVED" and not busy:
                self._set_text(self.r_text, self.summary())
                self.r_card.pack(fill="x", pady=(10, 0), before=self.tl_card)
            else:
                self.r_card.pack_forget()

    @staticmethod
    def _set_text(w, text: str):
        w.configure(state="normal")
        w.delete("1.0", "end")
        w.insert("1.0", text)
        w.configure(state="disabled")

    def cancel(self):
        self.result = None
        self.root.destroy()

    def run(self) -> dict | None:
        self.root.after(1000, self.poll)
        self.root.mainloop()
        return self.result


# ----------------------------------------------------------------------------- test

def screenshot(root, out: str) -> None:
    root.update()
    x, y, w, h = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
    ps = ("Add-Type -AssemblyName System.Drawing; Add-Type -Name D -Namespace W -MemberDefinition "
          "'[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();'; [W.D]::SetProcessDPIAware() | Out-Null; "
          f"$b=New-Object System.Drawing.Bitmap {w},{h}; $g=[System.Drawing.Graphics]::FromImage($b); "
          f"$g.CopyFromScreen({x},{y},0,0,$b.Size); $b.Save('{out}')")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=30)


def smoke(png_prefix: str | None) -> int:
    dpi_aware()
    app = App(force_form=True, smoke_mode=True)
    checks = []

    def ok(name, cond):
        checks.append((name, bool(cond)))

    def step():
        r = app.root
        app.set_planner("claude", mark_custom=False)
        app.set_executor("gemini", mark_custom=False)
        app.apply_profile("ekonomik")
        ok("profil doldurdu + etiket", app.vars["profile_label"].get() == "Ekonomik")
        ok("Gemini aile + efor seçilebilir",
           app.vars["gemini_model"].get() == "gemini-4-neon"
           and str(app.gemini_eff_cb.cget("state")) == "readonly")
        app.vars["gemini_effort"].set("xhigh")
        app._on_exec_effort_change()
        app._mark_custom()
        ok("elle değişiklik → Özel", app.vars["profile_label"].get() == "Özel")
        ok("Gemini efor slug birleşimi",
           app.collect()["selected"]["gemini_model"] == "gemini-4-neon-xhigh")

        app.set_planner("gemini")
        app.vars["plan_model"].set("gemini-4-hydrogen")
        app._on_plan_model_change()
        app.vars["plan_effort"].set("high")
        app._on_plan_effort_change()
        req_gp = app.collect()
        ok("Planlayıcı Gemini geçişi",
           req_gp["planner"] == "gemini" and req_gp["claude_plan_model"] == "gemini-4-hydrogen-high")

        ok("gelişmiş çekmece aç/kapa", not app._adv_open and (app.toggle_advanced() or True)
           and app._adv_open and app.adv_card.winfo_manager() == "pack")
        app.toggle_advanced()

        app._clear_placeholder()
        app.text.delete("1.0", "end")
        app.start()
        ok("boş görev → uyarı", "boş" in app.err.cget("text"))
        png = CODE / "tmp" / "smoke_kare.png"
        png.parent.mkdir(exist_ok=True)
        im = app.tk.PhotoImage(width=60, height=40)
        im.put("#d00000", to=(0, 0, 60, 40))
        im.write(str(png), format="png")
        ok("görsel ekle → çip", app.add_image(png) and len(app.images) == 1)
        app.vars["plan_mode"].set(PLAN_MODES[1][0])
        app.ask_user.set(True)
        app.auto_approve.set(True)
        app.vars["budget_usd"].set("1.00")
        app.text.insert("1.0", "Opus Max ile plan yap, Sonnet ile navbar taşmasını düzelt")
        app.err.configure(text="")
        app.apply_opus_sonnet_preset()
        req = app.collect()
        ok("Opus Max -> Sonnet + auto_approve + budget", req["executor"] == "claude"
           and req["claude_plan_model"] == "opus" and req["claude_plan_effort"] == "max"
           and req["claude_exec_model"] == "sonnet" and req["claude_exec_effort"] == "medium"
           and req["auto_approve"] is True and req["task_budget_usd"] == 1.0)
        app.clear_task()
        ok("Temizle -> placeholder + boş görev", app._placeholder_on and app.collect()["task"] == "")
        orig_root = ROOT
        new_sub = orig_root / "subproj"
        set_root(new_sub)
        ok("set_root -> yol güncellendi", ROOT == new_sub.resolve() and F_STATE == new_sub.resolve() / ".bridge" / "state.json")
        set_root(orig_root)
        app.show_monitor()
        r.after(900, step2)

    def step2():
        r = app.root
        app._poll_once()
        r.update()
        stp = load_json(F_STATE) or {}
        stp.update(status="WAITING_USER", user_question="1. Eski sütun silinsin mi, gizlensin mi?",
                   user_question_from="CLAUDE_EXEC", ask_user=True, task="Demo görev", current_round=1, max_rounds=3)
        BRIDGE.mkdir(parents=True, exist_ok=True)
        F_STATE.write_text(json.dumps(stp, ensure_ascii=False), encoding="utf-8")
        app._poll_once()
        r.update()
        ok("CLAUDE_EXEC soru başlığı", "Claude (uygulayıcı)" in app.q_card.title_lbl.cget("text"))
        stp.update(status="APPROVED", last_claude_report="Kritik maddeler tamam.")
        F_STATE.write_text(json.dumps(stp, ensure_ascii=False), encoding="utf-8")
        app._poll_once()
        r.update()
        ok("APPROVED sonuç kartı", app.r_card.winfo_manager() == "pack")
        sample_md = (
            "## R0 · GEMINI_PLAN · PLAN_READY\n"
            "- **Özet**: [KRİTİK] `Get-Date` çalıştır.\n\n"
            "<!-- BRIDGE_SIGNATURE\nAGENT: GEMINI_PLAN\nROUND: 0\nTURN_ID: R0-GEMINI-PLAN-561d\n"
            "STATUS: PLAN_READY\nSUMMARY: Saat kontrolü yapılacak.\n-->\n\n"
            "## R1 · CLAUDE_EXEC · WORK_DONE\n"
            "- Testler: `Get-Date` → ok\n"
        )
        tmp_t = app.tk.Text(app.root)
        app._render_md_doc(tmp_t, sample_md, raw=False)
        rendered = tmp_t.get("1.0", "end")
        ok("MD viewer aktör başlığı + imza daraltma",
           "Gemini (Plan)" in rendered and "Claude (Uygulayıcı)" in rendered
           and "✓ İmza [R0-GEMINI-PLAN-561d]" in rendered and "BRIDGE_SIGNATURE" not in rendered)
        app._render_md_doc(tmp_t, sample_md, raw=True)
        ok("MD viewer ham metin modu", "BRIDGE_SIGNATURE" in tmp_t.get("1.0", "end"))
        app.root.destroy()

    app.root.after(600, step)
    app.root.mainloop()
    for name, good in checks:
        print(("✓ " if good else "✗ ") + name)
    return 0 if checks and all(g for _, g in checks) else 1


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="AI Bridge (ylmzsrht) kontrol merkezi")
    ap.add_argument("--out", help="(eski akış) Başlat'ta seçimleri bu JSON'a yaz ve kapan")
    ap.add_argument("--run", action="store_true", help="(varsayılan davranış; geriye uyumluluk için)")
    ap.add_argument("--prefill", default="", help="Görev kutusunun başlangıç metni")
    ap.add_argument("--new", action="store_true", help="Aktif görev olsa da yeni görev formuyla aç")
    ap.add_argument("--smoke", nargs="?", const="", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.smoke is not None:
        return smoke(a.smoke or None)
    dpi_aware()
    try:
        app = App(prefill=a.prefill, out_path=Path(a.out) if a.out else None, force_form=a.new or bool(a.prefill))
        req = app.run()
    except Exception as e:  # noqa: BLE001 — Tk açılamadıysa (ör. masaüstü yok)
        print(f"Pencere açılamadı: {e}", file=sys.stderr)
        return 1
    if a.out:
        if req is None:
            print("İptal edildi.")
            return 2
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(req, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"İstek yazıldı: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
