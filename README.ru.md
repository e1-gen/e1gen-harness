# e1gen-harness

**Боевой фреймворк автономной мультиагентной разработки (1M-контекст · 8-слойная память · независимый QA-контур)**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9+-blue.svg)](https://www.python.org/downloads/)
[![Quality Gate: UB-Mode](https://img.shields.io/badge/Quality%20Gate-UB--Mode%20Passed-brightgreen.svg)](docs/UB_MODE.md)

`e1gen-harness` — лёгкий zero-dependency харнес, на котором в продакшене работают 20+ автономных репозиториев и мастер-агентов. Решает ключевые проблемы длинных агентных сессий: **потерю контекста при сжатиях и ротациях, перерасход токенов и GPU, самоодобрение сломанного кода, утечку секретов и зомби-процессы**.

---

## Архитектура

- **3-уровневая автономная иерархия:** Демиург (кросс-проектный архитектор) → Мастера проектов (автономные бэклоги и критерии приёмки) → Чистые исполнители (новая сессия на задачу) → **Независимый ревьюер (`Author != QA`, `done` только после `VERDICT: PASS`)**.
- **8-слойная персистентная память без потери контекста:**
  1. Master-карта (`CLAUDE.md` / `AGENTS.md`) с жёстким лимитом размера.
  2. Правила репозитория (`{repo}/AGENTS.md`).
  3. Индекс-маршрутизатор (`MEMORY.md`).
  4. Доменные карточки (`project_*.md`, `feedback_*.md`, `ref_*.md`) — читаются точечно.
  5. Семантический поиск (`memrag`) по памяти и логам.
  6. Ограниченные заметки мастера (`masters/heavy-<PREFIX>.md` ≤ 3.5 КБ + автоархив `masters/history/*_history.md`).
  7. Снимок задачи исполнителя (`{repo}/HANDOFF.md` ≤ 3.5 КБ + `HANDOFF_history.md`).
  8. Хронологический аудит (`{repo}/PROJECT_LOG.md` и кросс-проектный `WORKLOG.md`, git-синхронизация).
- **Жизненный цикл 1M-контекстного окна (`ContextGuard.from_profile`):**
  - `1m_frontier` (по умолчанию, окно **1 000 000**): чекпоинты на **250k**, бесшовная ротация без амнезии на **800k** с автоархивацией заметок.
  - `1m_workhorse` (окно **1 000 000**): мягкое сжатие на **200k–256k**, ротация на **450k**.
  - `200k_compact` (опциональный профиль для компактных CLI): сохранение на **120k**, жёсткий порог **185k**.
- **Scout-разведка:** точечное чтение больших логов с верификацией цитат в пределах ±5 строк (~95% экономии контекста).
- **Детерминированные гейты качества и безопасности:** `UB-Mode` (TDD, цикломатическая сложность CC ≤ 10, 0 дубликатов), независимый QA-ревьюер, сканер секретов без внешних зависимостей, реестр демонов и гарантированный teardown GPU-сессий.

## Быстрый старт и тесты

```bash
git clone https://github.com/e1-gen/e1gen-harness.git
cd e1gen-harness
pip install -e .
python3 -m unittest discover -s tests -v
```

```bash
agent-harness budget 300000                          # 1M frontier: чекпоинт (250k)
agent-harness budget 850000                          # 1M frontier: ротация (800k)
agent-harness budget 220000 --profile 1m_workhorse   # 1M workhorse: мягкое сжатие (200k)
agent-harness rotate "independent QA code review"    # подбор модели-ревьюера
agent-harness guard .                                # сканер утечек секретов
```

## Лицензия

[MIT License](LICENSE).
