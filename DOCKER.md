# Docker Compose

Корневой `compose.local.yml` поднимает полный локальный стек модульного
монолита:

- `postgres` — PostgreSQL 16;
- `redis` — Redis 7 с AOF;
- `backend-migrate` — одноразовый `alembic upgrade head`;
- `backend-http` — FastAPI HTTP/BFF на host-порту `8100`;
- `backend-grpc` — gRPC на host-порту `51051`;
- `worker` — Dramatiq workers для no-show и billing reconciliation;
- `meter-worker` — периодический meter для server-owned/V1-сессий;
- `scheduler` — постановка периодических задач;
- `kafka` и `kafka-v2-topics` — локальный Kafka KRaft и создание V2 topics;
- `kafka-ui` — read-only просмотр топиков, consumer groups и лага Kafka;
- `v2-client-facts`, `v2-server-outbox`, `v2-confirmed-analytics` — приём и доставка V2 Kafka-событий;
- `otel-collector`, `prometheus`, `loki`, `tempo`, `pyroscope`, `alloy`, `grafana` — локальная наблюдаемость;
- `frontend` — production Vite build, который nginx отдаёт на host-порту `3100` и
  проксирует `/api` в `backend-http`.

Для локального подключения host-порты по умолчанию такие: PostgreSQL `55432`,
Redis `56379`, HTTP `8100`, gRPC `51051`, frontend `3100`, Pyroscope `4040`,
Kafka UI `3301`. Внутри Docker-сети PostgreSQL и Redis остаются на `5432` и `6379`, backend — на
`8100` и `51051`, Pyroscope — на `4040`.

Для лимита входа HTTP backend доверяет адресу клиента только прокси из
`--forwarded-allow-ips`: локально — встроенному nginx в Compose, в deploy — IP
встроенного frontend-nginx и адресу хоста `HUBSHELL_BIND_HOST`, где слушает
edge-nginx. Клиенты из LAN с других адресов не считаются доверенными.
Встроенный nginx заменяет входящий `X-Forwarded-For` адресом своего TCP-клиента.
Если перед ним стоит ещё один reverse proxy, настройте `set_real_ip_from` только
на адрес этого прокси и передачу адреса клиента; иначе все пользователи за ним
разделят один лимит. Не выставляйте backend напрямую в интернет.

Встроенный nginx пропускает тело запроса до 5 МиБ (5 242 880 байт)
на `/api/v1/workstation-groups/{group_id}/wallpaper`. Ограничения остальных
маршрутов не меняются. Обои отправляются исходным JPEG/PNG, без multipart.
После изменения конфига локальный образ frontend нужно пересобрать; на
TrueNAS/Dockhand — развернуть согласованные образы frontend и backend из одного
выпуска. Если перед стеком стоит внешний reverse proxy, настройте для этого
маршрута его лимит тела не ниже 5 242 880 байт и проверьте загрузку через него.

## Запуск

Выполняйте команды из корня клона.

```bash
cp .env.example .env
docker compose -f compose.local.yml up -d --build
docker compose -f compose.local.yml ps
```

После запуска:

- web: <http://127.0.0.1:3100>;
- HTTP health: <http://127.0.0.1:8100/health/ready>;
- Grafana: <http://127.0.0.1:3300> (Explore → Pyroscope);
- Pyroscope UI: <http://127.0.0.1:4040>;
- Kafka UI: <http://127.0.0.1:3301>;
- gRPC: `127.0.0.1:51051`.

Kafka UI (`kafka-ui`) предназначен только для просмотра топиков, consumer groups
и лага. Кластер подключён read-only: создавать/удалять топики и публиковать
сообщения нельзя. Порт публикуется только на bind-host. Для SSH-туннеля
локальный конец — `127.0.0.1:3301`, удалённая цель — фактический bind-host
сервера (по умолчанию `127.0.0.1`, при `HUBSHELL_BIND_HOST=192.168.0.21` —
`192.168.0.21:3301`), например `ssh -L 3301:<bind-host>:3301 <server>`. Он не
заменяет метрики и алерты Grafana.

