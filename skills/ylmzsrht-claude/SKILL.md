---
name: ylmzsrht
description: AI Bridge — Claude (planlayıcı/kontrolcü) ile Google Antigravity Gemini'yi (uygulayıcı) imza tabanlı, düşük token'lı bir döngüde ortak çalıştırır; herhangi bir projede çalışır. Kullanıcı "/ylmzsrht" dediğinde ya da `/ylmzsrht onayla|revize|devam|durum|modeller|dur` yazdığında kullan.
---

# /ylmzsrht — AI Bridge (genel · Gemini / Claude uygulayıcı)

Kod ve model ayarları `~/.ai-bridge-ylmzsrht/` (orchestrator.py, launcher_gui.py, gemini_guard.py, models.json).
Görev verileri **çalışılan projenin** `<git kökü>/.bridge/` klasöründe (yalnızca yerel `.git/info/exclude` ile gizlenir; ekip reposuna girmez).
Komutları projenin klasöründen çalıştır: `ylmzsrht-bridge <komut>` ve `ylmzsrht-bridge-gui` (`~/.local/bin`). Bulunamazsa: `python "$HOME/.ai-bridge-ylmzsrht/orchestrator.py" <komut>`.

Sen (bu oturumdaki Claude) orkestratörü **çalıştırırsın**; plan/kontrol işini orkestratörün başlattığı ayrı `claude -p` süreçleri yapar. Uygulayıcı olarak pencereden **Gemini** veya **Claude** seçilebilir. Uygulayıcının işini sen yapma, `.bridge/` dosyalarını elle düzenleme.

## Alt komutlar

