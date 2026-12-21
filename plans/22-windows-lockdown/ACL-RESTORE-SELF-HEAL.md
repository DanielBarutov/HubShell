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
