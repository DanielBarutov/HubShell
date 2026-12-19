import ast
from pathlib import Path

import pytest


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
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(relative))):
            if not isinstance(node, ast.Call):
                continue
            match node.func:
                case (
                    ast.Name(id="text")
                    | ast.Attribute(value=ast.Name(id="sa" | "sqlalchemy"), attr="text")
                    | ast.Attribute(attr="exec_driver_sql")
                ):
                    violations.append(f"{relative}:{node.lineno}: {ast.unparse(node.func)}()")

    assert not violations, "Запрещённые вызовы raw SQL:\n" + "\n".join(violations)
