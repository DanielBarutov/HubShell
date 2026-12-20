import ast
from pathlib import Path

import pytest


def _raw_sql_calls(source: bytes, filename: str) -> list[str]:
    tree = ast.parse(source, filename=filename)
    text_names = {"text"}
    sqlalchemy_names = {"sa", "sqlalchemy"}
    # shortcut: import names are file-wide; resolve scopes if name shadowing causes false positives.
    for node in ast.walk(tree):
        match node:
            case ast.Import(names=names):
                sqlalchemy_names.update(
                    name.asname or name.name for name in names if name.name == "sqlalchemy"
                )
            case ast.ImportFrom(module="sqlalchemy", level=0, names=names):
                text_names.update(name.asname or name.name for name in names if name.name == "text")

    violations = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        match node.func:
            case ast.Name(id=name) if name in text_names:
                pass
            case ast.Attribute(value=ast.Name(id=name), attr="text") if name in sqlalchemy_names:
                pass
            case ast.Attribute(attr="exec_driver_sql"):
                pass
            case _:
                continue
        violations.append(f"{filename}:{node.lineno}: {ast.unparse(node.func)}()")
    return violations


@pytest.mark.unit
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        (b"from sqlalchemy import text as sql_text\n\nsql_text('SELECT 1')", "sql_text"),
        (b"import sqlalchemy as sqla\n\nsqla.text('SELECT 1')", "sqla.text"),
        (b"db = connection\n\ndb.exec_driver_sql('SELECT 1')", "db.exec_driver_sql"),
    ],
    ids=["function-alias", "module-alias", "connection-alias"],
)
def test_raw_sql_detector_reports_call_line_for_aliases(source: bytes, expected: str) -> None:
    """Проверяет, что алиас не скрывает вызов raw SQL и указан номер строки вызова."""
    assert _raw_sql_calls(source, "example.py") == [f"example.py:3: {expected}()"]


@pytest.mark.unit
def test_raw_sql_detector_ignores_mentions_and_similar_names() -> None:
    """Проверяет, что упоминания, ссылки и похожие имена не считаются вызовами raw SQL."""
    source = b'''"""sa.text("SELECT 1")"""
from sqlalchemy import text as sql_text
# sql_text("SELECT 1")
reference = sql_text
span.get_span_context()
_csv_text()
'''
    assert not _raw_sql_calls(source, "example.py")


@pytest.mark.unit
def test_runtime_contains_no_raw_sql_calls_outside_analytics_benchmark() -> None:
    """Проверяет отсутствие запрещённых вызовов raw SQL за пределами бенчмарка аналитики."""
    root = Path(__file__).resolve().parents[2]
    source = root / "backend" / "src" / "gameclub_backend"
    files = sorted(source.rglob("*.py"))
    assert files, f"Не найдены исходники backend в {source}"

    violations = []
    for path in files:
        if path.relative_to(source).as_posix() == "modules/analytics/benchmark.py":
            continue
        relative = path.relative_to(root)
        violations.extend(_raw_sql_calls(path.read_bytes(), str(relative)))

    assert not violations, "Запрещённые вызовы raw SQL:\n" + "\n".join(violations)
