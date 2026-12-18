# Диагностика HubShell в Loki

`pc9.alloy` передаёт по доверенной LAN только сформированные строки. Сырые
события, сообщения Windows, имена пользователей, SID, пути и секреты в
HTTP-коллектор не отправляются.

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
- Итог отказа или отката новой службы: `{job="windows-event",channel="Application"} |= "update_result attempt_id="`.
  Для проверки скачайте JSON из Explore: в нём должна быть строка
  `update_result`, без токенов, путей и данных игроков. `host` — метка агента,
  `attempt_id` — поле строки. В старом входе `Application` Alloy исключал и
  `message`, и `event_data`; причины старых откатов это изменение не восстановит.
  Форму XML события 3801 нужно подтвердить на пилотном Windows-ПК.

Формат проверен по [исходникам Alloy v1.23.0][format]: `event_data` —
строка с внутренним XML `EventData`, а `eventRecordID` — число. Проверка
реальных стадий с примерами на Linux:

```shell
alloy validate win-client/deploy/alloy/pc9.alloy
python3 win-client/deploy/alloy/check_pipeline.py alloy
```

Для нативной проверки сравнить свежие SCM 7023 и Group Policy с XML в
«Просмотре событий» на ПК и результатом в Loki. Проверка на Linux не
подтверждает наличие этих полей в событиях конкретной версии Windows и языка.

[format]: https://github.com/grafana/alloy/blob/v1.23.0/internal/component/loki/source/windowsevent/format.go
