# Lessons

- 2026-04-20: `[role='main']` auf Google Sites enthält nur den Titel, nicht den Seiteninhalt → Korrekter Selector ist `div[jsname='ZBtY8b']` mit `<section>`-Elementen
- 2026-04-20: `input()` funktioniert nicht in nicht-interaktiven Shells (z.B. Claude Code `!` prefix) → `page.pause()` mit Playwright Inspector verwenden
- 2026-04-20: URL-encoded Umlaute (`%C3%B6`) und Klartext (`ö`) führen zu Duplikaten → `unquote()` für URL-Normalisierung verwenden
- 2026-04-20: Google Sites rendert Inhalte lazy nach `networkidle` → `wait_for_function()` mit Check auf tatsächlichen Text-Content verwenden