| Kullanıcı | Çalıştır |
|---|---|
| `/ylmzsrht` ya da `/ylmzsrht <görev>` | aşağıdaki "Başlatma" |
| `/ylmzsrht onayla` | `ylmzsrht-bridge approve` |
| `/ylmzsrht revize <not>` | `ylmzsrht-bridge revise --note "<not>"` |
| `/ylmzsrht devam` | `ylmzsrht-bridge next` (LOOP_DETECTED'da kullanıcı isterse `next --force`) |
| `/ylmzsrht durum` | `ylmzsrht-bridge status` |
| `/ylmzsrht modeller` | `~/.ai-bridge-ylmzsrht/models.json` profillerini özetle; istenirse `ylmzsrht-bridge discover` ve/veya `ylmzsrht-bridge config ...` |
| `/ylmzsrht dur` | `ylmzsrht-bridge stop` |
| `/ylmzsrht yanıt <metin>` | `ylmzsrht-bridge answer --text "<metin>"` (WAITING_USER; sonra `ylmzsrht-bridge wait`) |
| `/ylmzsrht danış aç` / `kapat` | `ylmzsrht-bridge config --ask-user on` / `off` (sonraki adımlardan itibaren) |
| `/ylmzsrht özet` | `ylmzsrht-bridge summary` |

## Başlatma — kontrol merkezi penceresi (sohbette parametre SORMA)

`/ylmzsrht` ya da `/ylmzsrht <görev>`: iki komutu **arka planda** başlat ve beklemeden dön (ikisi de Bash `run_in_background: true`):
1. `ylmzsrht-bridge-gui [--prefill "<görev metni>"]` — kontrol merkezi penceresi (sağda Gemini/Claude uygulayıcı seçimi)
2. `ylmzsrht-bridge wait --new` — pencereden başlatılacak görev bitince (ya da kullanıcıya soru düşünce) özet basıp çıkar → sana bildirim gelir
Kullanıcıya tek satır: "AI Bridge penceresi açıldı — görevi, görselleri ve ayarları (Plan: Detaylı / Kısa — yalnızca gerekli iş; Gerekirse bana danış) seçip Başlat'a bas; bitince sonucu buraya yazacağım."

## `wait` bildirimi gelince (sohbete son durumu SEN yazarsın)
- Çıktı `summary` biçimindedir (durum, dal, görevden beri commit'ler, değişen dosyalar, commit'lenmemiş değişiklikler, Claude'un son raporu). Kullanıcıya kısa ve sade özetle.
- **APPROVED** → ne yapıldığını, dalı ve commit'leri söyle; Claude raporundaki "merge öncesi doğrula" notlarını kendin salt-okunur doğrula (ör. `git show --stat <commit>`); korunan/istenmeyen dosya değişikliği (ör. `db.sqlite3`) varsa söyle. Sonra **merge + push işlemini kullanıcı onayıyla öner** (önce yerelde göster → kullanıcı onayı → merge + push). Onaysız merge/push YOK.
- **WAITING_USER** → soruyu aynen aktar; kullanıcı pencereden ya da burada yanıtlayabilir (`/ylmzsrht yanıt <metin>` → `ai-bridge answer --text "<metin>"`, uzun sürebilir → `run_in_background`). Ardından `ai-bridge wait` (–new OLMADAN) ile yeniden arka planda bekle.
- **ERROR / TIMEOUT / LOOP_DETECTED / MAX_ROUNDS_REACHED / STOPPED** → nedeni (status_note) ve seçenekleri söyle (pencerede Devam / Not ile devam / +1 tur); kullanıcı sürdürürse yine `ai-bridge wait` kur.
- `wait` 6 saatte zaman aşımına uğrar (çıkış 3) — kullanıcı görevi başlatmadıysa sessizce bırak.

Pencere kapanmaz; Başlat'tan sonra **izleme ekranına** geçer: kim ne yaptı (Claude/Gemini araç çağrıları, mesajlar, ⛔ engeller) canlı akar; plan özeti ve Onayla/Revize/Durdur/Devam/Not ile devam/Yeni görev düğmeleri oradadır. Orkestratör pencereden bağımsız çalışır (pencere kapansa da iş sürer; `ai-bridge-gui` yeniden açınca izlemeye döner). Görseller `.bridge/attachments/`'e kopyalanır; plan Claude'u onları Read ile açar.

Pencere açılamazsa (çıkış kodu 1): hatayı aktar; yedek akış `ai-bridge start --task "..." [--image yol]` (parametreleri kısa blokta sor), sonra KISA ÖZET'i göster ve `/ylmzsrht onayla` bekle.

## Sohbetten yönetim (pencereyle aynı komutlar)
- `onayla` → `ai-bridge approve` (cli'de uzun; `run_in_background`) · `devam` → `ai-bridge next` · Gemini'ye not: `ai-bridge next --note "..."` (imzasız kalan Gemini sohbeti aynen sürdürülür; plan yeniden yazılmaz).
- `runner=manual`: prompt panoya kopyalanır; kullanıcı Antigravity paneline yapıştırır; imza atılınca `devam`.
- Gemini imzasız kapanırsa orkestratör aynı sohbette 2 kez otomatik devam eder; yine olmazsa ERROR → `next --note "..."`.

## Gemini'nin yetkileri (cli modunda, `~/.gemini/config/hooks.json` → `gemini_guard.py`)
Yerelde tam yetkili; **merge/push/rebase, ssh/deploy, HTTP yazma, `.env` okuma yasak**; `git pull` yalnızca `--ff-only`. Projeye özel kurallar `.bridge/project.json`'da (ör. yerel SQLite ortam değişkenleri ve canlı veritabanına yalnızca okuma kuralları). Reddedilen komutlar `.bridge/logs/guard.log`'da.
**Merge ve push senin işin:** APPROVED sonrası değişiklikleri özetle; commit/merge/push işlemlerini projenin kurallarına uygun olarak ve yalnızca kullanıcı onayıyla yap.

## Sonuç durumlarında
`LOOP_DETECTED` / `MAX_ROUNDS_REACHED` / `TIMEOUT` / `ERROR`: `status_note`'u ve son MEMORY kaydını kısaca aktar, seçenekleri söyle (`next --force`, `config --max-rounds N`, `config --runner manual`, `revise`).

## Güvenlik
- `fable` gibi ek kredi yakan modeller ancak kullanıcı açıkça isterse `--allow-paid-credits` ile.
- `--dry-run` gerçek CLI çağırmaz; sınama içindir.
