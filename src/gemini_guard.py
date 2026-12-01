#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""AI Bridge — Gemini (agy) PreToolUse hook'u: yerelde tam yetki, canlıya yalnızca okuma.

agy her `run_command` öncesi bu betiğe stdin'den JSON verir (`toolCall.args.CommandLine`).
Çıktı: yasaksa `{"decision": "deny", "reason": "..."}`, değilse `{}` (agy'nin normal akışı).

Kurallar:
- Merge / push / rebase Claude'a ait → yasak. `git pull` yalnızca `--ff-only` ile.
- Uzak sunucuya bağlanma (ssh/scp/PSSession), deploy → yasak.
- HTTP ile yazma (POST/PUT/PATCH/DELETE, gövde gönderme) → yasak; GET serbest.
- `.env` (kimlik bilgileri) okunmaz → yasak (Google'a sızmasın).
- Django yerelde SQLite'tadır (orkestratör `DB_ENGINE=sqlite3` verir). Komut canlı MySQL'e
  geçerse (DB_ENGINE başka değere çekilir ya da ortamda sqlite3 yoksa) yalnızca okuma kalıpları:
  `*_dene` / `*_durumu` / `--kuru` / check, showmigrations…; `shell` ve python betikleri yazma
  kalıbı içermiyorsa; `mysql -e "SELECT|SHOW|DESC|EXPLAIN …"`.
Yalnızca standart kütüphane. Kararlar projenin `.bridge/logs/guard.log` dosyasına yazılır. Yalnızca köprünün başlattığı agy'de etkin
(AI_BRIDGE=1 ya da projede state RUNNING_GEMINI+cli); canlı-DB kuralları `.bridge/project.json` → guard ile.
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

LOG = Path(__file__).resolve().parent / "logs" / "guard.log"
I = re.IGNORECASE
SEG = r"[^;&|\n]*?"  # aynı komut parçası içinde

DENY_RULES = [
    (re.compile(rf"\bgit\b{SEG}\s(push|merge|rebase)\b", I),
     "Merge/push/rebase Claude'a ait (AI Bridge kuralı). Değişiklikleri çalışma ağacında bırak."),
    (re.compile(rf"\bgit\b{SEG}\spull\b(?!{SEG}--ff-only)", I),
     "`git pull` yalnızca `--ff-only` ile çalışabilir (merge Claude'a ait)."),
    (re.compile(r"\b(gh|glab)\b[^;&|\n]*\b(pr|mr)\s+merge\b", I), "PR/MR merge Claude'a ait."),
    (re.compile(r"(?<![\w.-])(ssh|scp|sftp|plink|pscp|rsync)(\.exe)?(?![\w.-])", I),
     "Uzak sunucuya bağlanmak yasak (canlıya yalnızca okuma isteği)."),
    (re.compile(r"\b(Enter-PSSession|New-PSSession)\b|\bInvoke-Command\b[^;\n]*-ComputerName", I),
     "Uzak PowerShell oturumu yasak."),
    (re.compile(r"\bdeploy_(prod|live)\b", I), "Deploy kullanıcıya ait."),
    (re.compile(r"\b(ai|ylmzsrht)-bridge(-gui)?\b|orchestrator\.py|launcher_gui\.py", I),
     "Köprünün içinden köprüyü çalıştıramazsın; işin bitince yalnızca MEMORY.md'ye imza at."),
    (re.compile(r"\b(cat|type|Get-Content|gc|more|less|head|tail|Select-String|sls|findstr|copy|cp|Copy-Item"
                r"|Import-Csv|notepad)\b[^;&|\n]*(^|[\s\\/'\"])\.env(?![\w.])", I),
     "`.env` kimlik bilgisi içerir; okunmaz."),
    (re.compile(r"\brequests\.(post|put|patch|delete)\s*\(|\bhttpx\.(post|put|patch|delete)\s*\(", I),
     "Canlıya yazan HTTP isteği yasak (yalnızca GET)."),
]
HTTP_TOOL = re.compile(r"\b(curl|wget|Invoke-WebRequest|Invoke-RestMethod|iwr|irm)(\.exe)?\b", I)
HTTP_WRITE = re.compile(r"(-X\s*['\"]?(POST|PUT|PATCH|DELETE)|--request\s+['\"]?(POST|PUT|PATCH|DELETE)"
                        r"|\s(-d|--data[\w-]*|-F|--form|-T|--upload-file)(\s|=)"
                        r"|-Method\s+['\"]?(Post|Put|Patch|Delete)|\s-Body\b|\s-InFile\b)", I)

LIVE_SWITCH = re.compile(r"(DB_ENGINE\s*=\s*['\"]?(?!sqlite3)[\w.]+|\$env:DB_ENGINE\s*=\s*['\"]?(?!sqlite3)[\w.]"
                         r"|Remove-Item\s+['\"]?Env:\\?DB_ENGINE|\bunset\s+DB_ENGINE|set\s+DB_ENGINE=(?!sqlite3))", I)
MYSQL_CLI = re.compile(r"(^|[;&|(]\s*|\s)(mysql|mariadb)(\.exe)?(?=\s|$)", I)  # komut konumunda; 'mysql' değeri değil
MANAGE = re.compile(r"(?:manage\.py|django-admin(?:\.exe)?)['\"]?\s+([\w-]+)", I)
READONLY_SUB = {"check", "showmigrations", "diffsettings", "sqlmigrate", "inspectdb", "help", "version",
                "makemigrations"}  # makemigrations yalnızca yerel dosya üretir
WRITE_SQL = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE|GRANT|REVOKE|RENAME|LOCK"
                       r"|CALL|LOAD\s+DATA|INTO\s+OUTFILE|SET\s+GLOBAL)\b", I)
WRITE_PY = re.compile(r"\.(save|delete|update|create|bulk_create|bulk_update|get_or_create|update_or_create"
                      r"|_post|post|put|patch|commit)\s*\(|\bcall_command\s*\(|\bsend_mail\s*\(|\bexecute\s*\(\s*['\"]"
                      r"\s*(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|TRUNCATE|REPLACE)", I)


def deny(reason: str) -> dict:
    return {"decision": "deny", "reason": f"[AI Bridge guard] {reason}"}


def script_code(cmd: str) -> str | None:
    """`shell -c "..."` ya da `python x.py` / `exec(open('x.py'))` ile çalışacak kodu döndürür."""
    parts = []
    m = re.search(r"\s-c\s+(['\"])(.*)\1", cmd, re.S)
    if m:
        parts.append(m.group(2))
    paths = re.findall(r"open\(\s*r?['\"]([^'\"]+\.py)['\"]", cmd) + re.findall(r"python(?:3|\.exe)?\s+['\"]?([^\s'\";]+\.py)", cmd, I)
    for p in paths:
        if p.endswith("manage.py"):
            continue
        try:
            parts.append(Path(p).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return None
    return "\n".join(parts) if parts else ""


def decide(cmd: str, env_sqlite: bool | None, live_var: str = "DB_ENGINE", local_value: str = "sqlite3") -> dict:
    """env_sqlite=None → projede canlı-DB ayrımı tanımlı değil (yalnız genel kurallar)."""
    for rx, reason in DENY_RULES:
        if rx.search(cmd):
            return deny(reason)
    if HTTP_TOOL.search(cmd) and HTTP_WRITE.search(cmd):
        return deny("Canlıya yazan HTTP isteği yasak (yalnızca GET).")
    # mysql istemcisi DB_ENGINE'den bağımsız olarak gerçek (canlı) MySQL'e gider → her zaman yalnızca okuma
    if MYSQL_CLI.search(cmd):
        m = re.search(r"\s(-e|--execute)[=\s]+(['\"])(.*?)\2", cmd, I | re.S)
        sql = m.group(3) if m else ""
        if not re.match(r"\s*(SELECT|SHOW|DESC|DESCRIBE|EXPLAIN)\b", sql, I) or WRITE_SQL.search(sql):
            return deny("MySQL'e yalnızca `mysql -e \"SELECT|SHOW|DESC|EXPLAIN ...\"` ile okuma yapılabilir.")
    if env_sqlite is None:
        return {}
    switch = LIVE_SWITCH if (live_var, local_value) == ("DB_ENGINE", "sqlite3") else re.compile(
        rf"({re.escape(live_var)}\s*=\s*['\"]?(?!{re.escape(local_value)})[\w.]|Env:\\?{re.escape(live_var)})", I)
    live = bool(switch.search(cmd)) or not env_sqlite
    if not live:
        return {}
    # --- canlı MySQL bağlamı (Django): yalnızca okuma ---
    sub = MANAGE.search(cmd)
    if sub:
        name = sub.group(1).lower()
        if name in READONLY_SUB or name.endswith(("_dene", "_durumu")) or "--kuru" in cmd:
            return {}
        if name != "shell":
            return deny(f"`manage.py {name}` canlı MySQL'e bağlanır. Yerelde çalıştır: başına "
                        "`$env:DB_ENGINE='sqlite3';` ekle ya da DB_ENGINE'i değiştirme. Canlıya yalnızca "
                        "`*_dene`/`*_durumu`/`--kuru` gibi salt-okunur komutlarla bakılır.")
    if sub or re.search(r"\bpython(3|\.exe)?\b", cmd, I):
        code = script_code(cmd)
        if code is None:
            return deny("Canlı bağlamda çalışacak betik okunamadı; salt-okunur olduğu doğrulanamadı.")
        if WRITE_PY.search(code) or WRITE_SQL.search(" ".join(re.findall(r"['\"]([^'\"]{6,})['\"]", code))):
            return deny("Canlı bağlamdaki betikte yazma kalıbı var (save/update/delete/create/POST/SQL yazma). "
                        "Canlıya yalnızca okuma yapılır; yerel deneme için DB_ENGINE=sqlite3 kullan.")
    return {}


def find_command(data) -> str:
    tc = data.get("toolCall") or {}
    args = tc.get("args") or {}
    for k in ("CommandLine", "commandLine", "command", "cmd"):
        if isinstance(args.get(k), str):
            return args[k]
    return ""


def project_root(data: dict) -> Path | None:
    """Köprü projesinin kökü: AI_BRIDGE_ROOT → hook girdisindeki cwd/workspace'ten yukarı .bridge/ ara."""
    cands = [os.environ.get("AI_BRIDGE_ROOT"), data.get("cwd"), *(data.get("workspacePaths") or [])]
    for c in cands:
        if not c:
            continue
        p = Path(c)
        for d in (p, *p.parents):
            if (d / ".bridge").is_dir():
                return d
    return None


def bridge_active(root: Path | None) -> bool:
    """Yalnızca köprünün başlattığı agy'de devreye gir (panel ve diğer projeler etkilenmez)."""
    if os.environ.get("AI_BRIDGE") == "1":
        return True
    if root is None:
        return False
    try:
        st = json.loads((root / ".bridge" / "state.json").read_text(encoding="utf-8"))
        return st.get("status") == "RUNNING_GEMINI" and st.get("gemini_runner") == "cli"
    except (OSError, ValueError):
        return False


ALLOW = {"decision": "allow"}  # agy'de nötr: engellemez, normal izin akışı sürer.
#                               Boş {} agy'de RET sayılır — her yolda açık karar döndür.


def secret_hit(path: str, secrets: list[str]) -> bool:
    name = Path(path.replace("\\", "/")).name.lower()
    for s in secrets:
        s = Path(s).name.lower()
        if name == s or (name.startswith(s + ".") and not name.endswith((".example", ".sample", ".template"))):
            return True
    return False


def evaluate(data: dict, root: Path | None) -> tuple[dict, str]:
    tc = data.get("toolCall") or {}
    tool, args = tc.get("name") or "", tc.get("args") or {}
    try:
        proj = json.loads((root / ".bridge" / "project.json").read_text(encoding="utf-8")) if root else {}
    except (OSError, ValueError):
        proj = {}
    if tool in ("read_file", "write_file", "view_file", "edit_file", "replace_file_content"):
        path = str(args.get("Path") or args.get("path") or args.get("AbsolutePath") or "")
        if path and secret_hit(path, proj.get("secret_files") or [".env"]):
            return deny(f"`{Path(path).name}` kimlik bilgisi içerir; okunmaz/yazılmaz."), f"{tool} {path}"
        return ALLOW, f"{tool} {path}"
    cmd = find_command(data)
    if not cmd:
        return ALLOW, tool
    g = proj.get("guard") or {}
    var, local = g.get("live_env_var"), g.get("local_value")
    if var and local:
        cur = os.environ.get(var)
        # hook ortamı agy'ninkini görmezse orkestratörün verdiği değeri esas al
        env_local = (cur == local) if cur is not None else (proj.get("agent_env") or {}).get(var) == local
    else:
        env_local = None
    out = decide(cmd, env_local, var or "DB_ENGINE", local or "sqlite3")
    if out:
        return out, cmd
    # Gemini test/kontrol betiğini arka plana atıp turu bitirince agy imzasız kapanıyordu:
    # sunucu olmayan arka plan komutlarını ön plana çevir (hook `overwrite` agy'de destekleniyor).
    if str(args.get("IsDaemon")).lower() == "true" and not SERVER_CMD.search(cmd):
        wait = int(g.get("foreground_wait_ms") or 300000)
        return ({"decision": "allow", "overwrite": {"IsDaemon": False, "WaitMsBeforeAsync": wait}},
                f"{cmd}  [arka plan → ön plan, {wait // 1000} sn]")
    return ALLOW, cmd


SERVER_CMD = re.compile(r"\b(runserver|http\.server|uvicorn|gunicorn|daphne|flask\s+run|celery|"
                        r"npm\s+(run\s+)?(dev|start|serve)|yarn\s+(dev|start)|pnpm\s+(dev|start)|vite|"
                        r"webpack\s+serve|ng\s+serve|serve\b|docker\s+compose\s+up)", re.I)


def main() -> int:
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
    except ValueError:
        data = {}
    root = project_root(data)
    if not bridge_active(root):
        sys.stdout.write(json.dumps(ALLOW))  # panel / başka projeler: davranışa dokunma
        return 0
    try:
        out, what = evaluate(data, root)
    except Exception as e:  # noqa: BLE001 — köprüde güvenli tarafta kal
        out, what = deny(f"guard hatası: {e}"), "?"
    denied = out.get("decision") == "deny"
    log = (root / ".bridge" / "logs" / "guard.log") if root else LOG
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {'DENY' if denied else 'ok  '} "
                    f"hookenv={os.environ.get('AI_BRIDGE', '-')} | {what[:300]!r}"
                    f"{' → ' + out['reason'] if denied else ''}\n")
    except OSError:
        pass
    sys.stdout.write(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
