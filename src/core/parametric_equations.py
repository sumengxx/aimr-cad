# -*- coding: utf-8 -*-
"""Safe AST-Sandboxed Global Parametric Equation Engine for Parts & Assemblies (Breakthrough 3).

Supports:
  - Part-level global parameters (`params` or `variables` dict on Schema v1/v2 instructions):
      "params": {
          "D": 120,
          "T": 16,
          "N": 6,
          "PCD": "D - 24",
          "R_OUT": {"value": "D / 2", "min": 10, "max": 500, "unit": "mm"}
      }
  - Topological dependency ordering + clear cycle detection (`A -> B -> A`).
  - Strict AST whitelist (NO `eval`, NO attribute/subscript/import/lambda access, bounded exponents).
  - Safe math functions: `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`, `sqrt`, `abs`,
    `min`, `max`, `round`, `floor`, `ceil`, `radians`, `degrees`, `hypot`, plus `pi`, `e`, `tau`.
  - Recursive expression evaluation inside instruction fields:
      * Explicit equation strings starting with `"="` (e.g. `"=D / 2"`, `"=-W / 2"`)
      * Explicit object form `{"$expr": "D - 24"}`
      * Implicit bare formula strings (e.g. `"PCD"`, `"D / 2"`, `"W - 20"`) ONLY on non-protected
        keys and ONLY when they reference at least one defined parameter.
  - Assembly-level shared parameters propagating into all member part instructions, `pos_mm`,
    `rot_deg`, `mate` numeric offsets/PCD/count/phase, and `motion_joints`.
"""

from __future__ import annotations

import ast
import copy
import math
import re
from typing import Any

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_MAX_EXPR_LEN = 256
_MAX_EXPONENT = 30.0

_SAFE_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "PI": math.pi,
    "e": math.e,
    "tau": math.tau,
}

_SAFE_FUNCTIONS: dict[str, Any] = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "atan2": math.atan2,
    "sqrt": math.sqrt,
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "floor": math.floor,
    "ceil": math.ceil,
    "radians": math.radians,
    "degrees": math.degrees,
    "hypot": math.hypot,
}

# String keys whose values are identifiers/labels/enums and MUST NOT be implicitly parsed as math
_PROTECTED_STRING_KEYS: frozenset[str] = frozenset({
    "version",
    "unit",
    "name",
    "id",
    "op",
    "plane",
    "base_plane",
    "type",
    "target",
    "tool",
    "face",
    "axis",
    "direction",
    "mode",
    "fit",
    "spec",
    "material",
    "material_source",
    "drawing_no",
    "heat_treatment",
    "surface_finish",
    "general_tolerance",
    "surface_roughness",
    "process",
    "revision",
    "designer",
    "description",
    "note",
    "notes",
    "label",
    "step_path",
    "part_id",
    "mate_to",
    "align",
    "source_face",
    "target_face",
    "source",
    "after",
    "band",
    "kind",
    "from",
    "to",
    "color",
    "sku",
    "family",
    "standard",
    "grade",
    "key_form",
    "assembly_name",
})


class ParametricEquationError(ValueError):
    """Raised on syntax, security, undefined variable, bounds, or cycle errors in parametric equations."""


def _parse_expr_ast(expr: str) -> ast.Expression:
    text = str(expr or "").strip()
    if not text:
        raise ParametricEquationError("参数表达式不能为空。")
    if len(text) > _MAX_EXPR_LEN:
        raise ParametricEquationError(f"参数表达式长度超出上限（>{_MAX_EXPR_LEN} 字符）。")
    try:
        tree = ast.parse(text, mode="eval")
    except SyntaxError as exc:
        raise ParametricEquationError(f"参数表达式语法错误 {text!r}：{exc.msg}") from exc
    _validate_ast_nodes(tree, text)
    return tree


_ALLOWED_OP_NODES = (
    ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow,
    ast.UAdd, ast.USub,
)


