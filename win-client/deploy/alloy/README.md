# Диагностика HubShell в Loki

Конфиг передаёт по доверенной LAN только сформированные строки. Сырые
события, сообщения Windows, SID, SDDL, абсолютные пути (включая Desktop),
хеши релизов и секреты в HTTP-коллектор не отправляются.

## Как применить конфиг

1. На каждом ПК используется один и тот же локальный конфиг-обёртка
   `config.alloy.example` (скопируйте его в активный `config.alloy` службы
   Alloy). Он импортирует общий модуль `hubshell.alloy` по HTTP:

   ```alloy
   import.http "hubshell" {
     url            = "http://192.168.0.21:8443/alloy/hubshell.alloy"
     poll_frequency = "5m"
   }

   hubshell.hubshell "default" {
     host             = sys.env("COMPUTERNAME")
     client_log_path  = sys.env("HUBSHELL_ALLOY_CLIENT_LOG_PATH")
     startup_log_path = sys.env("HUBSHELL_ALLOY_STARTUP_LOG_PATH")
   }
   ```

   Отдельных per-PC файлов больше нет (включая удалённые `pc*.alloy` и
   `vip3.alloy` — `vip3` и `pc3` были ошибочно заведены как разные конфиги
   одного ПК). Модуль один для всех ПК, метка `host` берётся из
   `COMPUTERNAME` через обёртку. При каждом обновлении модуля на сервере
   Alloy подхватит его в течение `poll_frequency` (5 минут) без замены
   локального файла.
