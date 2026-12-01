#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AI Bridge orkestratörü — Claude Code (`claude`) <-> Google Antigravity (`agy`).

İki ajan yalnızca `.bridge/MEMORY.md` sonuna imza bloğu yazarak haberleşir; hiçbir ajan
dosya izlemez. Bu script imzayı okuyup sıradaki ajanı tetikler.

- Yalnızca Python 3.10+ standart kütüphanesi; Windows (Git Bash / PowerShell) hedefli.
- Claude'un çıktısı stdout JSON'dan okunur; Claude hiçbir zaman dosya yazmaz
  (planı ve imzasını orkestratör dosyaya işler).
- `agy -p` stdout'u güvenilmez (upstream #76/#318): Gemini'nin bittiği yalnızca
  MEMORY.md'deki imzadan anlaşılır; takılırsa `taskkill /F /T` ile kapatılır.

Kurulum (genel, her projede): kod ve models.json `~/.ai-bridge/`; görev verileri o anki projenin
`<proje kökü>/.bridge/` klasöründe (git'te `.git/info/exclude` ile yok sayılır). Proje kökü:
AI_BRIDGE_ROOT ortam değişkeni → çalışılan klasörün git kökü → çalışılan klasör.
Projeye özel ayarlar (isteğe bağlı): `.bridge/project.json`
  {"agent_env": {...}, "test_command": ..., "secret_files": [".env"],
   "guard": {"live_env_var": "DB_ENGINE", "local_value": "sqlite3"}, "gemini_notes": ["..."]}

Kullanım: python ~/.ai-bridge/orchestrator.py <komut> --help   (proje klasöründen)
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

CODE = Path(__file__).resolve().parent


def resolve_root() -> Path:
    env = os.environ.get("AI_BRIDGE_ROOT")
    if env:
        return Path(env).resolve()
    try:
        r = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, encoding="utf-8",
                           errors="replace", timeout=20)
        if r.returncode == 0 and r.stdout.strip():
            return Path(r.stdout.strip()).resolve()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return Path.cwd().resolve()


ROOT = resolve_root()
BRIDGE = ROOT / ".bridge"
F_MODELS = CODE / "models.json"
F_PROJECT = BRIDGE / "project.json"
F_AGY_SESSION = BRIDGE / "agy_session.json"
F_STATE = BRIDGE / "state.json"
F_PLAN = BRIDGE / "PLAN.md"
F_MEMORY = BRIDGE / "MEMORY.md"
F_ROLLING = BRIDGE / "gemini_rolling_context.md"
F_NEXT = BRIDGE / "NEXT_GEMINI_PROMPT.md"
F_DASH = BRIDGE / "DASHBOARD.md"
F_STOP = BRIDGE / "STOP"
LOGS = BRIDGE / "logs"
ARCHIVE = BRIDGE / "archive"

IS_WIN = os.name == "nt"
EFFORTS = ("low", "medium", "high", "xhigh", "max")
SIG_STATUSES = ("PLAN_READY", "WORK_DONE", "QUESTION_FOR_GEMINI", "QUESTION_FOR_USER", "FIX_REQUIRED", "APPROVED")
WAITING = {"WAITING_APPROVAL", "WAITING_GEMINI_MANUAL", "WAITING_USER"}
TERMINAL = {"APPROVED", "STOPPED", "LOOP_DETECTED", "MAX_ROUNDS_REACHED", "TIMEOUT", "ERROR", "IDLE"}
OVERRIDE_KEYS = ("claude_plan_model", "claude_plan_effort", "claude_review_model",
                 "claude_review_effort", "gemini_model", "gemini_effort",
                 "claude_exec_model", "claude_exec_effort")
CONFIG_KEYS = OVERRIDE_KEYS + ("profile", "planner", "executor", "reviewer", "gemini_runner",
                               "max_rounds", "allow_paid_credits", "ask_user", "auto_approve", "task_budget_usd")
ASK_ON = ("KULLANICIYA DANIŞMA AÇIK: yalnızca ÖNEMLİ noktalarda dur ve kullanıcıya kısa, numaralı sorular sor "
          "(gereksinim belirsiz ve yanlış tahmin pahalı; birden fazla makul çözüm arasında kullanıcı tercihi gerekir; "
          "veri/şema/migration değişikliği; silme; canlı sisteme dokunan işlem; kapsamın belirgin dışına çıkma). "
          "Bunun için STATUS: QUESTION_FOR_USER kullan. Önemsiz konularda sorma; makul varsayımla ilerle.")
ASK_OFF = "Kullanıcıya soru sorma; belirsizlikte makul varsayım yap ve varsayımı raporda belirt."
SHORT_PLAN_RULE = ("KISA PLAN modu: yalnızca görevi yapmak için GEREKLİ adımları yaz (en fazla 5–7 madde); "
                   "ek iyileştirme, refactor, kapsam genişletme, ayrıntılı açıklama YOK. [KRİTİK] yalnızca gerçekten "
                   "olmazsa olmaz 1–2 madde. Doğrulama: doğrudan ilgili test bir kez (yoksa hiç). KISA_OZET 2–3 madde.")
VERIFY_RULE = ("Doğrulamayı işin büyüklüğüyle ORANTILI tut: küçük işte yalnızca doğrudan ilgili test modülü "
               "bir kez; tarayıcı/ekran görüntüsü kontrolü yalnızca görev açıkça isterse; fazladan iyileştirme yok.")
DIFF_EXCLUDE_DIRS = (".bridge", "node_modules", "dist", "build")
DIFF_EXCLUDE_FILES = ("*.lock", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
                      "poetry.lock", "*.min.js", "*.min.css")
DIFF_MAX_LINES = 350
REVIEW_STATUSES = {
    1: ("QUESTION_FOR_GEMINI", "APPROVED"),
    2: ("FIX_REQUIRED", "QUESTION_FOR_GEMINI", "APPROVED"),
    3: ("FIX_REQUIRED", "APPROVED"),
}
LEVEL_DESC = {
    1: "Ultra tasarruflu — aracın yok; yalnızca soru sorar ya da onaylarsın",
    2: "Dengeli — yalnızca [KRİTİK] maddeleri salt-okunur kontrol edersin",
    3: "Tam denetim — diff'i plana karşı tam denetler, düzeltme listesi yazarsın",
}
# Gemini cli modunda komut satırına giden tek satır (cmd.exe kaçış sorunları için ASCII).
GEMINI_POINTER_CLI = ("AI Bridge: .bridge/NEXT_GEMINI_PROMPT.md dosyasini oku ve oradaki "
                      "talimatlari eksiksiz uygula. Isin bitince MEMORY.md imzasini atmadan kapanma.")
GEMINI_POINTER_MANUAL = ("AI Bridge sırası sende: `.bridge/NEXT_GEMINI_PROMPT.md` dosyasını oku ve "
                         "oradaki talimatları eksiksiz uygula. İş bitince MEMORY.md'ye imzanı atmayı unutma.")

DEFAULT_MODELS = {
    "_aciklama": "AI Bridge model/effort profilleri. Gemini slug'larını `orchestrator.py discover` "
                 "`agy models` çıktısından günceller. `null` bütçe = --max-budget-usd eklenmez.",
    "claude_cli_path": None,
    "agy_cli_path": None,
    "default_profile": "dengeli",
    "default_runner": "manual",
    "poll_interval_sec": 2,
    "signature_stable_sec": 2,
    "gemini_exit_grace_sec": 5,
    "gemini_timeout_sec": 600,
    "claude_timeout_sec": 1200,
    "test_command": None,
    "claude": {
        "allowed_models": ["opus", "sonnet", "haiku", "claude-opus-*", "claude-sonnet-*", "claude-haiku-*"],
        "paid_credit_models": ["fable", "fable*", "claude-fable-*"],
        "no_effort_models": ["haiku", "claude-haiku-*"],
        "max_budget_usd": {"plan": 2.0, "level1": 0.15, "level2": 0.4, "level3": 0.8},
    },
    "gemini": {
        "supports_effort": True,
        "effort_in_slug": True,
        "no_effort_models": [],
        "known_models": [],
        "extra_args": [],
        "slug_source": "dokuman-ornegi (DOGRULANMADI) — agy kurulunca `discover` calistir",
    },
    "profiles": {
        "ekonomik": {
            "claude_plan": {"model": "sonnet", "effort": "medium"},
            "claude_review": {"model": "sonnet", "effort": "low"},
            "gemini": {"model": "gemini-3.8-flash-high", "effort": "medium"},
        },
        "dengeli": {
            "claude_plan": {"model": "opus", "effort": "medium"},
            "claude_review": {"model": "sonnet", "effort": "medium"},
            "gemini": {"model": "gemini-4-neon-high", "effort": "high"},
        },
        "agir": {
            "claude_plan": {"model": "opus", "effort": "high"},
            "claude_review": {"model": "sonnet", "effort": "high"},
            "gemini": {"model": "gemini-4-neon-xhigh", "effort": "xhigh"},
        },
    },
    "discovered": None,
}


class BridgeError(Exception):
    """Kullanıcıya gösterilecek, durumu ERROR yapan hata."""


class Stopped(Exception):
    """STOP kill-switch'i tetiklendi."""


# ----------------------------------------------------------------------------- yardımcılar

def now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def read_text(p: Path, default: str = "") -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return default


def write_text(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, p)


def append_text(p: Path, text: str) -> None:
    with open(p, "a", encoding="utf-8", newline="\n") as f:
        f.write(text)


def load_json(p: Path, default=None):
    try:
        return json.loads(read_text(p)) if p.exists() else default
    except json.JSONDecodeError as e:
        raise BridgeError(f"{p.name} bozuk JSON: {e}") from e


def save_json(p: Path, data) -> None:
    write_text(p, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def log(msg: str) -> None:
    line = f"[{now()}] {msg}"
    print(line, flush=True)
    logs = LOGS if BRIDGE.exists() else CODE / "logs"  # proje dışında (discover) projeye .bridge açma
    logs.mkdir(parents=True, exist_ok=True)
    append_text(logs / "bridge.log", line + "\n")


def load_project() -> dict:
    p = load_json(F_PROJECT) or {}
    p.setdefault("agent_env", {})
    p.setdefault("secret_files", [".env"])
    p.setdefault("gemini_notes", [])
    return p


def ensure_bridge_dir() -> None:
    """Projede .bridge/ açar ve yalnızca yerel olarak git'ten gizler (ekip reposuna girmez)."""
    BRIDGE.mkdir(parents=True, exist_ok=True)
    rc, gitdir = git(["rev-parse", "--git-common-dir"])
    if rc != 0:
        return
    excl = (ROOT / gitdir.strip()).resolve() / "info" / "exclude"
    text = read_text(excl)
    if not re.search(r"(?m)^/?\.bridge/?\s*$", text):
        excl.parent.mkdir(parents=True, exist_ok=True)
        append_text(excl, ("" if text.endswith("\n") or not text else "\n") +
                    "# AI Bridge — yalnızca yerel\n.bridge/\n")
        log(f".bridge/ yerel olarak git'ten gizlendi ({excl}).")


def short_id() -> str:
    return uuid.uuid4().hex[:4]


def cmdline(cmd: list[str]) -> str:
    return subprocess.list2cmdline(cmd) if IS_WIN else " ".join(map(repr, cmd))


def match_any(name: str, patterns) -> bool:
    return any(fnmatch.fnmatch(name.lower(), p.lower()) for p in patterns or [])


def version_key(text: str):
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", text)
    return tuple(int(x) for x in m.groups()) if m else (0, 0, 0)


# ----------------------------------------------------------------------------- models / state

def load_models() -> dict:
    m = load_json(F_MODELS)
    if m is None:
        m = json.loads(json.dumps(DEFAULT_MODELS))
        save_json(F_MODELS, m)
    for k, v in DEFAULT_MODELS.items():
        m.setdefault(k, v)
    return m


def new_state() -> dict:
    return {
        "task": "", "mode": "persistent", "level": 2, "planner": "claude", "executor": "gemini",
        "reviewer": "claude", "gemini_runner": "manual",
        "profile": "dengeli", **{k: None for k in OVERRIDE_KEYS},
        "allow_paid_credits": False, "dry_run": False,
        "current_round": 0, "max_rounds": 3, "next_action": None, "ask_user": False, "auto_approve": False,
        "task_budget_usd": None, "plan_mode": "detayli",
        "user_question": None, "user_question_from": None, "user_answer": None,
        "claude_session_id": None, "claude_exec_session_id": None, "gemini_plan_conv_id": None,
        "expected_turn_id": None, "expected_agent": None,
        "last_claude_status": None, "last_claude_report": "", "last_gemini_turn_id": None,
        "diff_hashes": [], "claude_fix_summaries": [],
        "active_pid": None, "active_agent": None,
        "status": "IDLE", "status_note": "", "plan_summary": [], "base_commit": None,
        "review_count": 0, "gemini_count": 0, "total_cost_usd": 0.0, "config_rev": 0,
        "effort_notes": [], "timeline": [], "started_at": now(), "updated_at": now(),
    }


def load_state(required: bool = True) -> dict | None:
    st = load_json(F_STATE)
    if st is None and required:
        raise BridgeError("Aktif görev yok. Önce: ai-bridge start --task \"...\"")
    if st is not None:
        for k, v in new_state().items():
            st.setdefault(k, v)
    return st


def refresh_config(st: dict) -> None:
    """`config` komutunun (başka süreç) yaptığı değişiklikleri çalışan duruma al."""
    disk = load_json(F_STATE)
    if disk and disk.get("config_rev", 0) > st.get("config_rev", 0):
        for k in CONFIG_KEYS + ("config_rev",):
            st[k] = disk.get(k)
        log(f"config güncellemesi alındı (rev {st['config_rev']}).")


def save_state(st: dict) -> None:
    refresh_config(st)
    st["updated_at"] = now()
    save_json(F_STATE, st)
    render_dashboard(st)


def set_status(st: dict, status: str, note: str = "") -> None:
    st["status"] = status
    st["status_note"] = note
    save_state(st)


def add_timeline(st: dict, agent: str, status: str, summary: str, files=None, cost=None) -> None:
    st["timeline"].append({
        "t": now(), "round": st["current_round"], "agent": agent, "status": status,
        "summary": (summary or "")[:160], "files": files, "cost": cost,
    })


def resolve(st: dict, models: dict) -> dict:
    """Profil + faz bazlı override'lardan etkin model/effort ayarlarını çıkarır."""
    name = st.get("profile") or models.get("default_profile", "dengeli")
    base_name = models.get("default_profile", "dengeli") if name == "ozel" else name
    prof = models["profiles"].get(base_name)
    if prof is None:
        raise BridgeError(f"Profil yok: {name}. Seçenekler: {', '.join(models['profiles'])}, ozel")
    ce_defaults = {"ekonomik": ("sonnet", "low"), "dengeli": ("sonnet", "medium"), "agir": ("sonnet", "high")}
    ce_m, ce_e = ce_defaults.get(base_name, ("sonnet", "medium"))
    eff = {
        "claude_plan_model": prof["claude_plan"]["model"], "claude_plan_effort": prof["claude_plan"].get("effort"),
        "claude_review_model": prof["claude_review"]["model"], "claude_review_effort": prof["claude_review"].get("effort"),
        "gemini_model": prof["gemini"]["model"], "gemini_effort": prof["gemini"].get("effort"),
        "claude_exec_model": (prof.get("claude_exec") or {}).get("model", ce_m),
        "claude_exec_effort": (prof.get("claude_exec") or {}).get("effort", ce_e),
    }
    for k in OVERRIDE_KEYS:
        if st.get(k):
            eff[k] = st[k]
    return eff


# ----------------------------------------------------------------------------- CLI yol keşfi

def find_claude(models: dict) -> str | None:
    for cand in (os.environ.get("CLAUDE_CLI_PATH"), models.get("claude_cli_path"), shutil.which("claude")):
        if cand and Path(cand).exists():
            return str(Path(cand))
    found = []
    for ext_dir in (Path.home() / ".vscode" / "extensions", Path.home() / ".vscode-insiders" / "extensions"):
        for d in ext_dir.glob("anthropic.claude-code-*"):
            for exe in ("claude.exe", "claude"):
                p = d / "resources" / "native-binary" / exe
                if p.exists():
                    found.append(p)
    if not found:
        return None
    return str(max(found, key=lambda p: version_key(p.parent.parent.parent.name)))


def agy_search_dirs() -> list[Path]:
    env = os.environ
    dirs = []
    for base, sub in (("LOCALAPPDATA", "agy/bin"), ("LOCALAPPDATA", "Programs/Antigravity"),
                      ("LOCALAPPDATA", "Antigravity"), ("LOCALAPPDATA", "Programs/antigravity-cli"),
                      ("ProgramFiles", "Antigravity")):
        if env.get(base):
            dirs.append(Path(env[base]) / sub)
    # ~/.gemini/bin: VS Code Antigravity eklentisinin kendi (eski olabilen) kopyası — en sona
    dirs += [Path.home() / ".antigravity", Path.home() / ".local" / "bin",
             Path.home() / ".gemini" / "antigravity-cli", Path.home() / ".gemini" / "bin"]
    return dirs


def find_agy(models: dict) -> str | None:
    for cand in (os.environ.get("AGY_CLI_PATH"), models.get("agy_cli_path"), shutil.which("agy")):
        if cand and Path(cand).exists():
            return str(Path(cand))
    for d in agy_search_dirs():
        if not d.is_dir():
            continue
        for pat in ("agy.exe", "agy.cmd", "agy", "bin/agy.exe", "bin/agy.cmd", "bin/agy", "*/bin/agy.exe"):
            hits = sorted(d.glob(pat))
            if hits:
                return str(hits[0])
    return None


# ----------------------------------------------------------------------------- git / diff

def git(args: list[str], check: bool = False) -> tuple[int, str]:
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=ROOT, capture_output=True,
                           encoding="utf-8", errors="replace", timeout=120)
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    if check and r.returncode != 0:
        raise BridgeError(f"git {' '.join(args)} başarısız: {r.stderr.strip()}")
    return r.returncode, r.stdout