def _validate_ast_nodes(tree: ast.AST, raw: str) -> None:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Expression, ast.Load) + _ALLOWED_OP_NODES):
            continue
        if isinstance(node, ast.Constant):
            if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
                raise ParametricEquationError(f"参数表达式仅允许数值常量：{raw!r}")
            continue
        if isinstance(node, ast.Name):
            if node.id.startswith("__"):
                raise ParametricEquationError(f"参数表达式禁止双下划线标识符：{node.id!r}")
            continue
        if isinstance(node, ast.UnaryOp):
            if not isinstance(node.op, (ast.UAdd, ast.USub)):
                raise ParametricEquationError(f"不支持的一元运算符：{raw!r}")
            continue
        if isinstance(node, ast.BinOp):
            if not isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.FloorDiv, ast.Mod, ast.Pow)):
                raise ParametricEquationError(f"不支持的二元运算符：{raw!r}")
            continue
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_FUNCTIONS:
                fname = node.func.id if isinstance(node.func, ast.Name) else type(node.func).__name__
                raise ParametricEquationError(f"不支持的函数调用 {fname!r}（允许：{', '.join(sorted(_SAFE_FUNCTIONS))}）")
            if node.keywords:
                raise ParametricEquationError(f"数学函数调用不支持关键字参数：{raw!r}")
            continue
        raise ParametricEquationError(f"参数表达式包含不允许的语法节点 {type(node).__name__}：{raw!r}")


def _extract_referenced_names(tree: ast.AST) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id not in _SAFE_FUNCTIONS and node.id not in _SAFE_CONSTANTS:
                names.add(node.id)
    return names


def _eval_node(node: ast.AST, env: dict[str, float], raw: str) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, env, raw)
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id in env:
            return float(env[node.id])
        if node.id in _SAFE_CONSTANTS:
            return float(_SAFE_CONSTANTS[node.id])
        raise ParametricEquationError(f"表达式 {raw!r} 引用了未定义参数：{node.id!r}")
    if isinstance(node, ast.UnaryOp):
        v = _eval_node(node.operand, env, raw)
        return +v if isinstance(node.op, ast.UAdd) else -v
    if isinstance(node, ast.BinOp):
        left = _eval_node(node.left, env, raw)
        right = _eval_node(node.right, env, raw)
        if isinstance(node.op, ast.Add):
            out = left + right
        elif isinstance(node.op, ast.Sub):
            out = left - right
        elif isinstance(node.op, ast.Mult):
            out = left * right
        elif isinstance(node.op, ast.Div):
            if abs(right) < 1e-15:
                raise ParametricEquationError(f"表达式 {raw!r} 出现除零错误。")
            out = left / right
        elif isinstance(node.op, ast.FloorDiv):
            if abs(right) < 1e-15:
                raise ParametricEquationError(f"表达式 {raw!r} 出现整除零错误。")
            out = left // right
        elif isinstance(node.op, ast.Mod):
            if abs(right) < 1e-15:
                raise ParametricEquationError(f"表达式 {raw!r} 出现取模零错误。")
            out = left % right
        elif isinstance(node.op, ast.Pow):
            if abs(right) > _MAX_EXPONENT:
                raise ParametricEquationError(f"表达式 {raw!r} 指数过大（|{right:g}| > {_MAX_EXPONENT:g}）。")
            out = left ** right
        else:
            raise ParametricEquationError(f"不支持的运算符：{raw!r}")
        if not math.isfinite(out):
            raise ParametricEquationError(f"表达式 {raw!r} 计算结果非有限数。")
        return float(out)
    if isinstance(node, ast.Call):
        assert isinstance(node.func, ast.Name)
        fn = _SAFE_FUNCTIONS[node.func.id]
        args = [_eval_node(a, env, raw) for a in node.args]
        try:
            out = float(fn(*args))
        except Exception as exc:
            raise ParametricEquationError(f"函数 {node.func.id}({args}) 计算失败：{exc}") from exc
        if not math.isfinite(out):
            raise ParametricEquationError(f"表达式 {raw!r} 返回非有限数。")
        return out
    raise ParametricEquationError(f"无法求值节点 {type(node).__name__}：{raw!r}")


def evaluate_expression(expr: str, env: dict[str, float]) -> float:
    """Safely evaluate a scalar math expression against numeric parameter environment `env`."""
    cleaned = str(expr or "").strip()
    if cleaned.startswith("="):
        cleaned = cleaned[1:].strip()
    tree = _parse_expr_ast(cleaned)
    val = _eval_node(tree, env, cleaned)
    return round(val, 6)


