# ylmzsrht — AI Bridge (Claude ↔ Gemini Orkestratör & GUI)

Claude Code (`claude`) ve Google Antigravity (`agy` / Gemini) ajanlarını imza tabanlı, düşük maliyetli ve kontrollü bir döngüde birlikte çalıştıran yerel orkestratör, masaüstü kontrol merkezi ve slash skill paketi.

Yalnızca **Python 3.10+ standart kütüphanesi** (`tkinter` dahil) kullanır; harici Python paketi gerektirmez.

## Özellikler
- **Esnek Planlayıcı & Uygulayıcı seçimi:** Hem sol kartta (**Planlayıcı**) hem sağ kartta (**Uygulayıcı**) tek tıkla **Claude** veya **Gemini** seçilebilir (ör. *Opus Max* ile planlayıp *Sonnet* veya *Gemini* ile uygulatma).
- **Aile + Efor seçimi:** Gemini modelleri aileye göre gruplanır (`gemini-4-neon`, `gemini-4-hydrogen`, `gemini-4-carbon` vb.) ve alt açılır listeden efor seviyesi (`low`, `medium`, `high`, `xhigh`) seçilir.
- **Hazır profiller:** `Ekonomik`, `Dengeli`, `Ağır` ve tek tıkla `★ Opus Max → Sonnet`.
- **Akış kontrolü:** `Planı otomatik onayla`, `Gerekirse bana danış`, görev başı bütçe sınırı (`$`), açılır-kapanır `Gelişmiş Ayarlar`, çalışma klasörü seçici ve önceki görev geçmişi.
- **Canlı İzleme ekranı:** Durum şeridi, geçen süre sayacı, filtreli olay akışı (`Tümü / Mesajlar / Araçlar / Engeller`), renkli `Diff` görüntüleyici, renk kodlu `PLAN.md` ve `MEMORY.md` okuyucu ve tur ortasında `Model Değiştir`.
- **Güvenlik:** Uygulayıcı yerel ortamda çalışır; `git push`, `git merge`, `git rebase`, `ssh/scp` ve `.env` erişimi engellenir.

## Gereksinimler
- Windows (PowerShell 5.1+ / 7+) ve **Python 3.10+** (standart `tkinter` ile)
- Kullanılacak sağlayıcılara göre **Claude Code CLI (`claude`)** ve/veya **Antigravity CLI (`agy`)** kurulu ve oturum açılmış olmalıdır.

## Hızlı Kurulum (Windows / PowerShell)

### Seçenek 1 — Tek satırla doğrudan GitHub'dan kurulum
```powershell
irm https://raw.githubusercontent.com/Serhatylmz68/ylmzsrht/main/install.ps1 | iex
```

### Seçenek 2 — Klonlayarak kurulum
```powershell
git clone https://github.com/Serhatylmz68/ylmzsrht.git
cd ylmzsrht
.\install.ps1
```

Kurulum betiği:
1. Kodları `~/.ai-bridge-ylmzsrht/` altına kopyalar (güncellemelerde mevcut `models.json` ayarlarınızı korur).
2. Skill dosyalarını `~/.gemini/config/skills/ylmzsrht/` ve `~/.claude/skills/ylmzsrht/` altına kurar.
3. `~/.local/bin/` içine `ylmzsrht-bridge` ve `ylmzsrht-bridge-gui` kısayollarını ekleyip `PATH`'e tanımlar.
4. Yerel `claude` / `agy` yollarını ve modelleri bulmak için `discover` çalıştırır.

## Kullanım
- **Masaüstü penceresi (PowerShell):**
  ```powershell
  ylmzsrht-bridge-gui
  ```
- **Slash komutu (Claude Code / Antigravity):**
  `/ylmzsrht`, `/ylmzsrht durum`, `/ylmzsrht onayla`, `/ylmzsrht revize <not>`, `/ylmzsrht devam`, `/ylmzsrht dur`
- **CLI yardımı:**
  ```powershell
  ylmzsrht-bridge --help
  ```

## Lisans
MIT — ayrıntılar için [LICENSE](LICENSE) dosyasına bakın.