def is_git_repo() -> bool:
    return git(["rev-parse", "--is-inside-work-tree"])[0] == 0


def pathspecs() -> list[str]:
    specs = ["--", "."]
    for d in DIFF_EXCLUDE_DIRS:
        specs.append(f":(exclude,glob)**/{d}/**")
    for f in DIFF_EXCLUDE_FILES:
        specs.append(f":(exclude,glob)**/{f}")
    return specs


def _excluded(path: str) -> bool:
    parts = path.replace("\\", "/").split("/")
    if any(p in DIFF_EXCLUDE_DIRS for p in parts[:-1]):
        return True
    return match_any(parts[-1], DIFF_EXCLUDE_FILES)


def _is_binary(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return b"\0" in f.read(8000)
    except OSError:
        return True


def _drop_binary_blocks(diff: str) -> str:
    blocks = re.split(r"(?m)^(?=diff --git )", diff)
    keep = [b for b in blocks if b and "\nBinary files " not in b and "GIT binary patch" not in b]
    return "".join(keep)


def collect_diff(base: str | None = None) -> dict:
    """Filtrelenmiş diff (görev başındaki commit'e — yoksa HEAD'e — göre; Gemini yerelde commit
    atsa da değişiklikler görünür) + izlenmeyen yeni metin dosyaları, stat, porcelain."""
    if not is_git_repo():
        return {"diff": "", "stat": "(git deposu değil — diff yok)", "porcelain": "", "files": 0}
    specs = pathspecs()
    ref = base or "HEAD"
    rc, diff = git(["diff", ref, "--no-color", "--no-ext-diff", *specs])
    if rc != 0:  # HEAD yoksa (ilk commit öncesi)
        rc, diff = git(["diff", "--no-color", "--no-ext-diff", *specs])
    _, stat = git(["diff", ref, "--stat", "--no-color", *specs])
    _, untracked = git(["ls-files", "--others", "--exclude-standard", *specs])
    new_files = [u for u in untracked.splitlines() if u.strip() and not _excluded(u)]
    for f in new_files:
        if _is_binary(ROOT / f):
            continue
        _, d = git(["diff", "--no-color", "--no-index", "--", "/dev/null", f])
        diff += d
    if new_files:
        stat += "\nYeni (izlenmeyen) dosyalar:\n" + "\n".join(f"  + {f}" for f in new_files)
    _, porcelain = git(["status", "--porcelain", *specs])
    diff = _drop_binary_blocks(diff)
    _, names = git(["diff", ref, "--name-only", *specs])
    files = len(set(n for n in names.splitlines() if n.strip()) | set(new_files))
    return {"diff": diff, "stat": stat.strip(), "porcelain": porcelain, "files": files}


def diff_for_prompt(d: dict) -> str:
    lines = d["diff"].splitlines()
    if not lines:
        return "(diff boş — çalışma ağacında değişiklik yok)"
    if len(lines) <= DIFF_MAX_LINES:
        return d["diff"]
    return (f"git diff --stat:\n{d['stat']}\n\n" + "\n".join(lines[:DIFF_MAX_LINES]) +
            f"\n\n[... KIRPILDI: toplam {len(lines)} satır, ilk {DIFF_MAX_LINES} satır gösterildi. "
            "Gerekirse ilgili dosyayı Read ile oku.]")


def diff_hash(d: dict) -> str:
    return hashlib.sha256((d["diff"] + "\n--\n" + d["porcelain"]).encode("utf-8")).hexdigest()


def run_tests(models: dict, st: dict) -> str:
    cmd = load_project().get("test_command") or models.get("test_command")
    if not cmd:
        return "(test_command tanımlı değil — Gemini'nin raporundaki test sonucuna bak)"
    if st.get("dry_run"):
        return f"(dry-run: test çalıştırılmadı: {cmd})"
    try:
        env = dict(os.environ, **{k: str(v) for k, v in load_project()["agent_env"].items()})
        r = subprocess.run(cmd, cwd=ROOT, shell=isinstance(cmd, str), capture_output=True, env=env,
                           encoding="utf-8", errors="replace", timeout=900)
        tail = "\n".join((r.stdout + "\n" + r.stderr).strip().splitlines()[-40:])
        return f"komut: {cmd}\nçıkış kodu: {r.returncode}\n{tail}"
    except subprocess.TimeoutExpired:
        return f"komut: {cmd}\nZAMAN AŞIMI (900 sn)"


# ----------------------------------------------------------------------------- imza

SIG_RE = re.compile(r"<!--\s*BRIDGE_SIGNATURE\b(.*?)-->", re.S)


def parse_signatures(text: str) -> list[dict]:
    out = []
    for m in SIG_RE.finditer(text):
        fields = {}
        for line in m.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                fields[k.strip().upper()] = v.strip()
        fields["_start"], fields["_end"] = m.start(), m.end()
        out.append(fields)
    return out


def find_signature(turn_id: str, agent: str | None = None) -> dict | None:
    text = read_text(F_MEMORY)
    hits = [s for s in parse_signatures(text)
            if s.get("TURN_ID") == turn_id and (agent is None or s.get("AGENT", "").upper() == agent)]
    return hits[-1] if hits else None


def entry_for(sig: dict) -> str:
    """İmzanın ait olduğu kaydın metni (önceki imzanın bitişinden bu imzanın sonuna)."""
    text = read_text(F_MEMORY)
    prev_end = 0
    for s in parse_signatures(text):
        if s["_end"] <= sig["_start"]:
            prev_end = s["_end"]
    return text[prev_end:sig["_end"]].strip()


def make_signature(agent: str, rnd: int, turn_id: str, status: str, summary: str) -> str:
    summary = " ".join((summary or "").split())[:300]
    return (f"<!-- BRIDGE_SIGNATURE\nAGENT: {agent}\nROUND: {rnd}\nTURN_ID: {turn_id}\n"
            f"STATUS: {status}\nSUMMARY: {summary}\n-->")


class SigWatcher:
    """Beklenen imza görülünce dosya boyutu/mtime `stable` sn değişmeden kalırsa imzayı döndürür."""

    def __init__(self, turn_id: str, stable: float):
        self.turn_id, self.stable = turn_id, stable
        self.stamp, self.since = None, 0.0

    def __call__(self):
        sig = find_signature(self.turn_id)
        if not sig:
            self.stamp = None
            return None
        s = F_MEMORY.stat()
        stamp = (s.st_size, s.st_mtime_ns)
        if stamp != self.stamp:
            self.stamp, self.since = stamp, time.time()
            return None
        return sig if time.time() - self.since >= self.stable else None


class FileSigWatcher:
    """Hedef .response.md dosyasında beklenen TURN_ID imzası stabil kalınca imzayı döndürür."""

    def __init__(self, path: Path, turn_id: str, stable: float):
        self.path, self.turn_id, self.stable = path, turn_id, stable
        self.stamp, self.since = None, 0.0

    def __call__(self):
        if not self.path.is_file():
            self.stamp = None
            return None
        sigs = [s for s in parse_signatures(read_text(self.path)) if s.get("TURN_ID") == self.turn_id]
        if not sigs:
            self.stamp = None
            return None
        s = self.path.stat()
        stamp = (s.st_size, s.st_mtime_ns)
        if stamp != self.stamp:
            self.stamp, self.since = stamp, time.time()
            return None
        return sigs[-1] if time.time() - self.since >= self.stable else None


# ----------------------------------------------------------------------------- süreç

def kill_tree(pid: int | None) -> None:
    if not pid:
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    if IS_WIN:
        r = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True,
                           encoding="utf-8", errors="replace")
        return str(pid) in r.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def run_child(st: dict, models: dict, cmd: list[str], *, agent: str, turn_id: str,
              stdin_text: str | None = None, timeout: float, watcher: SigWatcher | None = None,
              extra_env: dict | None = None, log_name: str | None = None) -> dict:
    """Alt süreci yeni süreç grubunda başlatır; PID'i state'e yazar; 2 sn'de bir STOP, zaman
    aşımı ve (verildiyse) imzayı yoklar. Döner: rc, stdout, stderr, reason, sig, pid, started."""
    LOGS.mkdir(parents=True, exist_ok=True)
    name = log_name or turn_id
    out_p, err_p = LOGS / f"{name}.out.txt", LOGS / f"{name}.err.txt"
    started = time.time()
    env = dict(os.environ, PYTHONUTF8="1", **(extra_env or {}))
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if IS_WIN else 0
    poll = float(models.get("poll_interval_sec", 2))
    reason, sig = None, None
    with open(out_p, "wb") as fo, open(err_p, "wb") as fe:
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=fo, stderr=fe, env=env, creationflags=flags,
                                stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL)
        st["active_pid"], st["active_agent"] = proc.pid, agent
        save_state(st)
        log(f"{agent} başladı (PID {proc.pid}, tur kodu {turn_id}).")
        if stdin_text is not None:
            try:
                proc.stdin.write(stdin_text.encode("utf-8"))
                proc.stdin.close()
            except OSError:
                pass
        t0 = time.time()
        try:
            while True:
                rc = proc.poll()
                if F_STOP.exists():
                    kill_tree(proc.pid)
                    reason = "stopped"
                    break
                if watcher is not None:
                    sig = watcher()
                    if sig:
                        grace = float(models.get("gemini_exit_grace_sec", 5))
                        if agent == "CLAUDE_EXEC":
                            grace = max(grace, 15.0)
                        try:
                            proc.wait(timeout=grace)
                        except subprocess.TimeoutExpired:
                            log(f"{agent} imzadan sonra {grace:.0f} sn içinde kapanmadı (#318) — taskkill.")
                            kill_tree(proc.pid)
                        reason = "signature"
                        break
                    if rc is not None:
                        sig = find_signature(turn_id)  # kapanmadan hemen önce yazmış olabilir
                        reason = "signature" if sig else "exit"
                        break
                elif rc is not None:
                    reason = "exit"
                    break
                if time.time() - t0 > timeout:
                    kill_tree(proc.pid)
                    reason = "timeout"
                    break
                time.sleep(poll)
        except KeyboardInterrupt:
            kill_tree(proc.pid)
            F_STOP.touch()
            reason = "stopped"
        finally:
            if proc.poll() is None:
                kill_tree(proc.pid)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
    st["active_pid"], st["active_agent"] = None, None
    save_state(st)
    return {"rc": proc.returncode, "stdout": read_text(out_p), "stderr": read_text(err_p),
            "reason": reason, "sig": sig, "out_path": out_p, "err_path": err_p,
            "pid": proc.pid, "started": started}


def kill_orphans(root_pid: int, since: float) -> list[str]:
    """agy kapandıktan sonra geride kalan torunları (arka plan betiği, tarayıcı…) kapatır.
    Windows'ta yetim sürecin ParentProcessId'si ölü ebeveyni göstermeye devam eder; bu yüzden
    tek bir anlık görüntüden root_pid'in tüm soyu (ve `since` sonrası başlayanlar) bulunur."""
    if not IS_WIN or not root_pid:
        return []
    ps = ("Get-CimInstance Win32_Process | ForEach-Object { '{0}|{1}|{2}|{3}' -f $_.ProcessId, "
          "$_.ParentProcessId, $_.CreationDate.ToUniversalTime().ToString('o'), $_.Name }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return []
    procs = {}
    for line in r.stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) != 4 or not parts[0].isdigit():
            continue
        try:
            created = dt.datetime.fromisoformat(parts[2].replace("Z", "+00:00")).timestamp()
        except ValueError:
            created = 0
        procs[int(parts[0])] = (int(parts[1]) if parts[1].isdigit() else 0, created, parts[3])
    kids, frontier = [], [root_pid]
    while frontier:
        parent = frontier.pop()
        for pid, (ppid, created, name) in procs.items():
            if ppid == parent and created >= since - 1 and pid not in (os.getpid(), root_pid) \
                    and all(pid != k[0] for k in kids):
                kids.append((pid, name))
                frontier.append(pid)
    for pid, _ in kids:
        kill_tree(pid)
    if kids:
        log(f"Geride kalan {len(kids)} süreç kapatıldı: {', '.join(f'{n}({p})' for p, n in kids)[:300]}")
    return [n for _, n in kids]


def check_stop(st: dict) -> None:
    if F_STOP.exists():
        raise Stopped()


# ----------------------------------------------------------------------------- Claude

