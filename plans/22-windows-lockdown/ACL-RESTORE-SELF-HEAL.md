# ACL Desktop: безопасное самовосстановление при снятии ограничения (TASK-71)

Статус: `in_progress` — hotfix после инцидента PC2/VIP2 (2026-12-20).

Связано с [ACL-RECOVERY-DIAGNOSTICS.md](ACL-RECOVERY-DIAGNOSTICS.md) и
[CLIENT-RESTRICTIONS.md](CLIENT-RESTRICTIONS.md).

## Причина инцидента

На PC2/VIP2 политика с уже выключенными ограничениями (`read_only_desktop=false`)
не применялась: в `desktop-acl.json` оставалось сохранённое состояние с прежними
`Original`/`Restricted`, а текущий ACL личного Desktop не совпадал ни с одним из
них (например, после ручного `icacls /reset` или другого внешнего изменения).
`WindowsDesktopAclPlatform.SetDesktopAcl` при восстановлении бросал
`acl_changed`, служба оставляла `_restrictionDirty`, GUI получал отказ и держал
`EntryBlock`; вход, регистрация и `PollGuestAccessAsync` были заблокированы,
хотя ограничение фактически выключено.

## Решение

При запросе снятия ограничения (`read_only_desktop=false`) в
`WindowsDesktopAclService`/`WindowsDesktopAclPlatform`:

- если текущий ACL эквивалентен сохранённому `Original` — ничего не менять
  (идемпотентный повтор);
- если эквивалентен `Restricted` — вернуть `Original` как раньше;
- если не совпадает ни с одним из них, но консольный пользователь может писать
  в Desktop (`DesktopIsReadOnly` под impersonation пользователя возвращает
  `false`) — принять текущий ACL как новую исходную точку: не менять ACL,
  очистить сохранённое состояние службы, вернуть `Ok=true`, `Active=false`;
- если Desktop остаётся writable-ограниченным (read-only/не проходит проверка
  записи) — сохранить прежний отказ `acl_changed`, чтобы не объявлять успех при
  всё ещё ограниченном рабочем столе.

После успешного ответа штатный reconcile GUI снимает оставшиеся политики
(обои/тема/Chrome) и `EntryBlock`; `DesktopAclActive` становится `false`.
Применение ограничения и временное снятие (`lift`) сохраняют текущее поведение.
Опциональная команда `windows.acl.reset` и отдельная UI-причина в этот hotfix не
входят: безопасный код причины уже передаётся в статус/heartbeat.

## Файлы

- `win-client/src/GameClub.Client.Windows/WindowsDesktopAclSddl.cs` — чистый
  классификатор решения восстановления (тестируется на Linux).
- `win-client/src/GameClub.Client.Windows/WindowsDesktopAclPlatform.cs` — чтение
  текущего ACL и принятие чужого writable ACL без изменения ACL.
- `win-client/src/GameClub.Client.Windows/WindowsDesktopAclService.cs` — проверка
  writable под токеном консольного пользователя только для restore-запроса;
  очистка состояния и возврат `Active=false`.
- `win-client/tests/WindowsDesktopAclSddlTests.cs` — сценарии классификатора.
- `win-client/PRODUCT-CONTRACT.md` — правило самовосстановления при выключенном
  ограничении.
- `plans/VERIFICATION.md`, `plans/SUMMARY.md` — фактические проверки и границы.

## Проверки

- Чистые .NET-тесты: чужой writable ACL при `read_only_desktop=false` →
  принятие; чужой read-only ACL → `acl_changed`; `Original` → no-op; `Restricted`
  → возврат `Original`; повторный reconcile идемпотентен.
- `dotnet test win-client/tests/GameClub.Client.Tests.csproj -p:Platform=x64`.
- Сборка `win-client/GameClub.Client.Windows.sln` Release x64 (GUI + Watchdog).
- `git diff --check`, `graphify update .` (если команда доступна).

## Открытая native Windows-проверка

Реальный сценарий `acl_changed` на PC2/VIP2: после установки hotfix снять
ограничение с выключенной политикой, убедиться, что вход/регистрация и гостевой
тариф разблокированы, Desktop остаётся доступным для записи, а повторный
heartbeat/reconcile идемпотентен. Linux-тесты и сборка не доказывают поведение
ACL и службы на Windows.

## TASK-89 — симметричное самовосстановление при применении

Статус: `in_progress` — Linux-проверки и ревью пройдены, открыта нативная
Windows-проверка на ПК VIP-зоны.