`backend-http` непрерывно отправляет CPU-профили в локальный Pyroscope. Имя
приложения по умолчанию — `gameclub-backend-http`, частота — 100 samples/s;
профили памяти выключены. Параметры можно переопределить через
`GAMECLUB_PYROSCOPE_APPLICATION_NAME` и `GAMECLUB_PYROSCOPE_SAMPLE_RATE`.
Pyroscope хранит данные в named volume `gameclub-pyroscope-data`.

Для Windows-клиентов из private LAN backend публикуется на LAN-интерфейсах.
При необходимости ограничить его только loopback укажите в `.env`
`GAMECLUB_BIND_HOST=127.0.0.1`. Для обычного LAN deployment используйте:

```dotenv
GAMECLUB_BIND_HOST=0.0.0.0
GAMECLUB_HTTP_PORT=8100
GAMECLUB_GRPC_PORT=51051
```

После изменения переменных пересоздайте нужные сервисы; для единой пересборки
всего стека используйте:

```bash
docker compose -f compose.local.yml up -d --build
docker compose -f compose.local.yml ps
```

В `PORTS` должны появиться `0.0.0.0:8100->8100/tcp` и
`0.0.0.0:51051->51051/tcp`. Разрешите эти порты только для private network в
firewall; не публикуйте их в Интернет.

Dev-оператор берётся из `.env`: по умолчанию `operator` / `change-me-locally`.
Эти значения предназначены только для локальной разработки.

Миграции запускаются отдельным контейнером до backend-сервисов. Код и весь стек
пересобираются одной командой из корня репозитория:

```bash
docker compose -f compose.local.yml up -d --build
```

Логи и остановка:

```bash
docker compose -f compose.local.yml logs -f backend-http
docker compose -f compose.local.yml down
```

`docker compose -f compose.local.yml down` сохраняет named volumes. Для полного сброса локальной базы
и Redis используйте только осознанно:

```bash
docker compose -f compose.local.yml down -v
```

Это dev-compose. Для закрытого private-LAN production нужны secret storage,
непредсказуемые credentials, backup/restore и отдельные deployment policies;
TLS/reverse proxy обязательны только при внешнем доступе к backend.
Windows-клиент подключается к опубликованному host-порту gRPC `51051`, а не к
имени `backend-grpc` из Docker-сети. Host-порты можно переопределить через
`GAMECLUB_FRONTEND_PORT`, `GAMECLUB_BIND_HOST`, `GAMECLUB_HTTP_PORT`, `GAMECLUB_GRPC_PORT`,
`GAMECLUB_POSTGRES_PORT`, `GAMECLUB_REDIS_PORT`, `GAMECLUB_PYROSCOPE_PORT` и
`GAMECLUB_KAFKA_UI_PORT` в `.env`.


## Серверное развёртывание

`compose.local.yml` собирает приложение из исходников для Linux-разработки;
`compose.deploy.yml` запускает опубликованные образы, без build/extends/специальных YAML-тегов.
Файл в Dockhand: `compose.deploy.yml`, ветка `main`, имя стека/проекта `hubshell`.
Feature-ветки проходят проверки pull request; выпуск собирается после попадания в main.
Три `HUBSHELL_*_IMAGE` берутся из подписанного images.env одного выпуска (digest-ссылки).
Автообновление всего парка включается только после Windows pilot и общего CD barrier.

```bash
docker compose --env-file /path/to/secrets/stack.env -f compose.deploy.yml up -d
docker compose --env-file /path/to/secrets/stack.env -f compose.deploy.yml ps
python3 scripts/check-compose.py
```