def claude_command(st: dict, models: dict, phase: str) -> tuple[list[str], str | None, dict]:
    eff = resolve(st, models)
    key = "plan" if phase == "plan" else "review"
    model, effort = eff[f"claude_{key}_model"], eff[f"claude_{key}_effort"]
    cfg = models["claude"]
    if match_any(model, cfg.get("paid_credit_models")) and not st.get("allow_paid_credits"):
        raise BridgeError(f"'{model}' ek kullanım kredisi yakabilir; engellendi. "
                          "Bilerek kullanmak için --allow-paid-credits ver.")
    if not match_any(model, cfg.get("allowed_models")) and not match_any(model, cfg.get("paid_credit_models")):
        raise BridgeError(f"Claude modeli izinli listede değil: {model} (models.json claude.allowed_models)")
    exe = find_claude(models) or ("claude" if st.get("dry_run") else None)
    if not exe:
        raise BridgeError("claude CLI bulunamadı. CLAUDE_CLI_PATH ya da models.json claude_cli_path ayarla.")
    # stream-json: popup'taki canlı izleme logs/<tur>.out.txt'yi satır satır okur; sonuç son "result" satırında
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--model", model]
    if effort:
        if effort not in EFFORTS:
            raise BridgeError(f"Geçersiz Claude effort: {effort} ({', '.join(EFFORTS)})")
        if match_any(model, cfg.get("no_effort_models")):
            note = f"Claude {model} --effort desteklemiyor; '{effort}' bayrağı düşürüldü."
            log(note)
            st["effort_notes"] = (st["effort_notes"] + [note])[-5:]
        else:
            cmd += ["--effort", effort]
    level = st["level"]
    tools = "Read,Grep,Glob" if phase == "plan" or level in (2, 3) else ""
    cmd += ["--tools", tools]
    if tools:
        cmd += ["--allowedTools", tools]
    cmd += ["--disallowedTools", "Bash,Edit,Write,NotebookEdit,WebFetch,WebSearch",
            "--permission-mode", "dontAsk", "--strict-mcp-config", "--disable-slash-commands"]
    budget = (cfg.get("max_budget_usd") or {}).get("plan" if phase == "plan" else f"level{level}")
    if budget is not None:
        cmd += ["--max-budget-usd", str(budget)]
    new_sid = None
    if st["mode"] == "persistent":
        if st.get("claude_session_id"):
            cmd += ["--resume", st["claude_session_id"]]
        else:
            new_sid = str(uuid.uuid4())
            cmd += ["--session-id", new_sid]
    else:
        cmd += ["--no-session-persistence"]
    return cmd, new_sid, {"model": model, "effort": effort, "tools": tools, "budget": budget}


def call_claude(st: dict, models: dict, phase: str, prompt: str, turn_id: str) -> str:
    check_stop(st)
    refresh_config(st)
    cmd, new_sid, info = claude_command(st, models, phase)
    LOGS.mkdir(parents=True, exist_ok=True)
    write_text(LOGS / f"{turn_id}.prompt.md", prompt)
    log(f"Claude ({phase}) komutu: {cmdline(cmd)}  < stdin: logs/{turn_id}.prompt.md ({len(prompt)} karakter)")
    set_status(st, "PLANNING" if phase == "plan" else "RUNNING_CLAUDE",
               f"Claude {info['model']}/{info['effort'] or '-'} · araçlar: {info['tools'] or 'yok'}")
    if st.get("dry_run"):
        text = dry_claude(st, phase, turn_id)
        if new_sid:
            st["claude_session_id"] = new_sid
        return text
    res = run_child(st, models, cmd, agent="CLAUDE", turn_id=turn_id, stdin_text=prompt,
                    timeout=float(models.get("claude_timeout_sec", 1200)))
    if res["reason"] == "stopped":
        raise Stopped()
    if res["reason"] == "timeout":
        raise BridgeError(f"Claude zaman aşımı ({models.get('claude_timeout_sec')} sn). Log: {res['err_path']}")
    data = None
    for line in res["stdout"].splitlines():  # stream-json: sonucu taşıyan son "result" satırı
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            data = obj
    if not isinstance(data, dict):
        raise BridgeError(f"Claude JSON çıktısı okunamadı (rc={res['rc']}). Log: {res['out_path']} / {res['err_path']}")
    cost = float(data.get("total_cost_usd") or 0)
    st["total_cost_usd"] = round(st["total_cost_usd"] + cost, 4)
    st["_last_cost"] = cost
    if data.get("is_error") or data.get("subtype") != "success":
        sub = data.get("subtype")
        hint = " Bütçe aşıldı: models.json → claude.max_budget_usd değerini artır ya da null yap." \
            if "budget" in str(sub) else ""
        raise BridgeError(f"Claude hata döndü: {sub}: {str(data.get('result'))[:300]}.{hint}")
    if new_sid:
        st["claude_session_id"] = data.get("session_id") or new_sid
    log(f"Claude bitti · maliyet ${cost:.4f} · toplam ${st['total_cost_usd']:.4f}")
    return data.get("result") or ""


def phase_provider(st: dict, eff: dict, phase: str) -> str:
    if phase == "plan":
        if st.get("planner") == "gemini" or (eff.get("claude_plan_model") or "").startswith("gemini"):
            return "gemini"
        return "claude"
    if st.get("reviewer") == "gemini" or (eff.get("claude_review_model") or "").startswith("gemini"):
        return "gemini"
    return "claude"


def resolve_gemini_slug(model: str | None, effort: str | None, models: dict) -> tuple[str | None, str | None, bool]:
    """Aile adı + efor veya mevcut slug'ı known_models ile eşleştirir."""
    gcfg = models.get("gemini") or {}
    known = gcfg.get("known_models") or []
    suffix = bool(re.search(r"-(low|medium|high|xhigh|max)$", model or ""))
    if model and suffix and effort:
        base = re.sub(r"-(low|medium|high|xhigh|max)$", "", model)
        if f"{base}-{effort}" in known:
            model = f"{base}-{effort}"
    elif model and not suffix and effort and f"{model}-{effort}" in known:
        model = f"{model}-{effort}"
        log(f"Gemini effort slug'a gömüldü → {model}")
        suffix = True
    return model, effort, suffix


def _agy_stream_text(stdout: str) -> str:
    parts = []
    for line in stdout.splitlines():
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        su = obj.get("step_update") or {}
        if su.get("step_type") == "agent_response" and su.get("text_delta"):
            parts.append(su["text_delta"])
    return "".join(parts).strip()


def call_gemini_phase(st: dict, models: dict, phase: str, prompt: str, turn_id: str) -> str:
    """Plan veya kontrol aşamasını `agy` üzerinden Gemini ile çalıştırır (.response.md çıktısı)."""
    check_stop(st)
    refresh_config(st)
    eff = resolve(st, models)
    key = "plan" if phase == "plan" else "review"
    model, effort, has_suffix = resolve_gemini_slug(eff[f"claude_{key}_model"], eff[f"claude_{key}_effort"], models)
    gcfg = models["gemini"]
    exe = find_agy(models) or ("agy" if st.get("dry_run") else None)
    if not exe:
        raise BridgeError("agy CLI bulunamadı. Kur ve `discover` çalıştır ya da plan/kontrol için Claude seç.")
    LOGS.mkdir(parents=True, exist_ok=True)
    resp_rel = f".bridge/logs/{turn_id}.response.md"
    resp_path = LOGS / f"{turn_id}.response.md"
    full_prompt = (
        prompt
        + f"\n\nÖNEMLİ ÇIKTI KURALI (agy CLI):\n"
          f"Yukarıdaki istenen bölümlerin TAMAMINI (`=== ... ===` başlıkları ve `=== İMZA ===` bloğu dahil, eksiksiz) "
          f"`write_file` aracıyla `{resp_rel}` dosyasına yaz.\n"
          f"Proje dosyalarını DEĞİŞTİRME; `.bridge/` altında yalnızca `{resp_rel}` dosyasına yaz ve bitir.\n"
    )
    write_text(LOGS / f"{turn_id}.prompt.md", full_prompt)
    conv = st.get("gemini_plan_conv_id") if st["mode"] == "persistent" else None
    pointer = (f"AI Bridge ({phase}): .bridge/logs/{turn_id}.prompt.md dosyasini oku, "
               f"salt-okunur incele ve ciktini {resp_rel} dosyasina yaz.")
    cmd = [exe, "-p", pointer, "--output-format", "stream-json"]
    if conv:
        cmd += ["--conversation", conv]
    if model:
        cmd += ["--model", model]
    if effort:
        if effort not in EFFORTS:
            raise BridgeError(f"Geçersiz Gemini effort: {effort}")
        if has_suffix and gcfg.get("effort_in_slug", True):
            log(f"Gemini {model}: effort slug'da sabit; --effort {effort} düşürüldü.")
        elif not gcfg.get("supports_effort", True) or match_any(model or "", gcfg.get("no_effort_models")):
            log(f"Gemini {model} --effort desteklemiyor; '{effort}' düşürüldü.")
        else:
            cmd += ["--effort", effort]
    cmd += list(gcfg.get("extra_args") or [])
    if gcfg.get("print_timeout") and "--print-timeout" not in cmd:
        cmd += ["--print-timeout", f"{max(30, int(models.get('gemini_timeout_sec', 600)) - 15)}s"]
    if gcfg.get("session_settings", True) and "--settings" not in cmd:
        write_agy_session()
        cmd += ["--settings", str(F_AGY_SESSION)]

    log(f"Gemini ({phase}) komutu: {cmdline(cmd)}")
    set_status(st, "PLANNING" if phase == "plan" else "RUNNING_CLAUDE",
               f"Gemini {model}/{effort or '-'} ({'plan' if phase == 'plan' else 'kontrol'})")
    if st.get("dry_run"):
        text = dry_claude(st, phase, turn_id)
        tag = f"GEMINI_{phase.upper()}"
        return text.replace("AGENT: CLAUDE", f"AGENT: {tag}")

    agent_name = f"GEMINI_{phase.upper()}"
    watcher = FileSigWatcher(resp_path, turn_id, float(models.get("signature_stable_sec", 2)))
    res = run_child(st, models, cmd, agent=agent_name, turn_id=turn_id,
                    timeout=float(models.get("gemini_timeout_sec", 600)),
                    watcher=watcher, extra_env=gemini_env())
    kill_orphans(res["pid"], res["started"])
    protect_restore()
    cid = agy_conversation_id(res["stdout"])
    if cid:
        st["gemini_plan_conv_id"] = cid
    if res["reason"] == "stopped":
        raise Stopped()
    if res["reason"] == "timeout":
        raise BridgeError(f"Gemini ({phase}) zaman aşımı ({models.get('gemini_timeout_sec')} sn). Log: {res['err_path']}")
    text = read_text(resp_path) or _agy_stream_text(res["stdout"])
    if not text.strip():
        raise BridgeError(f"Gemini ({phase}) çıktısı okunamadı (rc={res['rc']}). Log: {res['out_path']} / {res['err_path']}")
    return text


def call_phase_model(st: dict, models: dict, phase: str, prompt: str, turn_id: str) -> tuple[str, str]:
    eff = resolve(st, models)
    prov = phase_provider(st, eff, phase)
    if prov == "gemini":
        return prov, call_gemini_phase(st, models, phase, prompt, turn_id)
    return prov, call_claude(st, models, phase, prompt, turn_id)


def section(text: str, name: str, nxt: tuple[str, ...]) -> str:
    m = re.search(rf"===\s*{name}\s*===(.*?)(?:{'|'.join(rf'===\s*{n}\s*===' for n in nxt)}|<!--\s*BRIDGE_SIGNATURE|\Z)",
                  text, re.S)
    return m.group(1).strip() if m else ""


def claude_sig(text: str, rnd: int, turn_id: str, allowed: tuple[str, ...], default_summary: str) -> tuple[str, str]:
    sigs = parse_signatures(text)
    status = sigs[-1].get("STATUS", "").upper() if sigs else ""
    summary = sigs[-1].get("SUMMARY", "") if sigs else ""
    if not status and len(allowed) == 1:
        log(f"Uyarı: Claude imza atmadı; orkestratör {allowed[0]} imzasını kendisi ekliyor.")
        status = allowed[0]
    if status not in allowed:
        raise BridgeError(f"Claude geçerli imza/STATUS döndürmedi (gelen: '{status or 'yok'}', "
                          f"izinli: {', '.join(allowed)}). Ham çıktı: .bridge/logs/{turn_id}.out.txt")
    return status, summary or default_summary


# ----------------------------------------------------------------------------- promptlar

SIG_TEMPLATE = """<!-- BRIDGE_SIGNATURE
AGENT: {agent}
ROUND: {rnd}
TURN_ID: {tid}
STATUS: {status}
SUMMARY: <tek satır özet>
-->"""


def plan_prompt(st: dict, tid: str, note: str | None, planner: str = "claude") -> str:
    agent_tag = "GEMINI_PLAN" if planner == "gemini" else "CLAUDE"
    plan_who = "Gemini" if planner == "gemini" else "Claude"
    exec_who = "Claude" if st.get("executor") == "claude" else "Gemini (Google Antigravity)"
    ask_block = (ASK_ON + "\nSoru sorman gerekiyorsa üç bölüm yerine YALNIZCA şunu yaz:\n=== SORULAR ===\n1. ...\n"
                 "=== İMZA ===\n" + SIG_TEMPLATE.format(agent=agent_tag, rnd=0, tid=tid, status="QUESTION_FOR_USER")
                 ) if st.get("ask_user") else ASK_OFF
    fmt = f"""Çıktın SADECE şu üç bölümden oluşsun; başlıklar birebir, bu sırayla:

=== KISA_OZET ===
3–6 madde: kullanıcının onay vereceği en önemli noktalar (ne değişecek, riskler, dokunulacak ana dosyalar).

=== PLAN ===
{exec_who} için ayrıntılı, adım adım teknik plan (Markdown): dokunulacak dosyalar, yapılacak değişiklikler,
kabul ölçütleri, çalıştırılacak testler. Projenin uyulması zorunlu kurallarını (CLAUDE.md, .claude/rules)
plana açıkça yaz — uygulayıcı bunları kendiliğinden bilmez. Olmazsa olmaz maddelerin satır başına `[KRİTİK]` yaz.

=== İMZA ===
{SIG_TEMPLATE.format(agent=agent_tag, rnd=0, tid=tid, status="PLAN_READY")}

DOĞRULAMA: {VERIFY_RULE} Planın doğrulama adımlarını buna göre yaz.
{SHORT_PLAN_RULE if st.get("plan_mode") == "kisa" else ""}
{chr(10).join(load_project().get("plan_notes") or [])}
{ask_block}
"""
    answer = st.pop("user_answer", None)
    answer_txt = f"\nKULLANICININ SORULARINA YANITI:\n{answer}\n" if answer else ""
    if note and st["mode"] == "persistent" and (
            (planner == "claude" and st.get("claude_session_id"))
            or (planner == "gemini" and st.get("gemini_plan_conv_id"))):
        return (f"Kullanıcı planda revizyon istedi.\nREVİZYON NOTU: {note}\n{answer_txt}\n"
                f"Planı bu nota göre güncelle. PLAN bölümü farkı değil, planın TAM halini içersin.\n"
                f"Yeni tur kodu: {tid}\n\n{fmt}")
    read_tools = "read_file/grep_search/find_by_name" if planner == "gemini" else "Read/Grep/Glob"
    head = (f"Sen AI Bridge'in PLANLAYICI ajanısın ({plan_who}). Uygulayıcı ajan {exec_who} bu "
            "planı uygulayacak; sen kod YAZMAZ, proje dosyası DEĞİŞTİRMEZSİN.\n"
            f"Depo kökü: {ROOT}\nYalnızca {read_tools} ile salt-okunur inceleme yapabilirsin. Token tasarrufu için "
            "yalnızca planı doğru kurmaya yetecek kadar dosya oku.\n\n"
            f"GÖREV:\n{st['task']}\n")
    head += images_block(st, "ilgili araçla HER BİRİNİ AÇ ve incele; planı bunlara göre kur (kullanıcı "
                             "ekran görüntüsü/tasarım eklediyse hatanın ya da istenen görünümün kaynağı odur)")
    head += answer_txt
    if note:
        head += (f"\nMEVCUT PLAN (kullanıcı revizyon istedi):\n{read_text(F_PLAN)}\n\n"
                 f"REVİZYON NOTU: {note}\nPlanı bu nota göre güncelle; PLAN bölümü tam plan olsun.\n")
    return head + "\n" + fmt


