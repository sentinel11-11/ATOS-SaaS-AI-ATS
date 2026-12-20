# ATS · рабочий кабинет закрытой беты 0.3

Исполняемый проект исходящего дозвона: FastAPI, PostgreSQL, React/TypeScript и независимые worker-процессы. Подготовлен по аудиту загруженного legacy ATS; код legacy не скопирован в новый runtime.

**Статус:** рабочий контур с отдельными PostgreSQL/systemd пространствами, React UI и интеграциями МегаФон ВАТС, Asterisk/Multicom и amoCRM. Новые кампании используют только реальные провайдерские маршруты; live UAT и проверка сетевых доступов выполняются на целевом сервере.

## Документы

1. [Полный аудит](docs/AUDIT_RU.md) — архитектура, зависимости/циклы, критические находки, мёртвый код и долг с координатами исходных файлов.
2. [Целевая архитектура](docs/ARCHITECTURE_RU.md) — слои, схема, транзакции, воркеры, tenancy и auth.
3. [Roadmap из 7 фаз](docs/ROADMAP_RU.md) — файлы, проверки, риски и rollback.
4. [Примеры рабочего кода](docs/EXAMPLES_RU.md) — Pydantic/API, транзакция кампании, retry worker.
5. [Миграция и Strangler Fig](docs/MIGRATION_RU.md) — SQLite backup, mapping, ownership, cutover без обрыва текущих разговоров.
6. [Runbook беты](docs/BETA_RUNBOOK_RU.md) — запуск и подключение вашего профиля МегаФон/Мультиком/amoCRM.
7. [Перенесённые функции и ограничения](docs/FEATURE_PARITY_RU.md) — соответствие старой версии, реальные действия и границы.
8. [Обновление установленной беты](docs/WORKSPACE_UPDATE_RU.md) — backup, миграции и импорт рабочей SQLite.
9. [Результаты проверки](docs/VALIDATION_RU.md) — что действительно запускалось и что не проверено.
10. [Предпродакшен через SSH](docs/PREPROD_SSH_RU.md) — изолированная выкладка рядом с legacy ATS и безопасное обновление.
11. [Проверка preprod-кандидата](docs/PREPROD_VALIDATION_RU.md) — актуальные backend/frontend/browser/smoke результаты и границы live UAT.
12. [Текущее состояние по ТЗ 1.0](docs/CURRENT_STATE_RU.md) — проверки фазы 0 от 21.11.2026, воспроизводимые команды и открытые условия приёмки.
13. [Настройка Мультикома](docs/MULTICOM_SETUP_RU.md) — профиль AMI, права проверки PJSIP endpoint, подтверждение пула и одиночный тест из ATOS.
14. [Разговор через личный телефон менеджера](docs/MOBILE_CALLBACK_RU.md) — установка callback, два внешних плеча, подтверждение клавишей 1 и проверка разговора.
15. [Рабочая архитектура ATOS и amoCRM](docs/AMO_TELEPHONY_ARCHITECTURE_RU.md) — план от 22.11.2026 для `omkr.amocrm.ru`, до семи менеджеров, WebRTC и личных телефонов; общее ядро, авторизация, ресурсы и приёмка.
16. [Интерфейс RATS v9](docs/RATS_V9_UI_RU.md) — макеты администратора и оператора, динамические состояния, личные данные и установка обновления.

## Быстрый старт

Нужны Python 3.12, uv, Node 24/npm и Docker. Существующую рабочую копию используйте напрямую: отдельный Git worktree для cloud task не нужен.

```bash
cd /workspace/ATOS-SaaS-AI-ATS
bash scripts/install-dev.sh
source scripts/dev-env.sh
.venv/bin/python -m ats.cli bootstrap --name 'Бета' --login admin
bash scripts/start-dev.sh
```

Bootstrap попросит пароль скрыто и выдаст tenant UUID. На этой машине установка уже выполнена; production-аккаунт и пароль автоматически не создавались. `start-dev.sh` поднимает API и четыре worker-процесса. Самостоятельная проверка: `curl --fail http://127.0.0.1:8000/health/ready`.