Причина: на новом ПК в VIP-зоне Desktop уже был read-only от чужого ACL, а
`desktop-acl.json` отсутствовал. `CaptureDesktops` пропускал read-only Desktop,
служба возвращала `Ok=true, Active=false` (ложный успех), повторный apply с
чужим writable ACL в `SetDesktopAcl` сразу бросал `acl_changed` без попытки
перезахвата, а GUI показывал оператору сырой код `acl_changed`.

Решение:

- Классификатор `WindowsDesktopAclSddl` (чистый, линкуется в Linux-тесты и
  Watchdog) получает решения для применения и захвата:
  - apply: текущий ACL равен `Restricted` → ничего не менять; равен `Original`
    → применить `Restricted`; чужой и Desktop writable под консольным
    пользователем → принять текущий ACL за новый `Original`, пересчитать
    `Restricted` через `Restricted(current, consoleSid)` и применить; чужой и
    Desktop read-only/недоступен для записи → отказ `acl_changed`;
  - capture при пустом состоянии: writable → захватить; read-only общий Desktop
    → пропустить (как в контракте: общий Desktop с действующим read-only не
    меняется); read-only личный Desktop (включая случай, когда личный и общий —
    один путь) → отказ `acl_changed`.
- При перезахвате на применении чужой запрет не снимается: `Restricted()`
  сохраняет все ACE, кроме собственного Deny для того же SID и той же маски;
  новый `Original`/`Restricted` сохраняется в защищённое состояние до применения
  нового `Restricted`, чтобы restore вернул именно принятый чужой ACL.
- Пустое состояние при `apply` и `restore`: если личный Desktop уже read-only от
  чужого ACL, служба не возвращает `Ok=true, Active=false`, а отвечает отказом
  `acl_changed` (чужой запрет не наш и снять его нельзя).
- Операторский текст: в `WindowsDesktopAclDiagnostics` добавляется чистая
  функция человекочитаемого сообщения по коду ошибки; `WindowsClientHost` пишет
  для `acl_changed` понятный текст с указанием, что Desktop заперт внешним ACL и
  что права сбрасываются в обслуживании (регламент ниже). В heartbeat/логи
  по-прежнему уходит только безопасный код `acl_changed`.
- Регламент ручного восстановления ПК с чужим read-only ACL (в обслуживании,
  PowerShell от администратора, с подтверждением действия менеджером и записью в
  журнал):
  1. Остановить `HubShell.Watchdog` и `HubShell`.
  2. `icacls "$env:USERPROFILE\Desktop" /reset` и `icacls "$env:PUBLIC\Desktop" /reset`.
  3. Удалить `C:\ProgramData\HubShell\desktop-acl.json`.
  4. Запустить `HubShell.Watchdog`.
  `%LOCALAPPDATA%\HubShell\windows-restrictions.dat` не удалять.

Файлы:

- `win-client/src/GameClub.Client.Windows/WindowsDesktopAclSddl.cs` — решения
  apply/capture.
- `win-client/src/GameClub.Client.Windows/WindowsDesktopAclPlatform.cs` —
  применение с перезахватом writable ACL, отказ для read-only.
- `win-client/src/GameClub.Client.Windows/WindowsDesktopAclService.cs` —
  сохранение нового `Original`/`Restricted`, отказ при пустом состоянии и
  read-only личном Desktop.
- `win-client/src/GameClub.Client.Windows/WindowsDesktopAclDiagnostics.cs` —
  человекочитаемый текст ошибки.
- `win-client/src/GameClub.Client.Windows/WindowsClientHost.cs` — использовать
  текст вместо сырого кода.
- `win-client/tests/WindowsDesktopAclSddlTests.cs`,
  `win-client/tests/WindowsDesktopAclDiagnosticsTests.cs` — сценарии.
- `win-client/PRODUCT-CONTRACT.md`, `plans/VERIFICATION.md`,
  `plans/SUMMARY.md` — правило, проверки и границы.

Проверки:

- `dotnet test win-client/tests/GameClub.Client.Tests.csproj -p:Platform=x64`.
- `dotnet build win-client/GameClub.Client.Windows.sln -c Release -p:Platform=x64`
  (GUI + Watchdog).
- `git diff --check`, `graphify update .`.

Границы: реальное поведение ACL на Windows (новый ПК VIP-зоны: apply после
сброса и повторный apply с чужим ACL) Linux-тестами и сборкой не проверяется.