def _normalize_param_def(name: str, raw: Any) -> dict[str, Any]:
    if not isinstance(name, str) or not _IDENT_RE.match(name):
        raise ParametricEquationError(f"参数名 {name!r} 不合法（须以字母或下划线开头，仅含字母/数字/下划线）。")
    if name in _SAFE_FUNCTIONS or name in _SAFE_CONSTANTS:
        raise ParametricEquationError(f"参数名 {name!r} 与内置数学函数或常量冲突。")

    meta: dict[str, Any] = {"name": name, "unit": "mm", "min": None, "max": None, "description": ""}
    if isinstance(raw, dict):
        if "value" in raw:
            val_raw = raw["value"]
        elif "$expr" in raw:
            val_raw = raw["$expr"]
        elif "expr" in raw:
            val_raw = raw["expr"]
        else:
            raise ParametricEquationError(f"参数 {name!r} 对象定义缺少 value / expr 字段。")
        if raw.get("unit") is not None:
            meta["unit"] = str(raw["unit"]).strip()
        if raw.get("min") is not None:
            meta["min"] = float(raw["min"])
        if raw.get("max") is not None:
            meta["max"] = float(raw["max"])
        if raw.get("description") is not None:
            meta["description"] = str(raw["description"]).strip()
    else:
        val_raw = raw

    if isinstance(val_raw, bool):
        raise ParametricEquationError(f"参数 {name!r} 不支持布尔值。")
    if isinstance(val_raw, (int, float)):
        fval = float(val_raw)
        if not math.isfinite(fval):
            raise ParametricEquationError(f"参数 {name!r} 数值必须有限。")
        meta["kind"] = "number"
        meta["raw_expr"] = None
        meta["numeric_value"] = fval
        meta["deps"] = []
        meta["ast"] = None
        return meta

    if isinstance(val_raw, str):
        expr_s = val_raw.strip()
        if expr_s.startswith("="):
            expr_s = expr_s[1:].strip()
        tree = _parse_expr_ast(expr_s)
        deps = sorted(_extract_referenced_names(tree))
        meta["kind"] = "formula"
        meta["raw_expr"] = expr_s
        meta["numeric_value"] = None
        meta["deps"] = deps
        meta["ast"] = tree
        return meta

    raise ParametricEquationError(f"参数 {name!r} 必须是数值、公式字符串或参数配置对象。")