def images_block(st: dict, how: str) -> str:
    imgs = st.get("images") or []
    if not imgs:
        return ""
    return ("\nKULLANICININ EKLEDİĞİ GÖRSELLER (" + how + "):\n" +
            "\n".join(f"- {ROOT / p}" for p in imgs) + "\n")


def critical_lines() -> str:
    lines = [ln.strip() for ln in read_text(F_PLAN).splitlines() if "[KRİTİK]" in ln]
    return "\n".join(lines) or "(planda [KRİTİK] madde yok)"


def review_prompt(st: dict, models: dict, tid: str, gemini_entry: str, d: dict | None, tests: str | None,
                  reviewer: str = "claude") -> str:
    level, rnd = st["level"], st["current_round"]
    agent_tag = "GEMINI_REVIEW" if reviewer == "gemini" else "CLAUDE"
    rev_who = "Gemini" if reviewer == "gemini" else "Claude"
    exec_who = "Claude (uygulayıcı)" if st.get("executor") == "claude" else "Gemini"
    allowed = REVIEW_STATUSES[level] + (("QUESTION_FOR_USER",) if st.get("ask_user") else ())
    persistent = st["mode"] == "persistent" and (
        (reviewer == "claude" and st.get("claude_session_id"))
        or (reviewer == "gemini" and st.get("gemini_plan_conv_id"))
    )
    p = [f"Sen AI Bridge'in KONTROL ajanısın ({rev_who}). Kod yazmaz, proje dosyası değiştirmezsin.",
         f"Tur {rnd}/{st['max_rounds']} · Kademe {level}: {LEVEL_DESC[level]}.", ""]
    if level == 1:
        p.append(f"Hiç aracın yok; dosya okuyamazsın. Aşağıdaki plan özeti ve {exec_who} raporuna göre karar ver: "
                 f"eksik/şüpheli nokta varsa {exec_who}'a net, numaralı sorular sor (QUESTION_FOR_GEMINI); "
                 "yoksa APPROVED. FIX_REQUIRED kullanma.")
    elif level == 2:
        p.append("Yalnızca salt-okunur okuma araçlarını kullanabilirsin. SADECE [KRİTİK] maddeleri diff üzerinden kontrol et; "
                 "gerekirse ilgili dosyayı oku. Kritik bir eksik/hata varsa numaralı düzeltme listesiyle "
                 "FIX_REQUIRED; yalnızca açıklama gerekiyorsa QUESTION_FOR_GEMINI; hepsi tamamsa APPROVED. "
                 "Kritik olmayan üslup konularını yazma.")
    else:
        p.append("Yalnızca salt-okunur okuma araçlarını kullanabilirsin. Diff'i plana karşı tam denetle: hatalar, plana "
                 "aykırılıklar, eksik testler, proje kurallarına aykırılıklar. Sorun varsa madde madde "
                 "FIX_REQUIRED (dosya:satır — ne yanlış — ne yapılmalı); yoksa APPROVED.")
    p.append("")
    if persistent:
        p.append("Plan bu oturumda zaten var (.bridge/PLAN.md).")
    elif level == 3:
        p += ["PLAN (.bridge/PLAN.md):", read_text(F_PLAN)]
    else:
        p += ["PLAN KISA ÖZETİ:", "\n".join(st.get("plan_summary") or []) or "(yok)", "",
              "[KRİTİK] MADDELER:", critical_lines()]
    if level in (2, 3) and st.get("images"):
        p.append(images_block(st, "görünümle ilgiliyse inceleyip sonuçla karşılaştır"))
    p += ["", f"{exec_who.upper()} RAPORU:", gemini_entry[-6000:]]
    if d is not None:
        p += ["", "DEĞİŞİKLİK İSTATİSTİĞİ:", d["stat"] or "(yok)", "", "FİLTRELENMİŞ GIT DIFF:", diff_for_prompt(d)]
    if tests is not None:
        p += ["", "TEST ÖZETİ:", tests]
    p += ["", "Çıktın SADECE şu iki bölüm olsun:", "", "=== RAPOR ===",
          "(FIX_REQUIRED: numaralı düzeltme listesi · QUESTION_FOR_GEMINI: numaralı sorular · APPROVED: 1–2 cümle gerekçe)",
          "", "=== İMZA ===",
          SIG_TEMPLATE.format(agent=agent_tag, rnd=rnd, tid=tid, status=" | ".join(allowed)),
          "", "STATUS satırına izinli değerlerden yalnızca BİRİNİ yaz. SUMMARY'de ana sorunu adlandır.",
          "", (ASK_ON + " (Kontrolde örn. merge/yayın öncesi kullanıcı kararı gereken bir risk.)")
          if st.get("ask_user") else ASK_OFF]
    if st.get("user_answer"):
        p += ["", "KULLANICININ ÖNCEKİ SORUNA YANITI:", st.pop("user_answer")]
    return "\n".join(p)


def gemini_prompt(st: dict, models: dict, tid: str) -> str:
    eff = resolve(st, models)
    rnd = st["current_round"]
    persistent = st["mode"] == "persistent"
    read = ["1. `.bridge/PLAN.md` — tamamını oku; `[KRİTİK]` maddeler zorunlu."]
    if persistent and rnd > 1 and F_ROLLING.exists():
        read.append("2. `.bridge/gemini_rolling_context.md` — önceki turlarının sıkıştırılmış özeti.")
    if st["last_claude_status"] == "FIX_REQUIRED":
        todo = "Claude'un aşağıdaki düzeltme listesini uygula:\n\n" + st["last_claude_report"]
    elif st["last_claude_status"] == "QUESTION_FOR_GEMINI":
        todo = ("Claude'un aşağıdaki sorularını yanıtla (yanıtları MEMORY.md kaydına yaz); "
                "gerekiyorsa kodu da düzelt:\n\n" + st["last_claude_report"])
    else:
        todo = "Planı uygula."
    note = st.pop("gemini_note", None)
    if note:
        todo += f"\n\n**Kullanıcı notu (öncelikli):** {note}"
    if st.get("images"):
        read.append(f"{len(read) + 1}. Kullanıcının eklediği görseller (read_file ile açabilirsin): " +
                    ", ".join(f"`{p}`" for p in st["images"]))
    files = "`MEMORY.md`" + (" ve `gemini_rolling_context.md`" if persistent else "")
    finish = []
    if persistent:
        finish.append("1. `.bridge/gemini_rolling_context.md` dosyasını 15–20 satırlık güncel teknik özetle BAŞTAN "
                      "yaz (ne yapıldı, hangi dosyalar, açık konular, Claude'un istekleri).")
    finish.append(f"{len(finish) + 1}. `.bridge/MEMORY.md` dosyasının SONUNA aşağıdaki kaydı ekle (önceki içeriği "
                  "değiştirme). İmza bloğu dosyadaki son şey olmalı; TURN_ID birebir aynı kalmalı.")
    is_claude = (st.get("executor") == "claude")
    exec_name = "Claude" if is_claude else "Gemini"
    exec_agent = "CLAUDE_EXEC" if is_claude else "GEMINI"
    exec_model = eff["claude_exec_model"] if is_claude else eff["gemini_model"]
    exec_effort = eff["claude_exec_effort"] if is_claude else eff["gemini_effort"]
    return f"""# AI Bridge — {exec_name} görevi ({tid})

Sen AI Bridge'in UYGULAYICI ajanısın ({exec_name}). Planlayıcı ve kontrolcü ajan Claude.
Bu tur bitince kapan; dosya izleme, bekleme ya da döngü yapma.

- Görev: {st['task']}
- Tur: {rnd}/{st['max_rounds']} · Kademe {st['level']} · Mod {st['mode']}
- Önerilen model: {exec_model} (effort {exec_effort or '-'})
- Depo kökü: {ROOT}

## Önce oku
{chr(10).join(read)}

## Bu turda yapacağın
{todo}

## Kurallar
- `.bridge/` altında yalnızca {files} dosyalarına yaz; diğerlerine dokunma.
- Bu bilgisayarda (yerelde) tam yetkilisin: dosya düzenleme, test, yerel sunucu, dal açma, yerel
  commit serbest. `git pull` yalnızca `--ff-only` ile.
- **Merge / push / rebase YASAK** — bunları Claude yapar. Uzak sunucuya bağlanma (ssh/scp), deploy YASAK.
- **Canlı sistemlere yalnızca OKUMA** isteği gönder (HTTP GET, SELECT/SHOW, salt-okunur komutlar).
  POST/PUT/PATCH/DELETE, veri değiştiren komut ya da betik YASAK.
- Kimlik bilgisi dosyalarını ({', '.join(load_project()['secret_files'])}) okuma, içeriğini yazma.
- Bir komut "[AI Bridge guard]" ile reddedilirse etrafından dolaşmaya çalışma; nedenini raporda yaz.
- Planın dışına çıkma; belirsizlik varsa raporda yaz.{chr(10) + '- Plan bilerek KISA tutuldu: yalnızca plandaki adımları yap, fazlasını (ek kontrol, iyileştirme) yapma.' if st.get('plan_mode') == 'kisa' else ''}
- Yalnızca planda istenen doğrulamayı yap (plan bir şey demiyorsa: doğrudan ilgili testi bir kez); fazladan doğrulama/iyileştirme yapma. Sonucu raporda yaz.
- {GEMINI_ASK if st.get('ask_user') else ASK_OFF}
- **Test/kontrol betiklerini (tarayıcı kontrolü dahil) ARKA PLANDA başlatma**: ön planda çalıştır ve
  sonucunu bekle. Arka planda yalnızca yerel sunucu (runserver vb.) çalışabilir. Bir kontrol çok uzun
  sürecekse atla ve raporda yaz. **İmza atmadan turu bitirme** — sonuç beklerken boşta kalma.
{''.join(chr(10) + '- ' + n for n in load_project()['gemini_notes'])}

## Bitirirken (zorunlu, sırayla)
{chr(10).join(finish)}

```text
## R{rnd} · {exec_agent} · WORK_DONE
- Değişen dosyalar: <liste>
- Testler: <komut ve sonuç ya da "çalıştırılmadı: neden">
- Notlar / Claude'a yanıtlar: <kısa>

{SIG_TEMPLATE.format(agent=exec_agent, rnd=rnd, tid=tid, status="WORK_DONE" + (" | QUESTION_FOR_USER" if st.get("ask_user") else ""))}
```
"""


# ----------------------------------------------------------------------------- dry-run sahteleri

def dry_claude(st: dict, phase: str, tid: str) -> str:
    rnd = st["current_round"]
    if phase == "plan" and st.get("ask_user") and os.environ.get("BRIDGE_DRY_PLAN", "").startswith("QUESTION") \
            and not st.get("_dry_plan_asked"):
        st["_dry_plan_asked"] = True
        return ("=== SORULAR ===\n1. (dry-run) Hangi sayfa genişliği hedefleniyor?\n\n=== İMZA ===\n" +
                make_signature("CLAUDE", 0, tid, "QUESTION_FOR_USER", "Hedef genişlik belirsiz"))
    if phase == "plan":
        return ("=== KISA_OZET ===\n- (dry-run) örnek değişiklik\n- (dry-run) risk yok\n- (dry-run) test: yok\n\n"
                "=== PLAN ===\n# Dry-run planı\n1. [KRİTİK] dryrun.txt dosyasına satır ekle\n2. Rapor yaz\n\n"
                "=== İMZA ===\n" + make_signature("CLAUDE", 0, tid, "PLAN_READY", "Dry-run planı hazır"))
    script = [x for x in os.environ.get("BRIDGE_DRY_CLAUDE", "APPROVED:Dry-run onay").split(";") if x.strip()]
    item = script[min(st["review_count"] - 1, len(script) - 1)]
    status, _, summary = item.partition(":")
    status = status.strip().upper()
    if status not in REVIEW_STATUSES[st["level"]] and not (status == "QUESTION_FOR_USER" and st.get("ask_user")):
        status = REVIEW_STATUSES[st["level"]][0]
    return (f"=== RAPOR ===\n1. (dry-run) {summary.strip()}\n\n=== İMZA ===\n" +
            make_signature("CLAUDE", rnd, tid, status, summary.strip() or "dry-run"))


def fake_gemini(args) -> int:
    """Gizli alt komut: dry-run'da agy yerine çalışır (gerçek yoklama/taskkill yolunu sınar).
    Davranışlar: change · same · hang (imza + takılma) · nosign (takılma) · exit (imzasız kapanma)."""
    print(json.dumps({"event": "init", "conversation_id": f"fake-{args.turn_id}"}), flush=True)
    print(json.dumps({"event": "step_update", "step_update": {"step_index": 1, "state": "ACTIVE",
          "step_type": "tool", "tool_name": "run_command",
          "tool_info": {"parameters": {"CommandLine": f"echo dry-run {args.behavior}"}}}}), flush=True)
    time.sleep(1)
    if args.behavior == "exit":
        return 0
    if args.behavior == "change":
        append_text(ROOT / "dryrun.txt", f"tur {args.round} {now()}\n")
    ag = getattr(args, "agent", None) or "GEMINI"
    if args.behavior == "ask":
        append_text(F_MEMORY, f"\n## R{args.round} · {ag} · QUESTION_FOR_USER\n1. (dry-run) Eski sütunu silmeli miyim?\n\n" +
                    make_signature(ag, args.round, args.turn_id, "QUESTION_FOR_USER", "Silme kararı gerekiyor") + "\n")
        return 0
    if args.behavior == "dbtouch":
        append_text(ROOT / "db.sqlite3", "gemini-degistirdi")
        args.behavior = "change"
    if args.behavior in ("change", "same", "hang"):
        entry = (f"\n## R{args.round} · {ag} · WORK_DONE\n- Değişen dosyalar: dryrun.txt\n- Testler: dry-run\n\n" +
                 make_signature(ag, args.round, args.turn_id, "WORK_DONE", f"dry-run {args.behavior}") + "\n")
        append_text(F_MEMORY, entry)
        print(f"dry-run {ag}: imza yazıldı", flush=True)
    if args.behavior in ("hang", "nosign"):
        time.sleep(3600)
    return 0


# ----------------------------------------------------------------------------- akış adımları

