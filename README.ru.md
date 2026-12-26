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
  4. Доменные карточки (`project_*.md`, `feedback_*.md`, `ref_*.md`) и канонические доки проекта (`docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md`) + `.claude/skills/verify/SKILL.md` — читаются точечно и лениво, по одному файлу под задачу. Формат «состояние, не дневник»: жёсткий лимит **<= 4096 байт / <= 80 строк**, устаревшее уходит в `docs/*_history.md` (по умолчанию не читается), в `MEMORY.md`/`HANDOFF.md` — только однострочная ссылка, без копипасты.
  5. Семантический поиск (`memrag`) по памяти и логам.
  6. Ограниченные заметки мастера (`masters/heavy-<PREFIX>.md` ≤ 3.5 КБ + автоархив `masters/history/*_history.md`).
  7. Снимок задачи исполнителя (`{repo}/HANDOFF.md` ≤ 3.5 КБ + `HANDOFF_history.md`).
  8. Хронологический аудит (`{repo}/PROJECT_LOG.md` и кросс-проектный `WORKLOG.md`, git-синхронизация).
- **Жизненный цикл 1M-контекстного окна (`ContextGuard.from_profile`):**
  - `1m_frontier` (по умолчанию, окно **1 000 000**): чекпоинты на **250k**, бесшовная ротация без амнезии на **800k** с автоархивацией заметок.
  - `1m_workhorse` (окно **1 000 000**): мягкое сжатие на **200k–256k**, ротация на **450k**.
  - `200k_compact` (опциональный профиль для компактных CLI): сохранение на **120k**, жёсткий порог **185k**.
- **Scout-разведка:** точечное чтение больших логов с верификацией цитат в пределах ±5 строк (~95% экономии контекста).
- **Детерминированные гейты качества и безопасности:** `UB-Mode` (TDD, AST-проверка длины функций ≤ 100 строк и цикломатической сложности CC ≤ 10; дублирование и mutation-тесты — отдельные опциональные гейты), независимый QA-ревьюер, сканер секретов без внешних зависимостей, реестр демонов и гарантированный teardown GPU-сессий.
- **Front-Loaded Intake, потолок бюджета и анти-ложные паузы:** если постановка расплывчата или без лимита — один короткий пакет вопросов ДО старта (цель + критерий «готово» + `approved_budget_usd` + ограничения) и фиксация в описании задачи. Внутри `approved_budget_usd` агенты не переспрашивают на `$0`-проверки и исправление своих ошибок. Стоп-триггеры — только деньги/платный прогон сверх лимита, удаление, внешний контакт, необратимый прод, смена назначенных моделей или новая цель верхнего уровня. Ложная пауза («делать ли этот `$0`-фикс?») разворачивается пушером автоматически (до 2 раз, с записью в лог), агент продолжает работу.
- **Шаблоны канонов и verify-скилла:** `templates/PRODUCT.md`, `templates/DESIGN.md`, `templates/SECURITY.md`, `templates/verify/SKILL.md`; лимит проверяется `python3 scripts/doc_budget.py` и тестами. Verify-скилл — быстрый end-to-end прогон (точечные тесты, `quality`, запуск/UI/diff/секреты) до независимого ревьюера, без тяжёлого полного сьюта.

## Быстрый старт и тесты

```bash
git clone https://github.com/e1-gen/e1gen-harness.git
cd e1gen-harness
pip install -e .
python3 -m unittest discover -s tests -v
python3 scripts/doc_budget.py   # лимит <= 4096 байт / <= 80 строк для шаблонов
```

```bash
agent-harness budget 300000                          # 1M frontier: чекпоинт (250k)
agent-harness budget 850000                          # 1M frontier: ротация (800k)
agent-harness budget 220000 --profile 1m_workhorse   # 1M workhorse: мягкое сжатие (200k)
agent-harness rotate "independent QA code review"    # подбор модели-ревьюера
agent-harness guard .                                # сканер утечек секретов
```

## Eval траекторий и тихая петля самоулучшения

- `ops/harness_eval.py` — 5 задач в изолированных worktree в режимах A (голый), B (один
  лениво выбранный канон + verify + tool guard) и C (все 4 MD вместе); локальная 6-этапная
  таблица ДО → ПОСЛЕ в `state/harness_eval_report.md` (`--fake` для офлайн-тестов,
  `--workers N` для реальных прогонов).
- `ops/harness_improve.py` — тихо превращает реальные утечки трассы и токенов в регресс-кейсы
  `ops/harness_eval_cases.jsonl`; `--dry-run` ничего не пишет, `--apply` обновляет локальный
  `state/harness_audit.md`; гейт принятия: независимый PASS + строгое улучшение метрик, иначе
  откат. Абляция проверяет, можно ли безопасно удалить старые MD-правила.
- Протокол: [docs/HARNESS_IMPROVEMENT_LOOP.md](docs/HARNESS_IMPROVEMENT_LOOP.md).

## Контур инцидентов: алерты и CVE-сторож

- `agent_harness/ops/alert_router.py` — журнал blocked/deduped, HTTP/диск/бэкапы,
  дедуп, батч алертов и эскалаций одному получателю одним сообщением за `--once`,
  `--resolve` закрывает протухшие журнальные алерты, `--resolve KEY` — конкретный
  алерт, `safe_excerpt` чистит секреты.
- `agent_harness/ops/cve_watch.py` — скан lock/manifest через OSV.dev, `first_seen_at`,
  напоминания каждые 24ч пока активно, дедуплицированный hook создания задач для
  CRITICAL и patched HIGH в активных репо, эскалация CRITICAL > 24ч / patched HIGH > 72ч.
- Получатели, сайты, корни, hook и пороги — через JSON конфиг и env; CLI:
  `agent-harness alerts`, `agent-harness cve-watch` или `python3 -m`.
- Подробно: [docs/INCIDENT_LOOP.md](docs/INCIDENT_LOOP.md).

## Лицензия

[MIT License](LICENSE).
