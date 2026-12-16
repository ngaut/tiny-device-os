"""Expressions: a data app's {expressions} as screen.lua's S.eval reads them (parse, names, evaluate,
fill); the test runs both on the same expressions.
"""
import math
import re

# ---------------------------------------------------------------- expressions
# What screen.lua evaluates, the same grammar: numbers and true/false, + - * / %, == != < <= > >=, and
# or not, ( ), min max floor round abs, and the app's names.
_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*)|([A-Za-z_]\w*)|(<=|>=|==|!=|[-+*/%<>(),]))")
FUNCS = {"min", "max", "floor", "round", "abs", "clock", "ago"}
LATER = {"ago"}                     # functions added after apps were kept: a state name may still be one
WORDS = {"and", "or", "not", "true", "false"}


def parse(src, what):
    """An expression as screen.lua compiles it, as a tree: ("num", v), ("name", n), ("call", f, args),
    ("neg", a), ("not", a) or (op, a, b). Raises ValueError where screen.lua could not read it."""
    toks, i = [], 0
    src = str(src)
    while i < len(src):
        if src[i:].strip() == "":
            break
        m = _TOKEN.match(src, i)
        if not m or m.end() == i:
            raise ValueError(f"{what}: cannot read {src!r} (numbers, names, + - * / %, comparisons, and or not, ( ))")
        toks.append(m.group(1) or m.group(2) or m.group(3))
        i = m.end()
    p = [0]

    def peek():
        return toks[p[0]] if p[0] < len(toks) else None

    def take(t):
        if peek() == t:
            p[0] += 1
            return True
        return False

    def atom():
        t = peek()
        if t is None:
            raise ValueError(f"{what}: {src!r} ends too soon")
        p[0] += 1
        if re.fullmatch(r"\d+\.?\d*", t):
            return ("num", float(t) if "." in t else int(t))
        if t in ("true", "false"):
            return ("num", t == "true")
        if t == "(":
            e = expr()
            if not take(")"):
                raise ValueError(f"{what}: a ( in {src!r} is not closed")
            return e
        if t in FUNCS and take("("):
            args = [expr()]
            while take(","):
                args.append(expr())
            if not take(")"):
                raise ValueError(f"{what}: {t}( in {src!r} is not closed")
            return ("call", t, args)
        if not re.fullmatch(r"[A-Za-z_]\w*", t) or t in WORDS:
            raise ValueError(f"{what}: unexpected {t!r} in {src!r}")
        return ("name", t)

    def unary():
        if take("-"):
            return ("neg", unary())
        if take("not"):
            return ("not", unary())
        return atom()

    def level(inner, ops):
        def f():
            a = inner()
            while peek() in ops:
                op = toks[p[0]]
                p[0] += 1
                a = (op, a, inner())
            return a
        return f

    prod = level(unary, {"*", "/", "%"})
    total = level(prod, {"+", "-"})

    def cmp():
        a = total()
        if peek() in ("==", "!=", "<", "<=", ">", ">="):
            op = toks[p[0]]
            p[0] += 1
            return (op, a, total())
        return a

    conj = level(cmp, {"and"})
    expr = level(conj, {"or"})
    tree = expr()
    if p[0] < len(toks):
        raise ValueError(f"{what}: unexpected {toks[p[0]]!r} in {src!r}")
    return tree


def _names(tree):
    if tree[0] == "name":
        return {tree[1]}
    if tree[0] == "num":
        return set()
    if tree[0] == "call":
        return set().union(*map(_names, tree[2]))
    return set().union(*map(_names, tree[1:]))


def expr_names(src, what):
    """The names an expression reads (raises ValueError when screen.lua could not read it)."""
    return _names(parse(src, what))


def _n(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else (1 if v is True else 0)


def _eq(a, b):
    return isinstance(a, bool) == isinstance(b, bool) and a == b


_ARITH = {"+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
          "/": lambda a, b: 0 if b == 0 else a / b, "%": lambda a, b: 0 if b == 0 else a % b}
_CMP = {"==": _eq, "!=": lambda a, b: not _eq(a, b), "<": lambda a, b: _n(a) < _n(b),
        "<=": lambda a, b: _n(a) <= _n(b), ">": lambda a, b: _n(a) > _n(b), ">=": lambda a, b: _n(a) >= _n(b)}
def _clock(x):
    s = max(0, math.ceil(x))
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


def _ago(m):
    """Minutes as how long ago, short: "5 min", "3 h", "2 d"; "-" for none (a log's key_last of -1)."""
    m = math.floor(m)
    if m < 0:
        return "-"
    return f"{m} min" if m < 60 else f"{m // 60} h" if m < 1440 else f"{m // 1440} d"


_FN = {"min": min, "max": max, "floor": math.floor, "abs": abs, "round": lambda x: math.floor(x + 0.5),
       "clock": _clock, "ago": _ago}


def evaluate(src, state):
    """An expression's value in `state`, as screen.lua's S.eval gives it (a number stays itself)."""
    tree = src if isinstance(src, tuple) else ("num", src) if not isinstance(src, str) else parse(src, "expression")
    kind = tree[0]
    if kind == "num":
        return tree[1]
    if kind == "name":
        v = state.get(tree[1])
        return 0 if v is None else v
    if kind == "call":
        return _FN[tree[1]](*(_n(evaluate(a, state)) for a in tree[2]))
    if kind == "neg":
        return -_n(evaluate(tree[1], state))
    if kind == "not":
        v = evaluate(tree[1], state)
        return v is False or v is None              # (Lua's not: 0 is true)
    a = evaluate(tree[1], state)
    if kind in ("and", "or"):                       # (Lua's: only false is false; they give an operand)
        falsy = a is False or a is None
        return (a if falsy else evaluate(tree[2], state)) if kind == "and" else (evaluate(tree[2], state) if falsy else a)
    b = evaluate(tree[2], state)
    return _CMP[kind](a, b) if kind in _CMP else _ARITH[kind](_n(a), _n(b))


def text_of(v):
    """A value as screen.lua's S.text writes it: whole numbers without a point, others to two places."""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if not isinstance(v, (int, float)):
        return str(v)
    if v == math.floor(v) and abs(v) < 1e15:
        return "%d" % v
    return ("%.2f" % v).rstrip("0").rstrip(".")


def fill(text, state):
    """text with each {expression} replaced by its value in state, as screen.lua's S.fmt does."""
    return re.sub(r"\{(.*?)\}", lambda m: text_of(evaluate(m.group(1), state)), text)