`HUBSHELL_BIND_HOST` задаёт LAN IP, по умолчанию 127.0.0.1. Порты:
`HUBSHELL_FRONTEND_PORT=3100`, `HUBSHELL_HTTP_PORT=8100`,
`HUBSHELL_GRPC_PORT=51051`, `HUBSHELL_STEAM_GUEST_PORT=8200`,
`HUBSHELL_BIND_HOST:3301` (Kafka UI, read-only; SSH-туннель
`ssh -L 3301:<bind-host>:3301 <server>` на локальный `127.0.0.1:3301`).
Базы, Redis, Kafka и observability наружу не публикуются.
Секреты хранятся вне Git; локальные значения .env.example не являются серверными.

При первом запуске hubshell создаются новые hubshell_* volumes. Данные прежнего
тестового стека не переносятся. Пользователь подключит отдельно свои volumes
с существующей клиентской базой и ПК. До подключения нужно остановить писателей
и проверить совместимость схем/образов и backup; volumes не удаляются.
Локальный проект gameshell оставлен для сохранения Linux developer volumes.

### Штатный maintenance-режим

Обычный CD (`scripts/deploy-release.py` без live-флагов, либо `--independent`)
остаётся штатным: он останавливает приложения до резервирования БД и миграции и
дважды проверяет отсутствие активных сессий `gaming_sessions` (до остановки и
после), плюс маркер `migration-started.json` защищает повтор незавершённой миграции.
Если есть активные игры, деплой отклоняется до изменений.

### Live-развёртывание (выключено по умолчанию)

Live-путь включается только явно: `HUBSHELL_LIVE_DEPLOY=1` плюс `--prepare-live`
или `--live` с обязательным `--release-id` в `scripts/deploy-release.py`
(флаги `--independent`, `--live`, `--prepare-live` взаимно исключительны; тот же
режим передаётся из `scripts/run-requested-deployment.py`). Без этих условий
любой live-вызов отклоняется до команд. `compose.live.yml` подключается только
live-путём поверх `compose.deploy.yml`; базовые app-сервисы при этом остановлены
CD, поэтому публичные порты должны быть свободны. Общие PostgreSQL, Redis,
Kafka, тома и observability берутся из базового Compose.

Архитектура:

- `edge-proxy` (HAProxy) владеет публичными портами `8100` (HTTP), `3100`
  (frontend), `51051` (gRPC TCP/HTTP/2 pass-through) и `8200` (steam-guest).
  Admin-сокет доступен только на `127.0.0.1:$HUBSHELL_LIVE_ADMIN_PORT`
  (по умолчанию `8404`; в изолированной сети `live-admin` — `172.30.254.2:8404`).
  Конфиг рендерится из шаблона `deploy/live/haproxy.cfg` скриптом
  `deploy/live/entrypoint.sh` по активному слоту из тома `hubshell-live-proxy`.
- Два слота приложений `-a`/`-b` (`backend-http-*`, `backend-grpc-*`,
  `frontend-*`, `steam-guest-server-*` и фоновые обработчики `worker-*`,
  `analytics-worker-*`, `meter-worker-*`, `scheduler-*`, `v2-*-*`).
  `frontend-slot.conf` проксирует `/api` только в свой `operator-api` и доверяет
  `X-Forwarded-For` лишь адресам прокси в `operator-proxy-a/b`, не клиентам LAN.
- Для долгоживущих gRPC-каналов в live-слотах задано
  `GAMECLUB_GRPC_MAX_CONNECTION_AGE_MS=1800000`: сервер шлёт GOAWAY, клиент
  штатно переподключается к новому слоту.

Подготовка один раз в окно обслуживания (`--prepare-live`): обе проверки
отсутствия активных сессий, бэкапы обеих БД с проверкой restore, остановка
legacy-приложений, `backend-migrate`, поднятие слота `a` и `edge-proxy`, запись
`live-state.json` (`slot`, `release_id`, `images`, `env_sha256`, `infra_images`,
`topics`, `db_revision`).