def plan_step(st: dict, models: dict, note: str | None = None) -> None:
    eff = resolve(st, models)
    prov = phase_provider(st, eff, "plan")
    p_agent = "GEMINI_PLAN" if prov == "gemini" else "CLAUDE"
    tid = f"R0-GEMINI-PLAN-{short_id()}" if prov == "gemini" else f"R0-CLAUDE-PLAN-{short_id()}"
    st["expected_turn_id"], st["expected_agent"] = tid, p_agent
    _, text = call_phase_model(st, models, "plan", plan_prompt(st, tid, note, planner=prov), tid)
    sigs = parse_signatures(text)
    if st.get("ask_user") and sigs and sigs[-1].get("STATUS", "").upper() == "QUESTION_FOR_USER":
        q = section(text, "SORULAR", ("İMZA",)) or SIG_RE.sub("", text).strip()
        ask_user_now(st, "GEMINI_PLAN" if prov == "gemini" else "CLAUDE_PLAN", tid, q, sigs[-1].get("SUMMARY", ""))
        return
    summary = section(text, "KISA_OZET", ("PLAN", "İMZA"))
    plan = section(text, "PLAN", ("İMZA",))
    if not plan:
        raise BridgeError(f"{prov} çıktısında '=== PLAN ===' bölümü yok. Ham çıktı: .bridge/logs/{tid}.out.txt")
    status, sig_summary = claude_sig(text, 0, tid, ("PLAN_READY",), "Plan hazır")
    bullets = [ln.strip() for ln in summary.splitlines() if ln.strip()]
    st["plan_summary"] = bullets
    crit = plan.count("[KRİTİK]")
    write_text(F_PLAN, f"# AI Bridge Planı\n\n> Görev: {st['task']}\n> Üretildi: {now()} · tur kodu {tid}"
                       f"{' · revizyon: ' + note if note else ''}\n\n## Kısa özet\n\n{summary}\n\n## Plan\n\n{plan}\n")
    append_text(F_MEMORY, f"\n## R0 · {p_agent} · PLAN_READY{' (revizyon)' if note else ''}\n"
                          f"- PLAN.md yazıldı ({len(plan.splitlines())} satır, {crit} [KRİTİK] madde).\n"
                          + (f"- Revizyon notu: {note}\n" if note else "") + "\n"
                          + make_signature(p_agent, 0, tid, status, sig_summary) + "\n")
    add_timeline(st, p_agent, "PLAN_READY", sig_summary, cost=st.pop("_last_cost", None))
    print("\n=== PLAN KISA ÖZETİ ===")
    for b in bullets:
        print(b if b.startswith(("-", "*", "•")) else f"- {b}")
    print(f"\n[KRİTİK] madde sayısı: {crit} · Tam plan: .bridge/PLAN.md")
    if st.get("auto_approve") and not note:
        st["current_round"] = 1
        st["next_action"] = "GEMINI"
        add_timeline(st, "KULLANICI", "OTOMATİK ONAY", "Plan otomatik onaylandı")
        set_status(st, "RUNNING_GEMINI", "Plan otomatik onaylandı")
        print("\n[Otomatik onay açık → uygulama adımı başlatılıyor]")
        drive(st, models)
        return
    st["next_action"] = None
    set_status(st, "WAITING_APPROVAL", "Plan hazır — onay bekliyor (approve / revise --note)")
    print("Onay: ai-bridge approve   ·   Revize: ... revise --note \"...\"")


GEMINI_ASK = (ASK_ON + " Soru gerekiyorsa işi o noktada bırak, MEMORY.md kaydına numaralı soruları yaz ve "
              "QUESTION_FOR_USER ile imzala; yanıt sana bir sonraki turda iletilir.")


GEMINI_CONTINUE_CLI = ("AI Bridge: Turun henuz bitmedi - .bridge/MEMORY.md icinde bu turun imzasi yok. "
                       "Arka planda baslattigin bir komut varsa sonucunu simdi on planda al ya da atla; kalan isi "
                       "bitir ve .bridge/NEXT_GEMINI_PROMPT.md'deki kaydi ve imzayi MEMORY.md sonuna ekle. "
                       "Imza atmadan turu bitirme.")


def agy_conversation_id(text: str) -> str | None:
    for line in text.splitlines()[:20]:
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("conversation_id"):
            return obj["conversation_id"]
    return None


def claude_exec_command(st: dict, models: dict, resume_sid: str | None = None) -> tuple[list[str], str | None, dict]:
    eff = resolve(st, models)
    model, effort = eff["claude_exec_model"], eff["claude_exec_effort"]
    cfg = models["claude"]
    if match_any(model, cfg.get("paid_credit_models")) and not st.get("allow_paid_credits"):
        raise BridgeError(f"'{model}' ek kullanım kredisi yakabilir; engellendi. "
                          "Bilerek kullanmak için --allow-paid-credits ver.")
    if not match_any(model, cfg.get("allowed_models")) and not match_any(model, cfg.get("paid_credit_models")):
        raise BridgeError(f"Claude uygulayıcı modeli izinli listede değil: {model} (models.json claude.allowed_models)")
    exe = find_claude(models) or ("claude" if st.get("dry_run") else None)
    if not exe:
        raise BridgeError("claude CLI bulunamadı. CLAUDE_CLI_PATH ya da models.json claude_cli_path ayarla.")
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--model", model]
    if effort:
        if effort not in EFFORTS:
            raise BridgeError(f"Geçersiz Claude uygulayıcı effort: {effort} ({', '.join(EFFORTS)})")
        if match_any(model, cfg.get("no_effort_models")):
            note = f"Claude (uygulayıcı) {model} --effort desteklemiyor; '{effort}' bayrağı düşürüldü."
            log(note)
            st["effort_notes"] = (st["effort_notes"] + [note])[-5:]
        else:
            cmd += ["--effort", effort]
    tools = "Read,Grep,Glob,Edit,Write,Bash"
    disallowed = "Bash(git push*),Bash(git merge*),Bash(git rebase*),Bash(ssh*),Bash(scp*)"
    cmd += ["--tools", tools, "--allowedTools", tools, "--disallowedTools", disallowed,
            "--permission-mode", "dontAsk", "--disable-slash-commands"]
    budget = (cfg.get("max_budget_usd") or {}).get("exec")
    if budget is not None:
        cmd += ["--max-budget-usd", str(budget)]
    new_sid = None
    if st["mode"] == "persistent":
        sid = resume_sid or st.get("claude_exec_session_id")
        if sid:
            cmd += ["--resume", sid]
        else:
            new_sid = str(uuid.uuid4())
            cmd += ["--session-id", new_sid]
    else:
        if resume_sid:
            cmd += ["--resume", resume_sid]
        else:
            cmd += ["--no-session-persistence"]
    return cmd, new_sid, {"model": model, "effort": effort, "tools": tools, "budget": budget}


def claude_exec_step(st: dict, models: dict) -> None:
    check_stop(st)
    refresh_config(st)
    rnd = st["current_round"]
    resume = (st.get("gemini_resume") and st.get("claude_exec_session_id")
              and st.get("expected_agent") == "CLAUDE_EXEC" and st.get("expected_turn_id"))
    if resume:
        tid = st["expected_turn_id"]
        log(f"Claude uygulayıcı aynı oturumdan sürdürülüyor ({st['claude_exec_session_id'][:8]}…, tur kodu {tid}).")
    else:
        st["gemini_count"] += 1
        tid = f"R{rnd}-CLAUDE-EXEC-{short_id()}"
        st["expected_turn_id"], st["expected_agent"] = tid, "CLAUDE_EXEC"
        st["gemini_resume"] = False
        write_text(F_NEXT, gemini_prompt(st, models, tid))
    note = st.pop("gemini_note", None) if resume else None
    auto_max = int(models.get("gemini_auto_continue", 2))
    auto = 0
    while True:
        use_resume = st.get("claude_exec_session_id") if resume else None
        prompt_text = GEMINI_POINTER_CLI if not use_resume else (
            GEMINI_CONTINUE_CLI + (f" Kullanici notu: {note}" if note else ""))
        cmd, new_sid, info = claude_exec_command(st, models, resume_sid=use_resume)
        log(f"Claude uygulayıcı komutu: {cmdline(cmd)}")
        set_status(st, "RUNNING_GEMINI",
                   f"Claude uygulayıcı {info['model']}/{info['effort'] or '-'} "
                   f"{'sürdürülüyor' if use_resume else 'çalışıyor'} · beklenen imza {tid}")
        if st.get("dry_run"):
            st["dry_gemini_calls"] = st.get("dry_gemini_calls", 0) + 1
            behaviors = [b.strip() for b in os.environ.get("BRIDGE_DRY_GEMINI", "change").split(",") if b.strip()]
            beh = behaviors[min(st["dry_gemini_calls"] - 1, len(behaviors) - 1)]
            log(f"(dry-run) claude uygulayıcı yerine sahte uygulayıcı çalışıyor, davranış: {beh}")
            cmd = [sys.executable, str(Path(__file__).resolve()), "_fake-gemini",
                   "--turn-id", tid, "--round", str(rnd), "--behavior", beh, "--agent", "CLAUDE_EXEC"]
            stdin_payload = None
        else:
            stdin_payload = prompt_text
        k = st.get("gemini_attempt", 0)
        st["gemini_attempt"] = k + 1
        watcher = SigWatcher(tid, float(models.get("signature_stable_sec", 2)))
        res = run_child(st, models, cmd, agent="CLAUDE_EXEC", turn_id=tid, log_name=f"{tid}.a{k + 1}",
                        stdin_text=stdin_payload, timeout=float(models.get("gemini_timeout_sec", 600)),
                        watcher=watcher, extra_env=gemini_env())
        kill_orphans(res["pid"], res["started"])
        protect_restore()
        # stream-json içinden maliyet ve session_id yakala
        for line in res["stdout"].splitlines():
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict) and obj.get("type") == "result":
                cost = float(obj.get("total_cost_usd") or 0)
                if cost:
                    st["total_cost_usd"] = round(st["total_cost_usd"] + cost, 4)
                    st["_last_cost"] = cost
                if obj.get("session_id"):
                    st["claude_exec_session_id"] = obj["session_id"]
        if new_sid and not st.get("claude_exec_session_id"):
            st["claude_exec_session_id"] = new_sid
        if res["reason"] == "stopped":
            st["gemini_resume"] = True
            raise Stopped()
        if res["reason"] == "signature" and res["sig"]:
            st["gemini_resume"], st["gemini_attempt"] = False, 0
            after_gemini(st, models, res["sig"])
            return
        st["next_action"] = "GEMINI"
        st["gemini_resume"] = bool(st.get("claude_exec_session_id"))
        if res["reason"] == "timeout":
            set_status(st, "TIMEOUT", f"{models.get('gemini_timeout_sec')} sn içinde imza gelmedi")
            print("Claude uygulayıcı zaman aşımı. Sürdürmek için: ylmzsrht-bridge next [--note \"...\"]")
            return
        if auto < auto_max and st["gemini_resume"]:
            auto += 1
            resume, note = True, None
            log(f"Claude uygulayıcı imza atmadan kapandı → aynı oturumda otomatik devam ({auto}/{auto_max}).")
            add_timeline(st, "SİSTEM", "OTOMATİK DEVAM", f"Claude uygulayıcı imzasız kapandı; devam {auto}/{auto_max}")
            check_stop(st)
            continue
        raise BridgeError(f"Claude uygulayıcı imza atmadan kapandı ({auto} otomatik devamdan sonra, rc={res['rc']}). "
                          f"Sürdür: ylmzsrht-bridge next --note \"...\" · Log: {res['out_path']}")


def gemini_step(st: dict, models: dict) -> None:
    if st.get("executor") == "claude":
        return claude_exec_step(st, models)
    check_stop(st)
    refresh_config(st)
    rnd = st["current_round"]
    runner = st["gemini_runner"]
    # Önceki deneme imzasız kapandıysa (ERROR/TIMEOUT) aynı Gemini sohbetini sürdür — plan yeniden yazılmaz
    resume = (runner == "cli" and st.get("gemini_resume") and st.get("gemini_conversation_id")
              and st.get("expected_agent") == "GEMINI" and st.get("expected_turn_id"))
    if resume:
        tid = st["expected_turn_id"]
        log(f"Gemini aynı sohbetten sürdürülüyor ({st['gemini_conversation_id'][:8]}…, tur kodu {tid}).")
    else:
        st["gemini_count"] += 1
        tid = f"R{rnd}-GEMINI-{short_id()}"
        st["expected_turn_id"], st["expected_agent"] = tid, "GEMINI"
        st["gemini_conversation_id"], st["gemini_resume"] = None, False
        write_text(F_NEXT, gemini_prompt(st, models, tid))
    if runner == "manual":
        copied = to_clipboard(GEMINI_POINTER_MANUAL)
        st["next_action"] = "GEMINI"
        set_status(st, "WAITING_GEMINI_MANUAL", f"Gemini paneline prompt yapıştır · beklenen imza {tid}")
        print("\n=== GEMINI SIRASI (manual) ===")
        print(f"Antigravity paneline şunu yapıştır{' (panoya kopyalandı)' if copied else ''}:\n\n  {GEMINI_POINTER_MANUAL}\n")
        print(f"Beklenen imza TURN_ID: {tid}")
        print("Gemini imzayı atınca: ai-bridge next")
        return
    note = st.pop("gemini_note", None) if resume else None
    auto_max = int(models.get("gemini_auto_continue", 2))
    auto = 0
    while True:
        conv = st.get("gemini_conversation_id") if resume else None
        prompt = GEMINI_POINTER_CLI if not conv else (
            GEMINI_CONTINUE_CLI + (f" Kullanici notu: {note}" if note else ""))
        cmd = gemini_command(st, models, prompt=prompt, conversation=conv)
        log(f"Gemini komutu: {cmdline(cmd)}")
        set_status(st, "RUNNING_GEMINI", f"agy {'sürdürülüyor' if conv else 'çalışıyor'} · beklenen imza {tid}")
        if st.get("dry_run"):
            st["dry_gemini_calls"] = st.get("dry_gemini_calls", 0) + 1
            behaviors = [b.strip() for b in os.environ.get("BRIDGE_DRY_GEMINI", "change").split(",") if b.strip()]
            beh = behaviors[min(st["dry_gemini_calls"] - 1, len(behaviors) - 1)]
            log(f"(dry-run) agy yerine sahte Gemini çalışıyor, davranış: {beh}")
            cmd = [sys.executable, str(Path(__file__).resolve()), "_fake-gemini",
                   "--turn-id", tid, "--round", str(rnd), "--behavior", beh]
        k = st.get("gemini_attempt", 0)
        st["gemini_attempt"] = k + 1
        watcher = SigWatcher(tid, float(models.get("signature_stable_sec", 2)))
        res = run_child(st, models, cmd, agent="GEMINI", turn_id=tid, log_name=f"{tid}.a{k + 1}",
                        timeout=float(models.get("gemini_timeout_sec", 600)), watcher=watcher,
                        extra_env=gemini_env())
        kill_orphans(res["pid"], res["started"])
        protect_restore()
        cid = agy_conversation_id(res["stdout"])
        if cid:
            st["gemini_conversation_id"] = cid
        if res["reason"] == "stopped":
            st["gemini_resume"] = True
            raise Stopped()
        if res["reason"] == "signature" and res["sig"]:
            st["gemini_resume"], st["gemini_attempt"] = False, 0
            after_gemini(st, models, res["sig"])
            return
        st["next_action"] = "GEMINI"
        st["gemini_resume"] = bool(st.get("gemini_conversation_id"))
        if res["reason"] == "timeout":
            set_status(st, "TIMEOUT", f"{models.get('gemini_timeout_sec')} sn içinde imza gelmedi")
            print("Gemini zaman aşımı. Aynı sohbetten sürdürmek için: ai-bridge next [--note \"...\"]  "
                  "· elle: ai-bridge config --runner manual && ai-bridge next")
            return
        # imzasız kapandı (ör. arka planda komut başlatıp turu bitirdi) → aynı sohbette otomatik devam
        if auto < auto_max and st["gemini_resume"]:
            auto += 1
            resume, note = True, None
            log(f"Gemini imza atmadan kapandı → aynı sohbette otomatik devam ({auto}/{auto_max}).")
            add_timeline(st, "SİSTEM", "OTOMATİK DEVAM", f"Gemini imzasız kapandı; devam {auto}/{auto_max}")
            check_stop(st)
            continue
        raise BridgeError(f"agy imza atmadan kapandı ({auto} otomatik devamdan sonra, rc={res['rc']}). "
                          f"Aynı sohbetten sürdür: ai-bridge next --note \"...\" · Log: {res['out_path']}")