def solve_parameter_table(
    raw_params: dict[str, Any] | None,
    *,
    overrides: dict[str, Any] | None = None,
    base_env: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Resolve a parameter/equation table via topological sort, cycle detection & bounds checking.

    Returns:
      {
        "values": {name: float, ...},
        "order": [name, ...],
        "definitions": [{name, kind, expr, value, unit, min, max, description, deps}, ...],
      }
    """
    merged: dict[str, Any] = {}
    if isinstance(raw_params, dict):
        merged.update(raw_params)
    if isinstance(overrides, dict):
        for k, v in overrides.items():
            if k in merged and isinstance(merged[k], dict) and not isinstance(v, dict):
                updated = dict(merged[k])
                updated["value"] = v
                merged[k] = updated
            else:
                merged[k] = v

    defs: dict[str, dict[str, Any]] = {
        str(k): _normalize_param_def(str(k), v)
        for k, v in merged.items()
    }
    env: dict[str, float] = {k: float(v) for k, v in (base_env or {}).items()}

    # Validate all referenced names exist in either defs or base_env
    for name, d in defs.items():
        for dep in d["deps"]:
            if dep not in defs and dep not in env:
                raise ParametricEquationError(f"参数 {name!r} 的公式 {d['raw_expr']!r} 引用了未定义参数：{dep!r}")

    # Depth-first topological sort with explicit cycle path reporting
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    stack: list[str] = []
    order: list[str] = []

    def _visit(u: str) -> None:
        st = state.get(u, 0)
        if st == 2:
            return
        if st == 1:
            cyc_idx = stack.index(u) if u in stack else 0
            cyc_path = " -> ".join(stack[cyc_idx:] + [u])
            raise ParametricEquationError(f"参数方程存在循环引用：{cyc_path}")
        state[u] = 1
        stack.append(u)
        for dep in defs[u]["deps"]:
            if dep in defs:
                _visit(dep)
        stack.pop()
        state[u] = 2
        order.append(u)

    for name in defs:
        _visit(name)

    resolved_values: dict[str, float] = dict(env)
    out_defs: list[dict[str, Any]] = []
    for name in order:
        d = defs[name]
        if d["kind"] == "number":
            val = round(float(d["numeric_value"]), 6)
        else:
            val = round(_eval_node(d["ast"], resolved_values, d["raw_expr"]), 6)
        if d["min"] is not None and val < float(d["min"]) - 1e-9:
            raise ParametricEquationError(f"参数 {name!r} 计算值 {val:g} 低于下限 {d['min']:g}")
        if d["max"] is not None and val > float(d["max"]) + 1e-9:
            raise ParametricEquationError(f"参数 {name!r} 计算值 {val:g} 超出上限 {d['max']:g}")
        resolved_values[name] = val
        out_defs.append({
            "name": name,
            "kind": d["kind"],
            "expr": d["raw_expr"],
            "value": val,
            "unit": d["unit"],
            "min": d["min"],
            "max": d["max"],
            "description": d["description"],
            "deps": list(d["deps"]),
        })

    return {
        "values": resolved_values,
        "order": order,
        "definitions": out_defs,
    }


def _maybe_clean_number(val: float) -> int | float:
    if abs(val - round(val)) < 1e-9 and abs(val) < 1e12:
        return int(round(val))
    return round(val, 6)


def _substitute_recursive(
    obj: Any,
    env: dict[str, float],
    *,
    parent_key: str | None = None,
    substitutions: list[dict[str, Any]] | None = None,
    path: str = "$",
) -> Any:
    if isinstance(obj, dict):
        # Explicit expression object: {"$expr": "D - 24"}
        if set(obj.keys()) == {"$expr"} and isinstance(obj["$expr"], str):
            expr = obj["$expr"].strip()
            val = _maybe_clean_number(evaluate_expression(expr, env))
            if substitutions is not None:
                substitutions.append({"path": path, "expr": expr, "value": val})
            return val
        out: dict[str, Any] = {}
        for k, v in obj.items():
            if k in ("params", "variables") and path == "$":
                out[k] = copy.deepcopy(v)
                continue
            out[k] = _substitute_recursive(
                v, env, parent_key=str(k), substitutions=substitutions, path=f"{path}.{k}"
            )
        return out

    if isinstance(obj, list):
        return [
            _substitute_recursive(
                item, env, parent_key=parent_key, substitutions=substitutions, path=f"{path}[{idx}]"
            )
            for idx, item in enumerate(obj)
        ]

    if isinstance(obj, str):
        s = obj.strip()
        if not s:
            return obj
        # Explicit "=..." formula is evaluated everywhere except top-level metadata keys
        if s.startswith("=") and parent_key not in ("name", "description", "notes", "drawing_no"):
            expr = s[1:].strip()
            val = _maybe_clean_number(evaluate_expression(expr, env))
            if substitutions is not None:
                substitutions.append({"path": path, "expr": s, "value": val})
            return val
        # Implicit formula ONLY when not a protected string key AND references >=1 defined param
        if env and (parent_key not in _PROTECTED_STRING_KEYS):
            if len(s) <= _MAX_EXPR_LEN:
                try:
                    tree = _parse_expr_ast(s)
                    refs = _extract_referenced_names(tree)
                    if refs and refs.issubset(env.keys()):
                        val = _maybe_clean_number(_eval_node(tree, env, s))
                        if substitutions is not None:
                            substitutions.append({"path": path, "expr": s, "value": val})
                        return val
                except ParametricEquationError:
                    pass
        return obj

    return obj


def extract_instruction_params(instruction: dict[str, Any] | None) -> dict[str, Any]:
    """Return raw `params` (or legacy alias `variables`) dict from an instruction."""
    if not isinstance(instruction, dict):
        return {}
    raw = instruction.get("params")
    if isinstance(raw, dict):
        return copy.deepcopy(raw)
    alt = instruction.get("variables")
    if isinstance(alt, dict):
        return copy.deepcopy(alt)
    return {}


def has_parametric_content(instruction: dict[str, Any] | None) -> bool:
    """Fast check whether an instruction declares `params`/`variables` or `$expr`/`=...` formulas."""
    if not isinstance(instruction, dict):
        return False
    if isinstance(instruction.get("params"), dict) and len(instruction["params"]) > 0:
        return True
    if isinstance(instruction.get("variables"), dict) and len(instruction["variables"]) > 0:
        return True

    def _scan(node: Any) -> bool:
        if isinstance(node, dict):
            if "$expr" in node:
                return True
            return any(_scan(v) for v in node.values())
        if isinstance(node, list):
            return any(_scan(v) for v in node)
        if isinstance(node, str):
            return node.strip().startswith("=")
        return False

    return _scan(instruction)


def resolve_parametric_instruction(
    instruction: dict[str, Any],
    *,
    overrides: dict[str, Any] | None = None,
    base_env: dict[str, float] | None = None,
    strip_params_field: bool = False,
) -> dict[str, Any]:
    """Resolve all global parameters and math equations inside a part instruction.

    Returns:
      {
        "instruction": <resolved concrete Schema v1/v2 dict>,
        "resolved_params": {name: float, ...},
        "definitions": [...],
        "order": [...],
        "substitutions": [{path, expr, value}, ...],
      }
    """
    if not isinstance(instruction, dict):
        raise ParametricEquationError("建模指令必须是 JSON 对象。")

    raw_params = extract_instruction_params(instruction)
    solved = solve_parameter_table(raw_params, overrides=overrides, base_env=base_env)
    env = solved["values"]

    substitutions: list[dict[str, Any]] = []
    concrete = _substitute_recursive(
        copy.deepcopy(instruction),
        env,
        substitutions=substitutions,
        path="$",
    )
    if strip_params_field:
        concrete.pop("params", None)
        concrete.pop("variables", None)
    elif raw_params or overrides:
        # Keep normalized param definitions updated with overrides for downstream persistence
        merged_keep = dict(raw_params)
        if isinstance(overrides, dict):
            for k, v in overrides.items():
                if k in merged_keep and isinstance(merged_keep[k], dict) and not isinstance(v, dict):
                    upd = dict(merged_keep[k])
                    upd["value"] = v
                    merged_keep[k] = upd
                else:
                    merged_keep[k] = v
        concrete["params"] = merged_keep
        concrete.pop("variables", None)

    return {
        "instruction": concrete,
        "resolved_params": env,
        "definitions": solved["definitions"],
        "order": solved["order"],
        "substitutions": substitutions,
    }


def resolve_parametric_assembly(
    parts: list[dict[str, Any]],
    *,
    params: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    motion_joints: list[dict[str, Any]] | None = None,
    threaded_mates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve assembly-level shared parameters across all parts, inline instructions, mates & motion joints."""
    solved_asm = solve_parameter_table(params, overrides=overrides)
    asm_env = solved_asm["values"]
    all_subs: list[dict[str, Any]] = []

    resolved_parts: list[dict[str, Any]] = []
    for idx, part in enumerate(parts or []):
        p_copy = copy.deepcopy(part)
        # Resolve inline instruction with assembly env as base_env (part params may override or reference assembly params!)
        if isinstance(p_copy.get("instruction"), dict):
            p_res = resolve_parametric_instruction(
                p_copy["instruction"],
                base_env=asm_env,
                strip_params_field=False,
            )
            p_copy["instruction"] = p_res["instruction"]
            for s in p_res["substitutions"]:
                all_subs.append({"path": f"parts[{idx}].instruction{s['path'][1:]}", "expr": s["expr"], "value": s["value"]})
        # Resolve pos_mm, rot_deg, mate, color, explode_vector etc. using assembly env
        for field in ("pos_mm", "rot_deg", "mate", "explode_vector"):
            if field in p_copy and p_copy[field] is not None:
                p_copy[field] = _substitute_recursive(
                    p_copy[field],
                    asm_env,
                    parent_key=field,
                    substitutions=all_subs,
                    path=f"parts[{idx}].{field}",
                )
        resolved_parts.append(p_copy)

    resolved_joints = (
        _substitute_recursive(copy.deepcopy(motion_joints), asm_env, substitutions=all_subs, path="$.motion_joints")
        if motion_joints is not None
        else None
    )
    resolved_threads = (
        _substitute_recursive(copy.deepcopy(threaded_mates), asm_env, substitutions=all_subs, path="$.threaded_mates")
        if threaded_mates is not None
        else None
    )

    return {
        "parts": resolved_parts,
        "motion_joints": resolved_joints,
        "threaded_mates": resolved_threads,
        "resolved_params": asm_env,
        "definitions": solved_asm["definitions"],
        "order": solved_asm["order"],
        "substitutions": all_subs,
    }