2. Под игровым пользователем проверьте фактический профиль и файлы, в которые
   пишет HubShell: обычно это `%LOCALAPPDATA%\HubShell\logs\client.log` и
   `%LOCALAPPDATA%\GameClub\startup.log`. Для `client.log` учитывайте
   `GAMECLUB_CLIENT_LOG_PATH`, если он задан у этого пользователя.
   В окружении **службы Alloy** задайте оба фактических абсолютных пути
   (с `/` вместо `\`): `HUBSHELL_ALLOY_CLIENT_LOG_PATH` и
   `HUBSHELL_ALLOY_STARTUP_LOG_PATH`. Конфиг не подставляет профиль по умолчанию.
   До замены проверьте, что обе переменные видны службе и её учётная запись
   может читать оба файла. Для проверки конфига из консоли задайте там те же пути.
3. Проверьте конфиг командой `alloy validate <путь-к-конфигу>`. При замене
   сохраните резервную копию действующего конфига, используйте его активный
   путь и оставьте каталог данных Alloy без изменений. Внутренние имена компонентов (`pc9`, `pc9_files`,
   `pc9_events`) оставлены намеренно, но из-за перехода на импортируемый
   модуль их полные ID изменились (появился префикс экземпляра
   `hubshell.hubshell.default`). Поэтому сохранённые позиции чтения файлов
   и закладки могут сброситься: при первом запуске после обновления
   возможна повторная отправка безопасных строк из активного файла.
   Проверьте это на пилотном ПК до массового раскатывания. В Loki номер ПК
   задаёт метка `host`, а не имя компонента. После замены перезапустите
   службу Alloy и проверьте свежие записи в Grafana по метке своего ПК,
   например `{host="PC8"}`.

Холодный старт зависит от доступности сервера: если в момент запуска Alloy
сервер с `hubshell.alloy` недоступен, модуль не загрузится и сбор не начнётся
до следующего успешного опроса. Убедитесь, что сервер доступен с ПК до
перезапуска службы.

Блок из `pc9-mdm.alloy.example` не входит в модуль. Допишите его в локальный
`config.alloy` (после блока `hubshell.hubshell "default"`) только на
управляемом ПК, если канал MDM/Admin существует и включён. Метка `host` в
блоке берётся из `COMPUTERNAME`, а `forward_to` указывает на
`hubshell.hubshell.default.events_input`.

## Однократная настройка скриптом

Для разовой настройки на ПК запустите PowerShell от администратора:

```powershell
.\win-client\scripts\configure-alloy.ps1 -WhatIf
.\win-client\scripts\configure-alloy.ps1
```

Скрипт находит службу Alloy, проверяет доступность общего модуля по HTTP,
прописывает `HUBSHELL_ALLOY_CLIENT_LOG_PATH` и `HUBSHELL_ALLOY_STARTUP_LOG_PATH`
в `Environment` службы, проверяет новый `config.alloy` через `alloy validate`,
делает резервную копию `*.bak-yyyyMMdd-HHmmss` и перезапускает службу.
Пути логов и конфига определяются автоматически; при необходимости их можно
задать явно:

```powershell
.\win-client\scripts\configure-alloy.ps1 `
  -ServiceName "Alloy" `
  -ClientLogPath "C:\Users\game\AppData\Local\HubShell\logs\client.log" `
  -StartupLogPath "C:\Users\game\AppData\Local\GameClub\startup.log" `
  -ConfigPath "C:\Program Files\Alloy\config.alloy" `
  -AlloyExe "C:\Program Files\Alloy\alloy.exe"
```

### Позиция чтения и ротация

Без сохранённой позиции Alloy читает активный файл с первой строки
(`tail_from_end=false`). При смене пути или сбросе ID компонентов возможна
повторная отправка безопасных строк из активного файла. Позиция обычного
перезапуска сохраняется в прежнем каталоге данных. `.1` не собирается
отдельным хвостом.
При простое Alloy во время ротации недочитанный хвост может остаться только в
`.1` на ПК. При подозрении на разрыв сопоставьте последние известные записи
для `host` и `job` в Grafana с активным и ротированным файлами. Не включайте
безусловный повторный сбор `.1`: это даст дубли; уже утраченные строки не восстановить.

## Что искать в Grafana

- SCM 7023 (`channel="System"`): `service` — только известное отображаемое
  имя службы, `win32_code` — числовая ссылка `%%N` из `param2`, если есть.
- Group Policy (`channel="Microsoft-Windows-GroupPolicy/Operational"`):
  `error_code` — числовой `ErrorCode`, когда он присутствует в событии.
- Windows-событие можно найти по `channel` и `record_id` в локальном
  «Просмотре событий». Неизвестный провайдер в Loki называется `other`;
  неизвестное или локализованное имя службы и произвольная причина
  остаются в локальном журнале.
- Обои (`job="hubshell-client"`): фильтр `|= "category=wallpaper"`;
  `stage`, `exception` и `hresult` помогают отличить ошибку Windows API от
  проблем с локальным состоянием или изображением.
- Ограничения зоны: `{job="hubshell-client"} |= "category=windows-restrictions" | logfmt`.
  Для отказов добавьте `| outcome="failed"`; `host` — имя ПК, `version` — версия
  настроек, с которыми выполнялась операция (`unknown`, если версия неизвестна).
  Исходы: `failed`, `retry`, `applied`, `restored`, `lifted`, `recovered`.
  Причины `pipe_not_ready` и `service_starting` с исходами `retry`/`recovered`
  описывают ожидаемую гонку старта GUI и службы Watchdog, а не отказ для
  оператора. `timeout` — истёкшее ожидание ответа. `attempts` и `elapsed_ms`
  показывают число попыток и затраченное время, если клиент их передал;
  старые строки без этих полей и с прежними исходами продолжают приниматься.
  `stage`, `reason`, `hresult` и `win32` показывают, где и почему
  прервалось применение. Из прежних ACL-строк `path` удаляется, остальные
  разрешённые поля, в том числе `attempts` и `elapsed_ms`, сохраняются.
  Нужны новый клиент и обновлённый модуль Alloy на каждом ПК.
- Ошибки клиентского приложения: `{job="hubshell-client"} |= "category=client-diagnostic" | logfmt`.
  Для одного ПК добавьте `host="PC9"` в селектор. По `area`, `caller`, цепочке
  `errors` и кадрам `frames` можно отличить сбой запуска, входа, связи или
  обработки сессии. `rpc` — числовой статус gRPC (`14` — недоступно,
  `7` — нет прав, `16` — нет авторизации). Только для распознанной строки
  `client-diagnostic` Alloy использует время записи на ПК, если смог прочитать
  метку времени. Остальные файловые записи сохраняют время приёма; события
  Windows по-прежнему используют время события. Для обычных записей `auth`,
  известных `v2.*` и `time-notification` из строки берутся только категория
  и уровень. Из `startup.log` передаётся известный этап, у новых `ERROR` —
  разрешённый тип и числовые `hresult`/`win32`; старые ошибки — только сводкой.
- Итог и этапы обновления (успех, отказ, откат или текущая версия): `{job="windows-event",channel="Application"} |= "update_result attempt_id="` или `|= "update_stage attempt_id="`.
  Строки имеют фиксированный формат: `attempt_id`, `watchdog`, `old`, `target`,
  `source` (`manual|startup|recovery|unknown`), `stage`, `result`
  (`current|updated|deferred|unavailable|rolled_back|failed`, у этапа —
  `started`), `reason` (`none` или код причины), `elapsed_ms` и применимые
  `exit_code`, `http_status`, `grpc_status`, `hresult`, `win32` и другие
  типизированные сведения. `detail` целиком не передаётся, его внутренний
  `stage` выходит как `journal_stage`. Локальные `commit-…` в полях версий
  заменяются на `unknown` для Loki. Успех приходит с `stage=completed result=updated` и причиной
  `service_ready` или `client_ready`; актуальная версия —
  `stage=completed result=current reason=current`. Неизвестные поля, `stage`,
  `result` или `reason` и недопустимый `detail` не выходят в теле события.
  Для проверки скачайте JSON из Explore: в нём должна быть строка
  `update_result` или `update_stage`, без токенов, путей и данных игроков.
  `host` — метка агента, `attempt_id` — поле строки. В старом входе
  `Application` Alloy исключал и `message`, и `event_data`; причины старых
  откатов это изменение не восстановит. Форму XML события 3801 нужно
  подтвердить на пилотном Windows-ПК.
- GUI и отдельная предпроверка: `|= "category=update.preflight" | logfmt`.
  `stage=preflight result=deferred` показывает причину отказа, не итог
  установки; `ledger_status`, счётчики, `confirmed` и коды передаются, когда известны.
- В `Application` от `HubShell.Watchdog` также ищите `Desktop ACL:` и
  `hubshell_event` для bootstrap, восстановления GUI и runtime. Если тело
  не распознано, безопасная сводка содержит `body=filtered`. Для отброшенных
  файловых строк смотрите `loki_process_dropped_lines_total` с причиной
  `pc9_file_not_allowlisted` в метриках Alloy.

Формат проверен по [исходникам Alloy v1.23.0][format]: `event_data` —
строка с внутренним XML `EventData`, а `eventRecordID` — число. Проверка
реальных стадий с примерами на Linux:

```shell
HUBSHELL_ALLOY_CLIENT_LOG_PATH=/var/tmp/hubshell-test/client.log \
HUBSHELL_ALLOY_STARTUP_LOG_PATH=/var/tmp/hubshell-test/startup.log \
alloy validate win-client/deploy/alloy/hubshell.alloy
alloy validate <путь-к-config.alloy>
python3 win-client/deploy/alloy/check_pipeline.py alloy
```

`check_pipeline.py` проверяет модуль и локальную обёртку (включая
`alloy validate` с `import.http`), отсутствие per-PC файлов и MDM-пример.
Стенд подменяет вход событий и выход на loopback, а для ротации использует
временные активные файлы и позицию на Linux. Он не подтверждает права службы,
bookmark, реальный XML Windows или доставку в живой Loki. Для нативной проверки
сравните свежие SCM 7023, Group Policy и Watchdog с XML в «Просмотре событий»
и результатом в Loki.

[format]: https://github.com/grafana/alloy/blob/v1.23.0/internal/component/loki/source/windowsevent/format.go
