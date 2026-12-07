from __future__ import annotations

import re
from typing import Any

TOKEN = re.compile(
    r"""\s*(?:
        (?P<number>-?\d+(?:\.\d+)?)
      | (?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
      | (?P<operator>==|!=|>=|<=|&&|\|\||[><!()])
      | (?P<name>[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_-]*)*)
    )""",
    re.VERBOSE,
)
LITERALS = {"true": True, "false": False, "null": None}
ROOTS = ("output", "variables", "verdict", "children")


class ExpressionError(Exception):
    pass


def _tokenize(expression: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    position = 0
    stripped = expression.strip()
    while position < len(stripped):
        match = TOKEN.match(stripped, position)
        if match is None or match.end() == position:
            raise ExpressionError(f"cannot read '{stripped[position:]}'")
        kind = str(match.lastgroup)
        tokens.append((kind, match.group(kind)))
        position = match.end()
    return tokens


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]], context: dict[str, Any]) -> None:
        self.tokens = tokens
        self.context = context
        self.position = 0

    def _peek(self) -> tuple[str, str] | None:
        return self.tokens[self.position] if self.position < len(self.tokens) else None

    def _take_operator(self, *symbols: str) -> str | None:
        token = self._peek()
        if token is not None and token[0] == "operator" and token[1] in symbols:
            self.position += 1
            return token[1]
        return None

    def parse(self) -> Any:
        value = self._or()
        if self._peek() is not None:
            raise ExpressionError(f"unexpected '{self.tokens[self.position][1]}'")
        return value

    def _or(self) -> Any:
        value = self._and()
        while self._take_operator("||") is not None:
            right = self._and()
            value = bool(value) or bool(right)
        return value

    def _and(self) -> Any:
        value = self._comparison()
        while self._take_operator("&&") is not None:
            right = self._comparison()
            value = bool(value) and bool(right)
        return value

    def _comparison(self) -> Any:
        left = self._unary()
        symbol = self._take_operator("==", "!=", ">=", "<=", ">", "<")
        if symbol is None:
            return left
        right = self._unary()
        if symbol == "==":
            return left == right
        if symbol == "!=":
            return left != right
        if not isinstance(left, (int, float)) or not isinstance(right, (int, float)):
            return False
        return {">": left > right, "<": left < right, ">=": left >= right, "<=": left <= right}[symbol]

    def _unary(self) -> Any:
        if self._take_operator("!") is not None:
            return not bool(self._unary())
        if self._take_operator("(") is not None:
            value = self._or()
            if self._take_operator(")") is None:
                raise ExpressionError("missing ')'")
            return value
        token = self._peek()
        if token is None:
            raise ExpressionError("the expression ends too early")
        self.position += 1
        kind, text = token
        if kind == "number":
            return float(text) if "." in text else int(text)
        if kind == "string":
            return text[1:-1]
        if kind == "name":
            return self._resolve(text)
        raise ExpressionError(f"unexpected '{text}'")

    def _resolve(self, name: str) -> Any:
        if name in LITERALS:
            return LITERALS[name]
        parts = name.split(".")
        if parts[0] not in ROOTS:
            raise ExpressionError(f"'{parts[0]}' is not one of {', '.join(ROOTS)}")
        value: Any = self.context.get(parts[0])
        for part in parts[1:]:
            value = value.get(part) if isinstance(value, dict) else None
        return value


def evaluate(expression: str, context: dict[str, Any]) -> bool:
    tokens = _tokenize(expression)
    if len(tokens) == 0:
        raise ExpressionError("the expression is empty")
    return bool(_Parser(tokens, context).parse())


def problem_with(expression: str) -> str | None:
    try:
        evaluate(expression, {})
    except ExpressionError as error:
        return str(error)
    return None
