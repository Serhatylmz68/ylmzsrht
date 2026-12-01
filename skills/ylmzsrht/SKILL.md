---
name: ylmzsrht
description: AI Bridge — Claude (planlayıcı/kontrolcü) ile Gemini'nin (uygulayıcı) imza tabanlı ortak çalışma akışı; herhangi bir projede. Kullanıcı "/ylmzsrht" dediğinde, `/ylmzsrht onayla|revize|devam|durum|modeller|dur` yazdığında veya `.bridge/NEXT_GEMINI_PROMPT.md` uygulanması istendiğinde kullan.
---

# /ylmzsrht — AI Bridge (Antigravity / Gemini tarafı)

Akış `ylmzsrht-bridge` komutuyla yürür (kod `~/.ai-bridge-ylmzsrht/`; yoksa `python "$HOME\.ai-bridge-ylmzsrht\orchestrator.py"`). Komutları projenin klasöründen çalıştır; görev verileri projenin `.bridge/` klasöründe.
Planı ve kontrolü Claude yapar; uygulayıcı olarak **Gemini veya Claude** seçilebilir.

> **Köprü seni otomatik başlattıysa** (görev `.bridge/NEXT_GEMINI_PROMPT.md`'den geldiyse / `AI_BRIDGE=1`): bu skill'deki `ylmzsrht-bridge` komutlarını ÇALIŞTIRMA — yalnızca NEXT_GEMINI_PROMPT talimatlarını uygula ve MEMORY.md'ye imza at. Aşağıdakiler yalnızca kullanıcının panelden elle yürüttüğü akış içindir.

## Alt komutlar

| Kullanıcı | Çalıştır |
|---|---|
| `/ylmzsrht` ya da `/ylmzsrht <görev>` | Parametre SORMA. Kontrol merkezi penceresini beklemeden aç: `Start-Process pythonw -ArgumentList "`"$HOME\.ai-bridge-ylmzsrht\launcher_gui.py`"" [--prefill ...]` (ya da `ylmzsrht-bridge-gui`). Pencere kapanmaz: görev + görseller + ayarlar (sağda Gemini / Claude uygulayıcı seçimi) → Başlat → canlı izleme, Onayla/Revize/Durdur/Devam/Not ile devam düğmeleri |
| `/ylmzsrht devam <not>` | `ylmzsrht-bridge next --note "<not>"` |
| `/ylmzsrht yanıt <metin>` | `ylmzsrht-bridge answer --text "<metin>"` (köprü kullanıcıya soru sorduysa) |
| `/ylmzsrht danış aç` / `kapat` | `ylmzsrht-bridge config --ask-user on` / `off` |
| `/ylmzsrht onayla` | `ylmzsrht-bridge approve` |
| `/ylmzsrht revize <not>` | `ylmzsrht-bridge revise --note "<not>"` |
| `/ylmzsrht devam` | `ylmzsrht-bridge next` |
| `/ylmzsrht durum` | `ylmzsrht-bridge status` |
| `/ylmzsrht modeller` | `~/.ai-bridge-ylmzsrht/models.json` özeti; istenirse `ylmzsrht-bridge discover` / `ylmzsrht-bridge config ...` |
| `/ylmzsrht dur` | `ylmzsrht-bridge stop` |

## Sıra sende olduğunda (runner = manual)

`ai-bridge status` `WAITING_GEMINI_MANUAL` diyorsa ya da kullanıcı NEXT_GEMINI_PROMPT'u uygulamanı isterse:
1. `.bridge/NEXT_GEMINI_PROMPT.md`'yi oku ve talimatlarını eksiksiz uygula (önce `.bridge/PLAN.md`; `[KRİTİK]` maddeler zorunlu). `.bridge/project.json`'daki notlara uy.
2. `.bridge/` altında yalnızca `MEMORY.md` ve (persistent modda) `gemini_rolling_context.md` dosyalarına yaz.
3. Yerelde serbestsin; **merge / push / rebase yapma** (Claude yapar), canlı sistemlere yalnızca okuma isteği gönder, `.env` okuma.
4. Bitince `.bridge/MEMORY.md` SONUNA prompt'taki kaydı ve imza bloğunu ekle (`TURN_ID` birebir aynı, imza dosyadaki son şey).
5. Ardından `ai-bridge next` çalıştır ve sonucu özetle. Sonuç `FIX_REQUIRED` / `QUESTION_FOR_GEMINI` ise yeni `NEXT_GEMINI_PROMPT.md` üretilmiş olur — kullanıcı onaylarsa 1. adımdan devam et.

## Kurallar
- İmzayı yalnızca iş gerçekten bitince at; dosya izleme / bekleme döngüsüne girme.
- `.bridge/state.json`, `PLAN.md`, `DASHBOARD.md` dosyalarını elle değiştirme.