def gemini_command(st: dict, models: dict, prompt: str = GEMINI_POINTER_CLI,
                   conversation: str | None = None) -> list[str]:
    eff = resolve(st, models)
    gcfg = models["gemini"]
    exe = find_agy(models) or ("agy" if st.get("dry_run") else None)
    if not exe:
        raise BridgeError("agy CLI bulunamadı. Kur ve `discover` çalıştır ya da `config --runner manual`.")
    model, effort, suffix = resolve_gemini_slug(eff["gemini_model"], eff["gemini_effort"], models)
    # stream-json: canlı izleme + conversation_id (imzasız kapanınca aynı sohbeti sürdürmek için)
    cmd = [exe, "-p", prompt, "--output-format", "stream-json"]
    if conversation:
        cmd += ["--conversation", conversation]
    if model:
        cmd += ["--model", model]
    if effort:
        if effort not in EFFORTS:
            raise BridgeError(f"Geçersiz Gemini effort: {effort}")
        if suffix and gcfg.get("effort_in_slug", True):
            log(f"Gemini {model}: effort slug'da sabit; --effort {effort} düşürüldü.")
        elif not gcfg.get("supports_effort", True) or match_any(model or "", gcfg.get("no_effort_models")):
            log(f"Gemini {model} --effort desteklemiyor; '{effort}' düşürüldü.")
        else:
            cmd += ["--effort", effort]
    cmd += list(gcfg.get("extra_args") or [])
    if gcfg.get("print_timeout") and "--print-timeout" not in cmd:
        # agy'nin kendi süre sınırı: bizim zaman aşımımızdan 15 sn önce kendisi çıksın
        cmd += ["--print-timeout", f"{max(30, int(models.get('gemini_timeout_sec', 600)) - 15)}s"]
    if gcfg.get("session_settings", True) and "--settings" not in cmd:
        write_agy_session()
        cmd += ["--settings", str(F_AGY_SESSION)]
    return cmd


def agy_path(p: Path) -> str:
    """agy izin hedefi biçimi: sürücü harfi atılır, ters bölü → '/'."""
    s = str(p.resolve()).replace("\\", "/")
    return re.sub(r"^[A-Za-z]:", "", s)


def write_agy_session() -> None:
    """Yalnızca köprünün başlattığı agy oturumu için izinler (diske kalıcı ayar yazılmaz):
    sorusuz ilerle; yasaklar (deny) her modda geçerli. Komut düzeyindeki ayrıntılı yasaklar
    ~/.gemini/config/hooks.json → gemini_guard.py'de."""
    deny = []
    for name in load_project()["secret_files"]:
        deny += [f"read_file({agy_path(ROOT / name)})", f"write_file({agy_path(ROOT / name)})"]
    save_json(F_AGY_SESSION, {"toolPermission": "always-proceed", "permissions": {"deny": deny}})


def gemini_env() -> dict:
    """agy'ye (ve Gemini'nin çalıştırdığı komutlara) verilen ortam: köprü işareti + proje ortamı
    (ör. DB_ENGINE=sqlite3 → yerelde SQLite kullanılır)."""
    env = {"AI_BRIDGE": "1", "AI_BRIDGE_ROOT": str(ROOT)}
    env.update({k: str(v) for k, v in load_project()["agent_env"].items()})
    return env


def after_gemini(st: dict, models: dict, sig: dict) -> None:
    status = sig.get("STATUS", "").upper()
    exec_agent = st.get("expected_agent") or ("CLAUDE_EXEC" if st.get("executor") == "claude" else "GEMINI")
    if status == "QUESTION_FOR_USER" and st.get("ask_user"):
        st["last_gemini_turn_id"] = sig.get("TURN_ID")
        st["next_action"] = "GEMINI"
        ask_user_now(st, exec_agent, sig.get("TURN_ID"), entry_for(sig), sig.get("SUMMARY", ""), record=False)
        return
    if status != "WORK_DONE":
        log(f"Uyarı: {exec_agent} imzası STATUS={status or 'yok'} (beklenen WORK_DONE) — kontrol yine de yapılacak.")
    d = collect_diff(st.get("base_commit"))
    h = diff_hash(d)
    loop = st["last_claude_status"] == "FIX_REQUIRED" and st["diff_hashes"] and st["diff_hashes"][-1] == h
    st["diff_hashes"].append(h)
    st["last_gemini_turn_id"] = sig.get("TURN_ID")
    add_timeline(st, exec_agent, status or "?", sig.get("SUMMARY", ""), files=d["files"])
    st["next_action"] = "REVIEW"
    log(f"{exec_agent} imzası alındı ({sig.get('TURN_ID')}) · değişen dosya: {d['files']}")
    if loop:
        set_status(st, "LOOP_DETECTED", "FIX_REQUIRED sonrası diff değişmedi (art arda 2 Gemini turu aynı hash). "
                                         "Devam: next --force")
        return
    save_state(st)


def review_step(st: dict, models: dict) -> None:
    check_stop(st)
    st["review_count"] += 1
    rnd, level = st["current_round"], st["level"]
    eff = resolve(st, models)
    prov = phase_provider(st, eff, "review")
    r_agent = "GEMINI_REVIEW" if prov == "gemini" else "CLAUDE"
    tid = f"R{rnd}-{r_agent}-{short_id()}"
    gsig = find_signature(st["last_gemini_turn_id"]) if st.get("last_gemini_turn_id") else None
    gemini_entry = entry_for(gsig) if gsig else "(Uygulayıcı kaydı bulunamadı)"
    st["expected_turn_id"], st["expected_agent"] = tid, r_agent
    d = collect_diff(st.get("base_commit")) if level in (2, 3) else None
    tests = run_tests(models, st) if level in (2, 3) else None
    _, text = call_phase_model(st, models, "review",
                               review_prompt(st, models, tid, gemini_entry, d, tests, reviewer=prov), tid)
    allowed = REVIEW_STATUSES[level] + (("QUESTION_FOR_USER",) if st.get("ask_user") else ())
    status, summary = claude_sig(text, rnd, tid, allowed, "Kontrol tamam")
    if status == "QUESTION_FOR_USER":
        st["next_action"] = "REVIEW"
        ask_user_now(st, "GEMINI_REVIEW" if prov == "gemini" else "CLAUDE_REVIEW", tid,
                     section(text, "RAPOR", ("İMZA",)) or SIG_RE.sub("", text).strip(), summary)
        return
    report = section(text, "RAPOR", ("İMZA",)) or SIG_RE.sub("", text).strip()
    append_text(F_MEMORY, f"\n## R{rnd} · {r_agent} · {status}\n{report}\n\n"
                          + make_signature(r_agent, rnd, tid, status, summary) + "\n")
    add_timeline(st, r_agent, status, summary, cost=st.pop("_last_cost", None))
    st["last_claude_status"], st["last_claude_report"] = status, report
    if status == "APPROVED":
        st["next_action"] = None
        set_status(st, "APPROVED", f"{'Gemini' if prov == 'gemini' else 'Claude'} onayladı (tur {rnd})")
        print(f"\nAPPROVED — {summary}")
        return
    norm = normalize(summary)
    prev = st["claude_fix_summaries"][-1] if st["claude_fix_summaries"] else None
    st["claude_fix_summaries"].append(norm)
    st["next_action"] = "GEMINI"
    if rnd >= st["max_rounds"]:
        set_status(st, "MAX_ROUNDS_REACHED", f"{rnd}/{st['max_rounds']} tur doldu; son durum {status}. "
                                             "Devam: config --max-rounds N && next")
        return
    st["current_round"] = rnd + 1
    if prev is not None and (prev == norm or jaccard(prev, norm) >= 0.85):
        set_status(st, "LOOP_DETECTED", f"Claude art arda aynı/benzer {status} yazdı: '{summary[:80]}'. "
                                         "Devam: next --force")
        return
    save_state(st)


def ask_user_now(st: dict, who: str, tid: str, question: str, summary: str, record: bool = True) -> None:
    """Claude/Gemini kullanıcıya danışıyor → WAITING_USER; yanıt `answer` ile soran tarafa gider."""
    st["user_question"], st["user_question_from"] = question.strip(), who
    who_agent = who if who in ("GEMINI", "CLAUDE_EXEC", "GEMINI_PLAN", "GEMINI_REVIEW") else "CLAUDE"
    is_gem = who.startswith("GEMINI")
    if record:
        append_text(F_MEMORY, f"\n## R{st['current_round']} · {who_agent} · QUESTION_FOR_USER\n{question.strip()}\n\n"
                              + make_signature(who_agent, st["current_round"], tid, "QUESTION_FOR_USER", summary) + "\n")
    add_timeline(st, who_agent, "SORU", summary or question[:120],
                 cost=st.pop("_last_cost", None))
    set_status(st, "WAITING_USER", f"{'Gemini' if is_gem else 'Claude'} sana danışıyor — yanıtla")
    print(f"\n=== SORU ({who}) ===\n{question.strip()}\n\nYanıt: ylmzsrht-bridge answer --text \"...\"")


def protect_snapshot() -> None:
    files = load_project().get("protect_files") or []
    if not files:
        return
    dest = BRIDGE / "protect"
    dest.mkdir(parents=True, exist_ok=True)
    for f in files:
        src = ROOT / f
        if src.is_file():
            shutil.copy2(src, dest / Path(f).name)
    log(f"Korunan dosyaların yedeği alındı: {', '.join(files)}")


def protect_restore() -> None:
    for f in load_project().get("protect_files") or []:
        bak, dst = BRIDGE / "protect" / Path(f).name, ROOT / f
        if bak.is_file() and (not dst.is_file() or bak.read_bytes() != dst.read_bytes()):
            shutil.copy2(bak, dst)
            log(f"Korunan dosya geri yüklendi: {f}")


def summary_text(st: dict) -> str:
    """Sohbete / pencereye son durum özeti: dal, commit'ler, değişen dosyalar, Claude notu, sonraki adım."""
    s = st["status"]
    exec_lbl = "Claude" if st.get("executor") == "claude" else "Gemini"
    lines = [f"AI Bridge (ylmzsrht) — {s}: {st.get('status_note', '')}", f"Görev: {st.get('task', '')}",
             f"Tur {st['current_round']}/{st['max_rounds']} · kademe {st['level']} · uygulayıcı {exec_lbl} · "
             f"plan {st.get('plan_mode', 'detayli')} · danış {'açık' if st.get('ask_user') else 'kapalı'} · "
             f"Claude ${st.get('total_cost_usd', 0):.3f}"]
    if is_git_repo():
        base = st.get("base_commit")
        lines.append(f"Dal: {git(['branch', '--show-current'])[1].strip() or '(detached)'}")
        if base:
            log_ = git(["log", "--oneline", f"{base}..HEAD"])[1].strip()
            lines.append("Commit'ler (görevden beri):\n" + (log_ or "  (yok — değişiklikler çalışma ağacında)"))
            stat = git(["diff", "--stat", base, *pathspecs()])[1].strip()
            if stat:
                lines.append("Değişen dosyalar (başlangıca göre):\n" + stat)
        dirty = git(["status", "--short", *pathspecs()])[1].strip()
        if dirty:
            lines.append("Commit'lenmemiş değişiklikler:\n" + dirty)
    if s == "WAITING_USER":
        lines.append("SORU (" + str(st.get("user_question_from")) + "):\n" + (st.get("user_question") or ""))
        lines.append("Yanıt: pencereden ya da `ylmzsrht-bridge answer --text \"...\"`")
    elif st.get("last_claude_report"):
        lines.append("Claude'un son raporu:\n" + st["last_claude_report"][:2500])
    if s == "APPROVED":
        lines.append("Sonraki adım: merge + push Claude sohbetinde, kullanıcı onayıyla "
                     "(AI Bridge merge/push yapmaz).")
    return "\n".join(lines)


def normalize(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").lower()).split())


def jaccard(a: str, b: str) -> float:
    sa, sb = set(a.split()), set(b.split())
    return len(sa & sb) / len(sa | sb) if sa | sb else 1.0


def drive(st: dict, models: dict) -> None:
    """next_action'a göre adımları yürütür; bekleme/terminal duruma gelince döner."""
    try:
        while True:
            if st["status"] in TERMINAL | WAITING:
                return
            check_stop(st)
            bmax = st.get("task_budget_usd")
            if bmax and float(st.get("total_cost_usd") or 0) >= float(bmax):
                set_status(st, "STOPPED",
                           f"Görev bütçe sınırı (${float(bmax):.2f}) doldu (toplam ${st['total_cost_usd']:.3f})")
                return
            if st["next_action"] == "GEMINI":
                gemini_step(st, models)
            elif st["next_action"] == "REVIEW":
                review_step(st, models)
            else:
                return
    except Stopped:
        st["active_pid"] = None
        set_status(st, "STOPPED", "STOP kill-switch")
        print("STOPPED — .bridge/STOP bulundu, akış durduruldu.")


def to_clipboard(text: str) -> bool:
    if not IS_WIN:
        return False
    p = LOGS / "clipboard.txt"
    write_text(p, text)
    path = str(p).replace("'", "''")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            f"Set-Clipboard -Value ([IO.File]::ReadAllText('{path}', [Text.Encoding]::UTF8))"],
                           capture_output=True, timeout=20)
        return r.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


# ----------------------------------------------------------------------------- dashboard

def render_dashboard(st: dict) -> None:
    try:
        models = load_models()
        eff = resolve(st, models)
    except Exception:
        eff = {k: "?" for k in OVERRIDE_KEYS}
    rows = [
        ("Görev", st.get("task", "")[:120]),
        ("Durum", f"**{st['status']}** — {st.get('status_note', '')}"),
        ("Tur", f"{st['current_round']}/{st['max_rounds']}"),
        ("Mod / Kademe / Runner", f"{st['mode']} / {st['level']} / {st['gemini_runner']}"
                                  + (" · DRY-RUN" if st.get("dry_run") else "")),
        ("Profil", st.get("profile")),
        ("Planlayıcı", f"{'Gemini' if st.get('planner') == 'gemini' else 'Claude'} · {eff['claude_plan_model']} · {eff['claude_plan_effort']}"),
        ("Kontrol", f"{'Gemini' if st.get('reviewer') == 'gemini' else 'Claude'} · {eff['claude_review_model']} · {eff['claude_review_effort']}"),
        ("Uygulayıcı", f"Claude · {eff['claude_exec_model']} · {eff['claude_exec_effort']}"
                       if st.get("executor") == "claude"
                       else f"Gemini · {eff['gemini_model']} · {eff['gemini_effort']}"),
        ("Beklenen imza", f"{st.get('expected_agent') or '-'} · {st.get('expected_turn_id') or '-'}"),
        ("Aktif süreç", f"{st.get('active_agent')} PID {st['active_pid']}" if st.get("active_pid") else "-"),
        ("Claude oturumu", st.get("claude_session_id") or "-"),
        ("Toplam Claude maliyeti", f"${st.get('total_cost_usd', 0):.4f}"),
    ]
    out = ["# AI Bridge — Durum Panosu", "", f"_Güncelleme: {now()}_", "", "| Alan | Değer |", "|---|---|"]
    out += [f"| {k} | {str(v).replace('|', '/')} |" for k, v in rows]
    if st.get("effort_notes"):
        out += ["", "**Effort notları:** " + " · ".join(st["effort_notes"])]
    out += ["", "## Zaman çizelgesi", "", "| Zaman | Tur | Ajan | Durum | Özet | Değişen dosya | Maliyet |",
            "|---|---|---|---|---|---|---|"]
    for e in st.get("timeline", [])[-30:]:
        cost = f"${e['cost']:.4f}" if e.get("cost") is not None else ""
        out.append(f"| {e['t']} | {e['round']} | {e['agent']} | {e['status']} | "
                   f"{str(e['summary']).replace('|', '/')} | {e['files'] if e.get('files') is not None else ''} | {cost} |")
    write_text(F_DASH, "\n".join(out) + "\n")