Для локального интеграционного прогона используйте HTTP/AMI smoke ниже. Для реальных интеграций используйте [профиль](deploy/beta-profile.env.example). Кампания требует настроенного маршрута, tenant binding и разрешённого направления. `ATS_AMOCRM_TOKEN` поддерживается напрямую. Секреты храните вне Git.

## Проверки

```bash
# Создать отдельную disposable PostgreSQL DB для тестов.
docker exec atos-dev-postgres createdb -U postgres ats_test
source scripts/dev-env.sh
export ATS_TEST_DATABASE_URL="postgresql+psycopg://postgres@/ats_test?host=$(pwd)/.runtime/pgsocket"
.venv/bin/pytest
.venv/bin/ruff check src tests scripts migrations
npm --prefix frontend test
npm --prefix frontend run build
```

Если `ats_test` уже существует, `createdb` повторять не нужно. Tests требуют префикс ats_test и удаляют строки только в этой disposable DB. Не подставляйте production DATABASE_URL.

HTTP + separate-process smoke:

```bash
docker exec atos-dev-postgres createdb -U postgres ats_smoke
ATS_DATABASE_URL="postgresql+psycopg://postgres@/ats_smoke?host=$(pwd)/.runtime/pgsocket" .venv/bin/alembic upgrade head
ATS_DATABASE_URL="postgresql+psycopg://postgres@/ats_smoke?host=$(pwd)/.runtime/pgsocket" \
ATS_PUBLIC_ORIGIN=http://127.0.0.1:8017 ATS_SECURE_COOKIES=false ATS_WORKER_POLL_SECONDS=.1 \
.venv/bin/python scripts/smoke.py
ATS_DATABASE_URL="postgresql+psycopg://postgres@/ats_smoke?host=$(pwd)/.runtime/pgsocket" \
.venv/bin/python scripts/check-database.py
```

Данные smoke синтетические. Скрипт запускает локальный AMI TCP-стенд и пять отдельных процессов, проходит проверки допуска маршрута Мультикома и проверяет завершение звонка в журнале. Параметры подключения дочерних процессов указывают на loopback-стенд. Результат сохраняется в `artifacts/http-smoke.json`. `check-database.py` проверяет восстановление в отдельную базу и откат последней миграции с повторным upgrade, затем сравнивает содержимое таблиц и удаляет временную копию. Отчёт сохраняется в `artifacts/database-check.json`.

## Возможности версии 0.2

Восстановлены 12 основных разделов кабинета: дашборд, контакты/базы/CSV-XLSX, кампании, подробный журнал звонков, пул Caller ID, операторы/очередь, сценарии, чёрный список/жалобы, отчёты, пользователи, настройки и логи. Есть входящий журнал, перенос истории SQLite, повтор ошибочных попыток, tenant-scoped аудит, корреляция ошибок по request_id, записи и отзываемые ссылки на одну запись.

Телефония и CRM работают через независимые воркеры. Добавлены локальный AGI для русской озвучки/DTMF и перевода на внутренний PJSIP endpoint, резервирование оператора, фоновое прикрепление записей, amoCRM contacts/tasks/calls и фоновые справочники. Реальные операторы и аудиотракт требуют live UAT: эти возможности остаются выключенными по умолчанию.

Полного совпадения всех legacy-функций ещё нет: точный статус каждого блока и оставшиеся функции перечислены в [матрице переноса](docs/FEATURE_PARITY_RU.md). Это исполняемая закрытая бета, не публичный production SaaS. Unknown не повторяется автоматически; архивирование не удаляет историю. Ключи провайдеров остаются в защищённой конфигурации сервера.

Репозиторий проекта: https://github.com/sentinel11-11/ATOS-SaaS-AI-ATS. Публикация облачной среды и production deployment выполняются отдельно от отправки исходников в GitHub.
