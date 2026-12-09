"""The calculator: numbers, ``+ - * / %``, unary signs and parentheses, evaluated with
``Decimal``; anything else (names, calls, attributes, powers) is refused."""

import ast
import re
from collections.abc import Callable
from decimal import Decimal, DivisionByZero, InvalidOperation, localcontext
from typing import Final

from app.agent_core.results import ToolError

# The calculator's limits: the expression's length, its numbers, and the size of any number
# (every number, given or computed, must be below 10^15).
MAX_EXPRESSION: Final = 2_000
MAX_LITERALS: Final = 200
MAX_MAGNITUDE: Final = Decimal(10) ** 15
_LITERAL: Final = re.compile(r"(\d[\d_]*(\.\d*)?|\.\d+)")

_BINARY: Final[dict[type[ast.operator], Callable[[Decimal, Decimal], Decimal]]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Mod: lambda a, b: a % b,
}


def _bounded(value: Decimal) -> Decimal:
    if not value.is_finite() or abs(value) >= MAX_MAGNITUDE:
        raise ToolError("number_too_large", "Every number must be below 10^15.")
    return value


def evaluate(expression: str) -> Decimal:
    """``expression`` evaluated with ``Decimal`` (28 digits): numbers, ``+ - * / %``, unary
    ``+``/``-`` and parentheses only. Raises ``ToolError`` for anything else."""
    if len(expression) > MAX_EXPRESSION:
        raise ToolError("invalid_expression", f"At most {MAX_EXPRESSION} characters.")
    try:
        tree = ast.parse(expression.strip(), mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        raise ToolError("invalid_expression", "The expression cannot be read.") from exc
    if sum(isinstance(n, ast.Constant) for n in ast.walk(tree)) > MAX_LITERALS:
        raise ToolError("invalid_expression", f"At most {MAX_LITERALS} numbers.")
    source = expression.strip()

    def walk(node: ast.AST) -> Decimal:
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant):
            literal = ast.get_source_segment(source, node) or ""
            if (
                isinstance(node.value, bool)
                or not isinstance(node.value, int | float)
                or not _LITERAL.fullmatch(literal)
            ):
                raise ToolError("invalid_expression", "Only plain numbers are allowed.")
            return _bounded(Decimal(literal.replace("_", "")))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd | ast.USub):
            value = walk(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Div | ast.Mod) and right == 0:
                raise ToolError("division_by_zero", "Division by zero.")
            return _bounded(_BINARY[type(node.op)](left, right))
        raise ToolError(
            "invalid_expression",
            "Only numbers, + - * / %, signs and parentheses are allowed (no names, calls or "
            "powers).",
        )

    with localcontext() as context:
        context.prec = 28
        context.traps[InvalidOperation] = True
        context.traps[DivisionByZero] = True
        try:
            return walk(tree)
        except (InvalidOperation, DivisionByZero) as exc:
            raise ToolError("invalid_expression", "The expression cannot be computed.") from exc
        except RecursionError as exc:
            raise ToolError("invalid_expression", "The expression is nested too deeply.") from exc


def plain(value: Decimal) -> str:
    """At most 10 decimal places, no trailing zeros, never scientific notation."""
    rounded = value.quantize(Decimal("1e-10")) if value != value.to_integral_value() else value
    text = format(rounded, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text