# ----------------------------------------------------------------------------- komutlar

def copy_images(paths: list[str]) -> list[str]:
    """Görselleri `.bridge/attachments/` altına kopyalar; köke göre göreli yolları döndürür."""
    out = []
    att = BRIDGE / "attachments"
    for i, src in enumerate(paths, 1):
        s = Path(src).expanduser()
        if not s.is_absolute():
            s = (Path.cwd() / s).resolve()
        if not s.is_file():
            raise BridgeError(f"Görsel bulunamadı: {src}")
        if s.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
            raise BridgeError(f"Desteklenmeyen görsel türü: {s.name}")
        att.mkdir(parents=True, exist_ok=True)
        dest = att / f"{dt.datetime.now():%H%M%S}_{i}_{re.sub(r'[^\w.-]', '_', s.name)}"
        if s.resolve() != dest.resolve():
            shutil.copy2(s, dest)
        out.append(dest.relative_to(ROOT).as_posix())
    if out:
        log(f"{len(out)} görsel eklendi: {', '.join(out)}")
    return out


def archive_previous() -> None:
    files = [p for p in (F_STATE, F_PLAN, F_MEMORY, F_ROLLING, F_NEXT, F_DASH, BRIDGE / "attachments")
             if p.exists()]
    if not files:
        return
    dest = ARCHIVE / dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for p in files:
        shutil.move(str(p), dest / p.name)
    log(f"Önceki görev arşivlendi: {dest.relative_to(ROOT)}")


def validate_overrides(args, models: dict) -> None:
    for k in ("claude_plan_effort", "claude_review_effort", "gemini_effort", "claude_exec_effort"):
        v = getattr(args, k, None)
        if v and v not in EFFORTS:
            raise BridgeError(f"--{k.replace('_', '-')} geçersiz: {v} ({', '.join(EFFORTS)})")
    prof = getattr(args, "profile", None)
    if prof and prof != "ozel" and prof not in models["profiles"]:
        raise BridgeError(f"Profil yok: {prof}")


REQUEST_KEYS = ("task", "mode", "level", "planner", "executor", "reviewer", "runner", "max_rounds",
                "profile", "ask_user", "auto_approve", "task_budget_usd", "plan_mode") + OVERRIDE_KEYS


def apply_request(args) -> None:
    """`start --request X.json`: launcher_gui.py'nin yazdığı seçimleri argümanlara uygular."""
    data = load_json(Path(args.request))
    if not isinstance(data, dict):
        raise BridgeError(f"İstek dosyası okunamadı: {args.request}")
    for k in REQUEST_KEYS:
        if data.get(k) not in (None, ""):
            setattr(args, k, data[k])
    if "auto_approve" in data:
        args.auto_approve = bool(data["auto_approve"])
    if "task_budget_usd" in data:
        args.task_budget_usd = float(data["task_budget_usd"]) if data["task_budget_usd"] else None
    args.level, args.max_rounds = int(args.level), int(args.max_rounds)
    args.image = list(args.image or []) + [str(x) for x in (data.get("images") or [])]
    if args.mode not in ("persistent", "stateless") or args.level not in (1, 2, 3) \
            or (getattr(args, "planner", None) and args.planner not in ("claude", "gemini")) \
            or (args.executor and args.executor not in ("gemini", "claude")) \
            or (getattr(args, "reviewer", None) and args.reviewer not in ("claude", "gemini")) \
            or (args.runner and args.runner not in ("cli", "manual")) or not 1 <= args.max_rounds <= 10 \
            or (args.profile and args.profile not in ("ekonomik", "dengeli", "agir", "ozel")):
        raise BridgeError(f"İstek dosyasında geçersiz değer: mod={args.mode} kademe={args.level} "
                          f"planner={getattr(args, 'planner', None)} executor={args.executor} "
                          f"runner={args.runner} tur={args.max_rounds} profil={args.profile}")


def cmd_start(args) -> int:
    models = load_models()
    if args.request:
        apply_request(args)
    if not (args.task or "").strip():
        raise BridgeError("Görev metni boş (--task ya da --request).")
    old = load_state(required=False)
    if old and old["status"] not in TERMINAL | {"WAITING_APPROVAL"} and not args.force:
        raise BridgeError(f"Aktif görev var (durum {old['status']}). Önce `stop` ya da --force.")
    validate_overrides(args, models)
    planner = getattr(args, "planner", None) or (
        "gemini" if (getattr(args, "claude_plan_model", None) or "").startswith("gemini") else "claude")
    executor = getattr(args, "executor", None) or "gemini"
    reviewer = getattr(args, "reviewer", None) or (
        "gemini" if (getattr(args, "claude_review_model", None) or "").startswith("gemini") else "claude")
    runner = "cli" if executor == "claude" else (args.runner or models.get("default_runner", "manual"))
    needs_agy = (planner == "gemini") or (reviewer == "gemini") or (executor == "gemini" and runner == "cli")
    needs_claude = (planner == "claude") or (reviewer == "claude") or (executor == "claude")
    if needs_agy and not args.dry_run and not find_agy(models):
        raise BridgeError("agy CLI bulunamadı. `--runner manual` kullan ya da agy kurup `discover` çalıştır.")
    if needs_claude and not args.dry_run and not find_claude(models):
        raise BridgeError("claude CLI bulunamadı (CLAUDE_CLI_PATH ayarla).")
    ensure_bridge_dir()
    log(f"Proje kökü: {ROOT}")
    archive_previous()
    F_STOP.unlink(missing_ok=True)
    st = new_state()
    st.update(task=args.task.strip(), mode=args.mode, level=args.level,
              planner=planner, executor=executor, reviewer=reviewer, gemini_runner=runner,
              profile=args.profile or models.get("default_profile", "dengeli"), max_rounds=args.max_rounds,
              allow_paid_credits=args.allow_paid_credits, dry_run=args.dry_run,
              ask_user=bool(args.ask_user), auto_approve=bool(getattr(args, "auto_approve", False)),
              task_budget_usd=getattr(args, "task_budget_usd", None),
              plan_mode={"dogrudan": "kisa"}.get(args.plan_mode or "detayli", args.plan_mode or "detayli"))
    for k in OVERRIDE_KEYS:
        st[k] = getattr(args, k, None)
    st["images"] = copy_images(args.image or [])
    if st["profile"] == "ozel" and not any(st[k] for k in OVERRIDE_KEYS):
        log("Profil 'ozel' ama override verilmedi — varsayılan profil değerleri kullanılacak.")
    if is_git_repo():
        st["base_commit"] = git(["rev-parse", "HEAD"])[1].strip() or None
        dirty = collect_diff()["files"]
        if dirty:
            log(f"Uyarı: çalışma ağacında başlangıçta {dirty} değişik dosya var; diff'lere dahil olacak.")
    resolve(st, models)  # profil/model doğrulaması
    write_text(F_MEMORY, f"# AI Bridge — Ortak Hafıza\n\n- Görev: {st['task']}\n- Başlangıç: {now()} · mod "
                         f"{st['mode']} · kademe {st['level']} · plan {planner} · uyg {executor} · kontrol {reviewer} · profil {st['profile']}\n"
                         "- Kural: her kayıt `## R<tur> · <AJAN> · <DURUM>` başlığıyla başlar ve imza bloğuyla "
                         "biter; imza dosyadaki son şeydir; eski kayıtlar değiştirilmez.\n\n---\n")
    if st["mode"] == "persistent":
        write_text(F_ROLLING, "# Gemini sıkıştırılmış oturum özeti\n\n(henüz tur yok)\n")
    protect_snapshot()
    plan_lbl = "Gemini" if planner == "gemini" else "Claude"
    set_status(st, "PLANNING", f"{plan_lbl} " + ("kısa plan" if st["plan_mode"] == "kisa" else "plan") + " yazıyor")
    try:
        plan_step(st, models)
    except Stopped:
        set_status(st, "STOPPED", "STOP kill-switch")
    return 0


def cmd_approve(args) -> int:
    models = load_models()
    st = load_state()
    if st["status"] != "WAITING_APPROVAL":
        raise BridgeError(f"Onay bekleyen plan yok (durum {st['status']}).")
    F_STOP.unlink(missing_ok=True)
    st["current_round"] = 1
    st["next_action"] = "GEMINI"
    add_timeline(st, "KULLANICI", "ONAY", "Plan onaylandı")
    set_status(st, "RUNNING_GEMINI", "Plan onaylandı")
    drive(st, models)
    return 0


def cmd_revise(args) -> int:
    models = load_models()
    st = load_state()
    plan_failed = st["current_round"] == 0 and st["status"] in ("ERROR", "STOPPED", "TIMEOUT")
    if st["status"] != "WAITING_APPROVAL" and not plan_failed:
        raise BridgeError(f"Revize yalnızca onay beklerken yapılabilir (durum {st['status']}).")
    F_STOP.unlink(missing_ok=True)
    add_timeline(st, "KULLANICI", "REVİZE", args.note)
    try:
        plan_step(st, models, note=args.note)
    except Stopped:
        set_status(st, "STOPPED", "STOP kill-switch")
    return 0


def cmd_next(args) -> int:
    models = load_models()
    st = load_state()
    s = st["status"]
    if s == "WAITING_APPROVAL":
        raise BridgeError("Plan onay bekliyor: approve ya da revise --note.")
    if s == "WAITING_USER":
        raise BridgeError("Sana bir soru var; önce yanıtla: answer --text \"...\" (ylmzsrht-bridge status ile soruyu gör).")
    if s == "APPROVED":
        print("Görev zaten APPROVED. Yeni görev için: start --task ...")
        return 0
    if s in ("RUNNING_GEMINI", "RUNNING_CLAUDE", "PLANNING", "RUNNING") and pid_alive(st.get("active_pid")):
        raise BridgeError(f"Akış hâlâ çalışıyor (PID {st['active_pid']}). Durdurmak için: stop")
    if s == "STOPPED" or F_STOP.exists():
        F_STOP.unlink(missing_ok=True)
        log("STOP kaldırıldı; akış kaldığı yerden sürüyor.")
    if s == "LOOP_DETECTED" and not args.force:
        raise BridgeError("LOOP_DETECTED. Yine de sürdürmek için: next --force (ya da görevi yeniden planla).")
    if s == "MAX_ROUNDS_REACHED":
        refresh_config(st)
        if st["current_round"] >= st["max_rounds"]:
            raise BridgeError(f"Tur sınırı {st['max_rounds']} doldu. Artırmak için: config --max-rounds N")
        st["current_round"] += 1
    if st["next_action"] is None:
        print(f"Yürütülecek adım yok (durum {s}). Plan hatasıysa: revise --note \"tekrar dene\"")
        return 0
    if getattr(args, "note", None):
        if st["next_action"] == "GEMINI":
            st["gemini_note"] = args.note
            add_timeline(st, "KULLANICI", "NOT", args.note)
            who_lbl = "Claude uygulayıcıya" if st.get("executor") == "claude" else "Gemini'ye"
            log(f"{who_lbl} not iletilecek: {args.note[:120]}")
        else:
            log("Uyarı: sıradaki adım Claude kontrolü; --note yalnızca uygulayıcı adımında kullanılır.")
    if st["next_action"] == "GEMINI" and st.get("expected_agent") in ("GEMINI", "CLAUDE_EXEC"):
        sig = find_signature(st["expected_turn_id"])
        if sig:
            st["status"] = "RUNNING_CLAUDE"
            after_gemini(st, models, sig)
            if st["status"] == "LOOP_DETECTED":
                print(f"LOOP_DETECTED — {st['status_note']}")
                return 0
        elif s == "WAITING_GEMINI_MANUAL" and st["gemini_runner"] == "manual":
            raise BridgeError(f"Beklenen Gemini imzası yok (TURN_ID {st['expected_turn_id']}). "
                              "Gemini MEMORY.md sonuna imzayı attı mı?")
    st["status"] = "RUNNING_GEMINI" if st["next_action"] == "GEMINI" else "RUNNING_CLAUDE"
    save_state(st)
    drive(st, models)
    return 0


def cmd_answer(args) -> int:
    """WAITING_USER: yanıtı soran tarafa yönlendirir ve akışı sürdürür."""
    models = load_models()
    st = load_state()
    if st["status"] != "WAITING_USER":
        raise BridgeError(f"Yanıt bekleyen soru yok (durum {st['status']}).")
    who, ans = st.get("user_question_from"), args.text.strip()
    q = st.get("user_question") or ""
    append_text(F_MEMORY, f"\n## R{st['current_round']} · KULLANICI · YANIT\n{ans}\n")
    add_timeline(st, "KULLANICI", "YANIT", ans)
    st["user_question"] = st["user_question_from"] = None
    F_STOP.unlink(missing_ok=True)
    if who in ("CLAUDE_PLAN", "GEMINI_PLAN"):
        st["user_answer"] = f"Sorular:\n{q}\n\nYanıt:\n{ans}"
        set_status(st, "PLANNING", "Yanıtla plan yeniden yazılıyor")
        try:
            plan_step(st, models, note="Kullanıcı sorulara yanıt verdi (yukarıda)")
        except Stopped:
            set_status(st, "STOPPED", "STOP kill-switch")
        return 0
    if who in ("CLAUDE_REVIEW", "GEMINI_REVIEW"):
        st["user_answer"] = f"Sorun:\n{q}\n\nYanıt:\n{ans}"
        st["next_action"] = "REVIEW"
        set_status(st, "RUNNING_CLAUDE", "Yanıtla kontrol sürüyor")
    else:  # GEMINI / CLAUDE_EXEC → yeni uygulayıcı turu, soru + yanıt notla
        st["gemini_note"] = f"Önceki turda kullanıcıya sorduğun sorular:\n{q[-3000:]}\n\nKullanıcının yanıtı:\n{ans}\nKaldığın yerden devam et."
        st["gemini_resume"] = False
        st["next_action"] = "GEMINI"
        who_lbl = "Claude uygulayıcı" if st.get("executor") == "claude" else "Gemini"
        set_status(st, "RUNNING_GEMINI", f"Yanıtla {who_lbl} sürüyor")
    drive(st, models)
    return 0


FINAL = {"APPROVED", "ERROR", "TIMEOUT", "LOOP_DETECTED", "MAX_ROUNDS_REACHED", "STOPPED", "WAITING_USER"}


def cmd_wait(args) -> int:
    """Görev bitene (ya da kullanıcıya soru düşene) kadar bekler, sonra özet basar. --new: şu anki görev değil,
    bundan sonra başlatılacak görevi bekle (pencere açılırken sohbet bunu arka planda başlatır)."""
    first = load_state(required=False) or {}
    start0 = first.get("started_at") if args.new else None
    seen_q = first.get("user_question") if first.get("status") == "WAITING_USER" else None
    t_end = time.time() + args.timeout
    while time.time() < t_end:
        st = load_state(required=False)
        if st and (not args.new or st.get("started_at") != start0):
            if st["status"] in FINAL and not (st["status"] == "WAITING_USER" and st.get("user_question") == seen_q):
                print(summary_text(st))
                return 0
        time.sleep(3)
    print(f"wait: {args.timeout} sn içinde görev bitmedi.")
    return 3


def cmd_summary(args) -> int:
    st = load_state(required=False)
    print(summary_text(st) if st else "Aktif görev yok.")
    return 0


