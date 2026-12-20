# TASK-66 — раздача модуля Alloy через import.http

Статус: `in_progress` (локальная реализация готова, Windows-пилот открыт).
Источник задачи: TASK-66 в YouGile.

Цель: один модуль `win-client/deploy/alloy/hubshell.alloy` отдаётся с nginx
`client-loki-push` по HTTP и подключается на Windows-ПК через `import.http`.
Локальный `config.alloy` на ПК — короткая постоянная обёртка с `host` из
`COMPUTERNAME`.

## Решения

- Модуль оборачивает финальный `pc9.alloy` (включая вложенный
  `declare "update_allowlist"`) в `declare "hubshell"` с аргументами
  `host`, `client_log_path`, `startup_log_path`; все метки `host` берут
  `argument.host.value`.
- Локальная обёртка `config.alloy.example` использует `import.http` с
  `poll_frequency = "5m"`, `host = sys.env("COMPUTERNAME")` и передаёт пути
  из env-переменных TASK-63.
- `compose.deploy.yml` монтирует в nginx каталог
  `win-client/deploy/alloy` read-only, чтобы обновление файла на сервере
  подхватывалось без пересоздания контейнера. Nginx отдаёт только точный
  `/alloy/hubshell.alloy`; остальные файлы каталога дают 404.
- `location = /alloy/hubshell.alloy` разрешает только `192.168.0.0/24`,
  только `GET`/`HEAD`, `access_log off`.
- Для opt-in MDM модуль экспортирует `events_input`; `pc9-mdm.alloy.example`
  дописывается в локальный `config.alloy` и ссылается на
  `hubshell.hubshell.default.events_input`.
- Удалены все 9 per-PC копий, включая ошибочный дубль `vip3.alloy` для PC3.

## Сделано (2026-12-20)

- `deploy/observability/client-loki-push.conf`, `compose.deploy.yml` —
  раздача модуля через nginx и read-only volume каталога.
- `win-client/deploy/alloy/hubshell.alloy` — единый модуль на базе финального
  `pc9.alloy`, с аргументами `host`/пути и экспортом `events_input`.
- `win-client/deploy/alloy/config.alloy.example` — локальная обёртка.
- `win-client/deploy/alloy/pc9-mdm.alloy.example` — opt-in MDM через экспорт.
- Удалены `pc1.alloy`, `pc2.alloy`, `pc3.alloy`, `pc4.alloy`, `pc6.alloy`,
  `pc7.alloy`, `pc8.alloy`, `pc9.alloy`, `vip3.alloy`.
- `win-client/deploy/alloy/check_pipeline.py` — проверка модуля, обёртки,
  MDM-примера, отсутствия per-PC файлов, `alloy validate` модуля и обёртки с
  `import.http` через локальный HTTP-сервер; существующие тесты конвейера
  работают от модуля.
- `win-client/deploy/alloy/README.md` — порядок применения, ограничения и
  диагностика.

Проверки на Linux:

- `python3 win-client/deploy/alloy/check_pipeline.py
  /home/danil/.cache/issue38-tools/alloy-linux-amd64` — OK;
- `alloy validate win-client/deploy/alloy/hubshell.alloy` (v1.23.0) — exit 0;
- `python3 -m py_compile win-client/deploy/alloy/check_pipeline.py` — OK;
- `yaml.safe_load(compose.deploy.yml)` и `nginx -t` с временной обёрткой — OK;
- `git diff --check` — чисто.
- `graphify update .` не запускался: команды нет в PATH.

## Осталось (Windows-пилот)

- Выложить обновлённый `compose.deploy.yml` и `client-loki-push.conf` на NAS,
  проверить `curl` из LAN и вне LAN, `GET`/`HEAD`/`POST`, отсутствие записей
  `access_log` и обновление файла без пересоздания контейнера.
- На пилотном ПК заменить локальный `config.alloy`, задать env-пути, проверить
  метку `host` из `COMPUTERNAME`, свежие записи в Loki, обновление модуля без
  перезапуска Alloy, недоступный/битый модуль.
- Проверить сброс позиций/закладок `windowsevent` после смены ID компонентов:
  нет потери и дублей; затем перевести остальные ПК.