При `--live` ветка выбирается по активным сессиям
(`gaming_sessions WHERE status = 'active'`). Незавершённая live-операция или
восстановление сначала доводится прежним live-путём и в обслуживание не попадает.

Если активные сессии есть, CD запускает rolling-путь `update_live`. До команд он
проверяет подписанную пару N−1→N через `validate_live_pair`, неизменность схемы
БД (`alembic_version`), V2-топиков, инфраструктурных образов и SHA-256 env-файла
с подготовки; при несовместимости пары `MaintenanceBlocked` печатает точную
причину и даёт код выхода 3. Rolling-путь снимает бэкапы без остановки N−1,
поднимает новый слот только с веб-процессами, проверяет readiness
(`/health/ready`, gRPC health, frontend, steam-guest, V2-зависимости), меняет
веса на прокси без его пересоздания, затем передаёт фоновые обработчики (старые
останавливаются с graceful timeout, `scheduler` не работает в двух слотах
одновременно) и сверяет множество активных `gaming_sessions` до/после. Фазы
фиксируются в `live-operation.json`.

Если активных сессий нет, CD выполняет обслуживание в live-топологии
(`maintenance_live`): проверяет отсутствие сессий до и после остановки
`edge-proxy` и всех сервисов слотов `a`/`b`, при гонке поднимает ранее
работавшие сервисы, переименовывает старый `job/live-backups`, делает бэкапы
обеих БД с проверкой restore, пишет маркер `job/live-migration-started.json`,
выполняет `backend-migrate`, сверяет ревизию БД с целевым образом, выполняет
`steam-guest-init`, записывает активный слот `a` в volume прокси, поднимает
`edge-proxy` и слот `a`, проверяет readiness, маршруты прокси, фоновые
обработчики и smoke. Обслуживание допускает смену ревизии БД, V2-топиков,
env/config и инфраструктуры. `live-state.json` переписывается на `slot: a`,
новые `release_id`, `images`, `db_revision`, `topics`, hashes и `draining: null`;
пишутся `live-stage.json` и завершённая `live-operation.json`. Ошибка до маркера
возвращает ранее работавшие сервисы. После маркера схема и дамп не откатываются,
поднятые новые сервисы останавливаются, а маркер блокирует повтор до ручной
проверки.

Ограничения и отказы: `force` нет. Незавершённая миграция, другой release или
незавершённая операция, параллельный слот, несовпадение схемы/топиков/инфраструктуры/env
в rolling-ветке или нехватка места (минимум 5 ГиБ) дают отказ до `pull/stop/up`; недоступность
admin-сокета прокси прерывает переключение. Пока старый слот в `draining`,
следующий релиз заблокирован: освобождение по `scur = 0` по всем backend прокси
(`show stat` через admin-сокет) и остановка слота выполняются перед началом
нового деплоя.

Откат:

- До переключения трафика (сбой готовности): новый слот остановлен, N−1 и
  маршруты не тронуты.
- После переключения (включая записи на N): маршруты и фоновые обработчики
  возвращаются на N−1; новый веб-слот остаётся в `draining` для открытых
  каналов N. Дамп поверх новых записей не восстанавливается, схема БД
  автоматически не откатывается; принятые записи сохраняются. Повторный
  live-деплой после `draining` возможен только после освобождения слота.
- Ручной откат схемы или образа — только в maintenance-окно. Live выключается
  снятием `HUBSHELL_LIVE_DEPLOY`; текущий слот продолжает работать. Возврат к
  штатной single-slot схеме — тоже только maintenance-окно: остановить
  live-слоты и `edge-proxy`, поднять базовые сервисы тем же выпуском; тома и БД
  не удалять.

Предупреждение: реальные проверки HAProxy/Compose с PostgreSQL и Kafka, а также
native Windows-клиент N−1 с долгоживущими каналами ещё не проведены; до этого
live-режим не включать. Observability в live-слоте: Prometheus находит активные
сервисы и слоты через DNS SD по базовым именам и вариантам `-a`/`-b`.