def cmd_status(args) -> int:
    st = load_state(required=False)
    if not st:
        print("Aktif görev yok.")
        return 0
    models = load_models()
    eff = resolve(st, models)
    print(f"Durum   : {st['status']} — {st.get('status_note', '')}")
    print(f"Görev   : {st['task']}")
    print(f"Tur     : {st['current_round']}/{st['max_rounds']}  ·  sıradaki: {st.get('next_action') or '-'}")
    print(f"Runner  : {st['gemini_runner']}  ·  mod {st['mode']}  ·  kademe {st['level']}  ·  profil {st['profile']}"
          + ("  ·  DRY-RUN" if st.get("dry_run") else ""))
    p_lbl = "Gemini" if st.get("planner") == "gemini" else "Claude"
    r_lbl = "Gemini" if st.get("reviewer") == "gemini" else "Claude"
    print(f"Plan/Kon: plan {p_lbl} {eff['claude_plan_model']}/{eff['claude_plan_effort']} · "
          f"kontrol {r_lbl} {eff['claude_review_model']}/{eff['claude_review_effort']} · toplam ${st['total_cost_usd']:.4f}")
    if st.get("executor") == "claude":
        print(f"Uygulay.: Claude {eff['claude_exec_model']}/{eff['claude_exec_effort']}")
    else:
        print(f"Uygulay.: Gemini {eff['gemini_model']}/{eff['gemini_effort']}")
    print(f"İmza    : bekleniyor {st.get('expected_agent') or '-'} {st.get('expected_turn_id') or ''}")
    if st.get("active_pid"):
        print(f"Süreç   : {st['active_agent']} PID {st['active_pid']} ({'canlı' if pid_alive(st['active_pid']) else 'ölü'})")
    print("Zaman çizelgesi:")
    for e in st["timeline"][-10:]:
        print(f"  {e['t']}  R{e['round']}  {e['agent']:<9} {e['status']:<20} {e['summary'][:70]}")
    return 0


def cmd_config(args) -> int:
    models = load_models()
    st = load_state()
    validate_overrides(args, models)
    changed = {}
    for k in OVERRIDE_KEYS + ("profile",):
        v = getattr(args, k, None)
        if v is not None:
            st[k] = None if v in ("", "-", "none") else v
            changed[k] = st[k]
    if getattr(args, "planner", None):
        st["planner"] = changed["planner"] = args.planner
    if getattr(args, "reviewer", None):
        st["reviewer"] = changed["reviewer"] = args.reviewer
    if getattr(args, "executor", None):
        st["executor"] = changed["executor"] = args.executor
        if args.executor == "claude":
            st["gemini_runner"] = "cli"
    if args.runner:
        if args.runner == "cli" and st.get("executor", "gemini") == "gemini" and not st.get("dry_run") and not find_agy(models):
            raise BridgeError("agy bulunamadı; runner cli yapılamaz.")
        st["gemini_runner"] = changed["gemini_runner"] = args.runner
    if args.max_rounds:
        st["max_rounds"] = changed["max_rounds"] = args.max_rounds
    if args.allow_paid_credits is not None:
        st["allow_paid_credits"] = changed["allow_paid_credits"] = args.allow_paid_credits
    if args.ask_user is not None:
        st["ask_user"] = changed["ask_user"] = args.ask_user
    if getattr(args, "auto_approve", None) is not None:
        st["auto_approve"] = changed["auto_approve"] = args.auto_approve
    if getattr(args, "task_budget_usd", None) is not None:
        st["task_budget_usd"] = changed["task_budget_usd"] = (args.task_budget_usd if args.task_budget_usd > 0 else None)
    if not changed:
        print(json.dumps({k: st.get(k) for k in CONFIG_KEYS}, ensure_ascii=False, indent=2))
        return 0
    resolve(st, models)
    st["config_rev"] = st.get("config_rev", 0) + 1
    st["updated_at"] = now()
    save_json(F_STATE, st)
    render_dashboard(st)
    log(f"config güncellendi (rev {st['config_rev']}, sonraki turdan itibaren): {changed}")
    return 0


def cmd_stop(args) -> int:
    F_STOP.touch()
    st = load_state(required=False)
    if not st:
        print("STOP dosyası oluşturuldu (aktif görev yok).")
        return 0
    pid = st.get("active_pid")
    if pid:
        kill_tree(pid)
        log(f"taskkill /F /T /PID {pid} uygulandı ({st.get('active_agent')}).")
    st["active_pid"], st["active_agent"] = None, None
    if st["status"] == "APPROVED":
        print("Görev zaten APPROVED; durum değiştirilmedi.")
        return 0
    st["status"], st["status_note"] = "STOPPED", "kullanıcı stop komutu"
    st["updated_at"] = now()
    save_json(F_STATE, st)
    render_dashboard(st)
    print("STOPPED. Kaldığı yerden sürdürmek için: next")
    return 0


def cmd_discover(args) -> int:
    models = load_models()
    rows = []
    claude = find_claude(models)
    rows.append(("claude yolu", claude or "BULUNAMADI"))
    if claude:
        r = subprocess.run([claude, "--version"], capture_output=True, encoding="utf-8", errors="replace")
        rows.append(("claude sürüm", r.stdout.strip()))
    agy = find_agy(models)
    rows.append(("agy yolu", agy or "BULUNAMADI"))
    disc = {"at": now(), "claude_cli_detected": claude, "agy_cli_detected": agy}
    if agy:
        if not shutil.which("agy"):
            models["agy_cli_path"] = agy
        def run(*a):
            try:
                r = subprocess.run([agy, *a], capture_output=True, encoding="utf-8", errors="replace", timeout=60)
                return r.returncode, (r.stdout + "\n" + r.stderr).strip()
            except subprocess.TimeoutExpired:
                return 124, "zaman aşımı (TTY dışı takılma olabilir: #318)"
        rc_v, ver = run("--version")
        rc_h, hlp = run("--help")
        rc_m, mdl = run("models")
        write_text(LOGS / "agy_discover.txt", f"--version ({rc_v})\n{ver}\n\n--help ({rc_h})\n{hlp}\n\nmodels ({rc_m})\n{mdl}\n")
        flags = {f: (f in hlp) for f in ("-p", "--model", "--effort", "--output-format", "--conversation",
                                          "--continue", "--mode", "--dangerously-skip-permissions",
                                          "--disable-slash-commands", "--print-timeout")}
        # Kalıcı ek bayraklar: skill/slash genişletmesi kapalı (Gemini kendi ortak-calis skill'ini
        # tetikleyip `next` çalıştırmasın); dosya düzenlemeleri onaysız. `--mode auto` Windows Server'da
        # sandbox gerektirdiği için kullanılmaz. --dangerously-skip-permissions bilinçli olarak YOK.
        extra = []
        if flags["--disable-slash-commands"]:
            extra.append("--disable-slash-commands")
        if flags["--mode"]:
            extra += ["--mode", "accept-edits"]
        models["gemini"]["extra_args"] = extra
        models["gemini"]["print_timeout"] = flags["--print-timeout"]
        rows.append(("agy sürüm", ver.splitlines()[0] if ver else f"rc={rc_v}"))
        rows.append(("agy bayrakları", ", ".join(f"{k}{'✓' if v else '✗'}" for k, v in flags.items())))
        slugs = list(dict.fromkeys(re.findall(r"\b(gemini-[a-z0-9][a-z0-9.\-]*[a-z0-9])\b", mdl)))
        disc.update(agy_version=ver.splitlines()[0] if ver else None, agy_flags=flags, agy_models_rc=rc_m)
        models["gemini"]["supports_effort"] = flags["--effort"]
        if rc_m == 0 and slugs:
            models["gemini"]["known_models"] = slugs
            models["available_gemini_models"] = slugs
            models["gemini"]["slug_source"] = f"agy models ({now()})"
            assign_gemini_profiles(models, slugs)
            models["default_runner"] = "cli"
            rows.append(("agy models", ", ".join(slugs)))
        else:
            rows.append(("agy models", f"OKUNAMADI (rc={rc_m}) — giriş yapılmamış olabilir: bir kez `agy` çalıştır"))
            models["default_runner"] = "manual"
    else:
        models["default_runner"] = "manual"
        rows.append(("varsayılan runner", "manual (agy yok)"))
    models["discovered"] = disc
    save_json(F_MODELS, models)
    for p in ("ekonomik", "dengeli", "agir"):
        g = models["profiles"][p]["gemini"]
        rows.append((f"profil {p} → gemini", f"{g['model']} · {g['effort']}"))
    rows.append(("Gemini slug kaynağı", models["gemini"]["slug_source"]))
    w = max(len(r[0]) for r in rows)
    print("\n".join(f"{k:<{w}} | {v}" for k, v in rows))
    return 0


def assign_gemini_profiles(models: dict, slugs: list[str]) -> None:
    def fam(s):
        return re.sub(r"-(low|medium|high|xhigh|max)$", "", s)

    def ver(s):
        m = re.match(r"gemini-(\d+(?:\.\d+)?)", s)
        return float(m.group(1)) if m else 0.0

    families = list(dict.fromkeys(fam(s) for s in slugs))
    fast = [f for f in families if re.search(r"flash|lite|nano", f)]
    pro = [f for f in families if f not in fast]

    def best(fams):
        return max(fams, key=lambda f: (ver(f), -families.index(f))) if fams else None

    def pick(f, prefs):
        if not f:
            return None
        for e in prefs:
            if f"{f}-{e}" in slugs:
                return f"{f}-{e}", e
        return (f, prefs[0]) if f in slugs else None

    top, quick = best(pro), best(fast) or best(pro)
    plan = {"ekonomik": pick(quick, ["medium", "high", "low"]),
            "dengeli": pick(top, ["high", "medium", "xhigh"]),
            "agir": pick(top, ["xhigh", "max", "high"])}
    for name, val in plan.items():
        if val:
            models["profiles"][name]["gemini"] = {"model": val[0], "effort": val[1]}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="orchestrator.py", description="AI Bridge — Claude ↔ Gemini orkestratörü")
    sub = p.add_subparsers(dest="cmd", required=True)

    def overrides(sp):
        sp.add_argument("--profile", choices=["ekonomik", "dengeli", "agir", "ozel"])
        for k in OVERRIDE_KEYS:
            sp.add_argument("--" + k.replace("_", "-"), dest=k)

    sp = sub.add_parser("discover", help="claude/agy yollarını ve agy modellerini bulup models.json'u günceller")
    sp.set_defaults(fn=cmd_discover)

    sp = sub.add_parser("start", help="Görevi başlatır, planı ürettirir, onay kapısında durur")
    sp.add_argument("--task")
    sp.add_argument("--request", help="launcher_gui.py'nin yazdığı JSON (görev + tüm seçimler)")
    sp.add_argument("--image", action="append", help="Plana eklenecek görsel (tekrarlanabilir)")
    sp.add_argument("--ask-user", action="store_true", help="Önemli noktalarda Claude/Gemini kullanıcıya danışsın")
    sp.add_argument("--auto-approve", action="store_true", help="Planı otomatik onayla ve uygulamayı başlat")
    sp.add_argument("--task-budget-usd", type=float, default=None, help="Görev toplam maliyet üst sınırı ($)")
    sp.add_argument("--plan-mode", choices=["detayli", "kisa", "dogrudan"], default=None,
                    help="detayli: ayrıntılı plan · kisa: yalnızca gerekli adımlar (dogrudan = kisa, eski ad)")
    sp.add_argument("--mode", choices=["persistent", "stateless"], default="persistent")
    sp.add_argument("--level", type=int, choices=[1, 2, 3], default=2)
    sp.add_argument("--planner", choices=["claude", "gemini"], default="claude")
    sp.add_argument("--executor", choices=["gemini", "claude"], default="gemini")
    sp.add_argument("--reviewer", choices=["claude", "gemini"], default="claude")
    sp.add_argument("--runner", choices=["cli", "manual"])
    sp.add_argument("--max-rounds", type=int, default=3)
    sp.add_argument("--allow-paid-credits", action="store_true")
    sp.add_argument("--dry-run", action="store_true", help="Gerçek CLI çağırmadan akışı simüle eder")
    sp.add_argument("--force", action="store_true", help="Aktif görev varken yine de başlat (eskisi arşivlenir)")
    overrides(sp)
    sp.set_defaults(fn=cmd_start)

    sp = sub.add_parser("approve", help="Planı onaylar ve Gemini adımını başlatır")
    sp.set_defaults(fn=cmd_approve)

    sp = sub.add_parser("revise", help="Planı nota göre revize ettirir")
    sp.add_argument("--note", required=True)
    sp.set_defaults(fn=cmd_revise)

    sp = sub.add_parser("next", help="Son imzayı doğrulayıp sıradaki adımı yürütür")
    sp.add_argument("--force", action="store_true", help="LOOP_DETECTED'a rağmen sürdür")
    sp.add_argument("--note", help="Gemini'ye iletilecek not (imzasız kalan sohbet sürdürülürken ya da yeni turda)")
    sp.set_defaults(fn=cmd_next)

    sp = sub.add_parser("answer", help="Claude/Gemini'nin sorusunu yanıtla (WAITING_USER)")
    sp.add_argument("--text", required=True)
    sp.set_defaults(fn=cmd_answer)

    sp = sub.add_parser("wait", help="Görev bitene ya da soru düşene kadar bekle, sonra özet bas")
    sp.add_argument("--new", action="store_true", help="Şu anki değil, bundan sonra başlayacak görevi bekle")
    sp.add_argument("--timeout", type=int, default=6 * 3600)
    sp.set_defaults(fn=cmd_wait)

    sp = sub.add_parser("summary", help="Son durum özeti (dal, commit'ler, değişen dosyalar, Claude notu)")
    sp.set_defaults(fn=cmd_summary)

    sp = sub.add_parser("status", help="Durum özeti")
    sp.set_defaults(fn=cmd_status)

    sp = sub.add_parser("config", help="Sonraki turun ayarlarını değiştirir (görev sürerken de)")
    sp.add_argument("--planner", choices=["claude", "gemini"])
    sp.add_argument("--executor", choices=["gemini", "claude"])
    sp.add_argument("--reviewer", choices=["claude", "gemini"])
    sp.add_argument("--runner", choices=["cli", "manual"])
    sp.add_argument("--max-rounds", type=int)
    sp.add_argument("--ask-user", type=lambda v: v.lower() in ("1", "true", "on", "acik", "açık", "evet"), default=None,
                    help="Danış anahtarı: on/off")
    sp.add_argument("--auto-approve", type=lambda v: v.lower() in ("1", "true", "on", "acik", "açık", "evet"), default=None,
                    help="Planı otomatik onayla: on/off")
    sp.add_argument("--task-budget-usd", type=float, default=None, help="Görev toplam bütçe sınırı ($, 0=limitsiz)")
    sp.add_argument("--allow-paid-credits", type=lambda v: v.lower() in ("1", "true", "evet", "yes"), default=None)
    overrides(sp)
    sp.set_defaults(fn=cmd_config)

    sp = sub.add_parser("stop", help="Kill-switch: aktif süreci anında öldürür")
    sp.set_defaults(fn=cmd_stop)

    sp = sub.add_parser("_fake-gemini", help=argparse.SUPPRESS)
    sp.add_argument("--turn-id", required=True)
    sp.add_argument("--round", type=int, required=True)
    sp.add_argument("--behavior", default="change")
    sp.add_argument("--agent", default="GEMINI")
    sp.set_defaults(fn=fake_gemini)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args) or 0
    except BridgeError as e:
        st = load_state(required=False)
        running = ("PLANNING", "RUNNING_GEMINI", "RUNNING_CLAUDE")
        if st and st["status"] in running and args.cmd not in ("status", "config", "stop", "discover"):
            st["active_pid"] = None
            st["status"], st["status_note"] = "ERROR", str(e)[:300]
            st["updated_at"] = now()
            save_json(F_STATE, st)
            render_dashboard(st)
        log(f"HATA: {e}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
