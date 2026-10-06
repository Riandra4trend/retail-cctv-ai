"""Rule condition evaluators: ``value <operator> threshold``.

* :class:`NativeEvaluator` – :func:`cctv_contracts.rules.compare`, the reference semantics shared
  with the backend.
* :class:`ZenEvaluator` – GoRules ZEN (``zen-engine``) expressions. The comparison is compiled to
  a ZEN expression once per (operator, value kind) and cached; inputs are normalized in Python
  so the result is identical to the native evaluator: ``None`` never matches, booleans compare
  as booleans, numbers use the same absolute tolerance (1e-9) for ``==`` / ``!=``, strings
  compare case-insensitively, ``in`` checks lower-cased membership, non-finite or
  non-comparable numbers never match an ordering operator.

Selected with ``EDGE_RULE_EVALUATOR=native|zen`` (falls back to native when ``zen-engine`` is not
installed).
"""

from __future__ import annotations

import logging
import math
from typing import Any, Protocol

from cctv_contracts.rules import Operator, compare

log = logging.getLogger(__name__)

_ORDER = {Operator.GT: ">", Operator.GTE: ">=", Operator.LT: "<", Operator.LTE: "<="}


class Evaluator(Protocol):
    name: str

    def compare(self, value: Any, operator: Operator | str, threshold: Any) -> bool: ...


class NativeEvaluator:
    name = "native"

    def compare(self, value: Any, operator: Operator | str, threshold: Any) -> bool:
        return compare(value, operator, threshold)


class ZenEvaluator:
    name = "zen"

    def __init__(self) -> None:
        import zen  # optional dependency (zen-engine)

        self._zen = zen
        self._cache: dict[str, Any] = {}

    def _expr(self, source: str) -> Any:
        compiled = self._cache.get(source)
        if compiled is None:
            compiled = self._zen.compile_expression(source)
            self._cache[source] = compiled
        return compiled

    def _run(self, source: str, context: dict[str, Any]) -> bool:
        return bool(self._expr(source).evaluate(context))

    def compare(self, value: Any, operator: Operator | str, threshold: Any) -> bool:
        if value is None:
            return False
        op = Operator(operator)
        try:
            if op is Operator.IN:
                items = threshold if isinstance(threshold, (list, tuple, set, frozenset)) else [threshold]
                return self._run("value in threshold", {"value": str(value).lower(), "threshold": [str(t).lower() for t in items]})
            if op in (Operator.EQ, Operator.NEQ):
                if isinstance(threshold, bool) or isinstance(value, bool):
                    src = "value == threshold" if op is Operator.EQ else "value != threshold"
                    return self._run(src, {"value": bool(value), "threshold": bool(threshold)})
                if isinstance(threshold, (int, float)) and isinstance(value, (int, float)):
                    v, t = float(value), float(threshold)
                    if not (math.isfinite(v) and math.isfinite(t)):
                        # JSON (and ZEN) cannot carry NaN/inf: reference semantics in Python.
                        return compare(value, op, threshold)
                    src = "abs(value - threshold) <= 0.000000001" if op is Operator.EQ else "abs(value - threshold) > 0.000000001"
                    return self._run(src, {"value": v, "threshold": t})
                src = "value == threshold" if op is Operator.EQ else "value != threshold"
                return self._run(src, {"value": str(value).lower(), "threshold": str(threshold).lower()})
            if isinstance(value, bool) or isinstance(threshold, bool):
                return False
            v = float(value)
            t = float(threshold)
            if not (math.isfinite(v) and math.isfinite(t)):
                return False
            return self._run(f"value {_ORDER[op]} threshold", {"value": v, "threshold": t})
        except (TypeError, ValueError):
            return False
        except Exception as exc:  # ZEN VM error on an unexpected input: keep reference semantics
            log.debug("ZEN evaluation failed (%s); using native comparison", exc)
            return compare(value, op, threshold)


def create_evaluator(kind: str) -> Evaluator:
    if kind == "zen":
        try:
            return ZenEvaluator()
        except ImportError:
            log.warning("zen-engine is not installed; using the native rule evaluator")
    return NativeEvaluator()
