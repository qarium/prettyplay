"""The deterministic pre-flight gate of generated candidates: syntax, name resolution and the fixed step form."""

from __future__ import annotations

import ast
import builtins
from collections.abc import Collection

#: Dunders exempted by name analysis — not a guarantee of runtime availability.
#: exec supplies __builtins__; __file__ is absent unless candidate code binds it.
_NAMESPACE_DUNDERS = frozenset({"__builtins__", "__name__", "__file__", "__doc__"})

#: The builtins visible to step code.
_BUILTINS = frozenset(dir(builtins))

#: The module-level name of the runtime dynamic value channel of generated step code.
_DYNAMICS = "DYNAMICS"

#: The violation text of a step whose code names the channel although its sentence declares no dynamic input.
_NO_DECLARATION_VIOLATION = "preflight violation: the step declares no dynamic inputs — the code must not name DYNAMICS"

#: The violation text of a channel read in any other form than the one literal-key subscript.
_READ_FORM_VIOLATION = (
    'preflight violation: the name DYNAMICS is read only as DYNAMICS["name"] with a literal declared name'
)

#: The violation text of a rebinding of the channel — the runtime alone supplies and fills it.
_REBINDING_VIOLATION = "preflight violation: DYNAMICS is supplied by the runtime — never assign or delete it"

#: The violation text of a missing, non-empty or repeated module-level definition of the channel.
_DEFINITION_VIOLATION = (
    "preflight violation: define DYNAMICS exactly once at module level as the empty dict "
    "literal — DYNAMICS = {} — the runtime fills it before every execution"
)


def check_step_code(code: str, *, dynamic_names: Collection[str] = ()) -> str | None:  # noqa: PLR0911 — one return per violation kind, the validation chain is flat by design
    """Check a generated candidate deterministically before any browser execution.

    Args:
        code: the complete candidate code fresh from the provider.
        dynamic_names: the dynamic inputs the step sentence declares — the
            runtime keys of its reached ``{% dynamic %}`` tags, in first-reach
            order; empty — the step declares none and its code must not name
            ``DYNAMICS``.

    Returns:
        The violation text — the attempt record's error field; ``None`` —
        the candidate proceeds to the settle window. An unexpected
        analysis error passes the candidate: the gate fails open, the
        execution channel stays the fallback.
    """
    try:
        tree = ast.parse(code, filename="<prettyplay-preflight>")
    except SyntaxError as error:
        return f"preflight violation: the code does not compile — {error.msg} (line {error.lineno})"
    except Exception:
        return None

    if not any(isinstance(node, ast.FunctionDef) and node.name == "step" for node in tree.body):
        return "preflight violation: no module-level step function of the fixed form — def step(page)"

    if _imports_at_runtime(tree):
        return "preflight violation: __import__ is forbidden — imports are global only, at the top of the code block"

    if _leaks_a_route(tree):
        return "preflight violation: page.route without page.unroute — remove the route before the step ends"

    if _confirms_its_own_navigation(tree):
        return (
            "preflight violation: an expect(...) assertion after page.goto is a self-confirmation — "
            "the navigation already proves the landing; the next step carries its own expectation"
        )

    try:
        return _unused_imports(tree) or _dynamics_mismatch(tree, dynamic_names) or _undefined_names(tree)
    except Exception:
        return None


def _confirms_its_own_navigation(tree: ast.Module) -> bool:
    """Detect any assertion trailing the step's own navigation — the canonical self-confirmation.

    Args:
        tree: the parsed module of the candidate.

    Returns:
        True — a ``page.goto`` call precedes any ``expect(...).to_*`` matcher call in
        source order (line and column), independent of AST traversal order;
        False otherwise. An assertion step carries the expect without any goto
        and never trips; an action step ends at its action.
    """
    goto_positions: list[tuple[int, int]] = []
    expectation_positions: list[tuple[int, int]] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        if _is_page_method(node, "goto"):
            goto_positions.append((node.lineno, node.col_offset))
        elif _is_expectation(node):
            expectation_positions.append((node.lineno, node.col_offset))

    if not goto_positions:
        return False

    first_goto = min(goto_positions)

    return any(position > first_goto for position in expectation_positions)


def _is_page_method(node: ast.Call, method: str) -> bool:
    """Match ``page.<method>(...)`` structurally — an attribute of the plain name ``page``.

    Args:
        node: the call to test.
        method: the method name to match.

    Returns:
        True — the call target is ``page.<method>``; False — any other shape.
    """
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == method
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "page"
    )


def _is_expectation(node: ast.Call) -> bool:
    """Match ``expect(...).<any matcher>(...)`` structurally — a method chained on an expect call.

    Args:
        node: the call to test.

    Returns:
        True — the call target is an attribute of a call to ``expect``; False —
        any other shape. Covers every matcher: ``to_have_url``, ``to_be_visible``,
        ``to_contain_text``, the negated forms, and anything else chained on ``expect``.
    """
    return (
        isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Call)
        and isinstance(node.func.value.func, ast.Name)
        and node.func.value.func.id == "expect"
    )


def _leaks_a_route(tree: ast.Module) -> bool:
    """Detect a route installation its own step never removes — a cached step would poison later steps.

    Args:
        tree: the parsed module of the candidate.

    Returns:
        True — a ``page.route`` call has no matching ``page.unroute`` call in the
        same module; False — every route is removed or no route is installed.
    """
    routes = unrouted = 0

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        if _is_page_method(node, "route"):
            routes += 1
        elif _is_page_method(node, "unroute"):
            unrouted += 1

    return routes > unrouted


def _unused_imports(tree: ast.Module) -> str | None:
    """Name the imported names the code never loads — dead weight the gate would bill seconds for.

    Args:
        tree: the parsed module of the candidate.

    Returns:
        The violation text naming every unused import; ``None`` — every import is used.
    """
    imported: dict[str, int] = {}
    loaded: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                loaded.add(node.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                imported[alias.asname or alias.name.split(".")[0]] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    imported[alias.asname or alias.name] = node.lineno

    unused = sorted((line, name) for name, line in imported.items() if name not in loaded)

    if not unused:
        return None

    clauses = ", ".join(f"'{name}' (line {line})" for line, name in unused)
    noun = "import" if len(unused) == 1 else "imports"

    return f"preflight violation: unused {noun} {clauses} — import only what the step uses"


def _dynamics_mismatch(tree: ast.Module, dynamic_names: Collection[str]) -> str | None:
    """Match the code's ``DYNAMICS`` usage against the dynamic inputs the step sentence declares.

    The declaration is the contract: a cached step serves every value only while its
    code reads exactly the declared inputs. A declared input the code never reads is
    an ignored value; a read of an undeclared name fails only at execution; ``.get``
    with a fallback invents a value silently.

    Args:
        tree: the parsed module of the candidate.
        dynamic_names: the declared dynamic inputs of the step as runtime keys,
            in first-reach order — ``vars.`` plus the input name for a call
            input, the capture name for a memory reference; empty — the step
            declares none.

    Returns:
        The violation text of the first mismatch in source order; ``None`` — the
        code agrees with the declaration: every declared input is read as
        ``DYNAMICS["key"]``, no other read form and no other name occurs, the one
        module-level ``DYNAMICS = {}`` definition stands and nothing else binds the
        name; a step without declarations never names ``DYNAMICS``.
    """
    declared = list(dict.fromkeys(dynamic_names))
    names = [node for node in ast.walk(tree) if isinstance(node, ast.Name) and node.id == _DYNAMICS]
    reads = [node for node in ast.walk(tree) if isinstance(node, ast.Subscript) and _is_dynamics_name(node.value)]

    if not declared:
        return _NO_DECLARATION_VIOLATION if names or reads else None

    definitions = [node for node in tree.body if _definition_target(node) is not None]
    targets = {id(_definition_target(node)) for node in definitions}

    misuses, read = _dynamics_uses(names, reads, declared, targets)

    if misuses:
        return min(misuses)[2]  # the earliest misuse in source order wins

    unread = [name for name in declared if name not in read]

    if unread:
        return _unread_violation(unread)

    if len(definitions) != 1 or not _is_empty_dict_literal(definitions[0]):
        return _DEFINITION_VIOLATION

    return None


def _dynamics_uses(
    names: list[ast.Name],
    reads: list[ast.Subscript],
    declared: list[str],
    targets: set[int],
) -> tuple[list[tuple[int, int, str]], set[str]]:
    """Collect the channel misuses of a candidate and the declared names its code reads.

    Args:
        names: every ``DYNAMICS`` name node of the module.
        reads: every subscript whose base is the ``DYNAMICS`` name.
        declared: the declared dynamic inputs of the step, in order.
        targets: the identities of the module-level definition target nodes.

    Returns:
        The misuses as ``(line, column, text)`` triples and the declared names
        read in the one permitted form.
    """
    through_subscript = {id(node.value) for node in reads}
    misuses: list[tuple[int, int, str]] = []
    read: set[str] = set()

    for node in names:
        if isinstance(node.ctx, ast.Load):
            if id(node) not in through_subscript:
                misuses.append((node.lineno, node.col_offset, _READ_FORM_VIOLATION))
        elif id(node) not in targets:
            misuses.append((node.lineno, node.col_offset, _REBINDING_VIOLATION))

    for node in reads:
        key = node.slice

        if not isinstance(node.ctx, ast.Load):
            misuses.append((node.lineno, node.col_offset, _REBINDING_VIOLATION))
        elif not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            misuses.append((node.lineno, node.col_offset, _READ_FORM_VIOLATION))
        elif key.value not in declared:
            misuses.append((node.lineno, node.col_offset, _undefined_input_violation(key.value, declared)))
        else:
            read.add(key.value)

    return misuses, read


def _unread_violation(unread: list[str]) -> str:
    """Build the violation text of the declared inputs the code never reads.

    Args:
        unread: the declared dynamic inputs absent from the code, in order.

    Returns:
        The violation text naming every unread input and the read form.
    """
    if len(unread) == 1:
        return (
            f"preflight violation: the dynamic input '{unread[0]}' is never read — read it as DYNAMICS[\"{unread[0]}\"]"
        )

    return f'preflight violation: the dynamic inputs {_quoted(unread)} are never read — read each as DYNAMICS["name"]'


def _definition_target(node: ast.stmt) -> ast.Name | None:
    """Return the ``DYNAMICS`` target of a module-level definition statement, if it is one.

    Args:
        node: the module-level statement to test.

    Returns:
        The ``DYNAMICS`` name node of a plain or annotated single-target
        assignment; ``None`` — any other statement.
    """
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        return node.targets[0] if _is_dynamics_name(node.targets[0]) else None

    if isinstance(node, ast.AnnAssign) and _is_dynamics_name(node.target):
        return node.target

    return None


def _is_empty_dict_literal(node: ast.stmt) -> bool:
    """Report whether a definition statement's value is the empty dict literal.

    Args:
        node: the definition statement — an ``Assign`` or an ``AnnAssign``.

    Returns:
        True — the assigned value is ``{}``; False — any other value or a bare
        annotation.
    """
    return isinstance(node.value, ast.Dict) and not node.value.keys


def _is_dynamics_name(node: ast.expr) -> bool:
    """Match the plain name ``DYNAMICS``.

    Args:
        node: the expression node to test.

    Returns:
        True — the node is the ``DYNAMICS`` name; False — any other expression.
    """
    return isinstance(node, ast.Name) and node.id == _DYNAMICS


def _undefined_input_violation(name: str, declared: list[str]) -> str:
    """Build the violation text of a read naming an input the step never declared.

    Args:
        name: the undeclared name the code reads.
        declared: the declared dynamic inputs of the step, in order.

    Returns:
        The violation text naming the undeclared input and the declared ones.
    """
    return f"preflight violation: undefined dynamic input '{name}' — the step declares {_quoted(declared)}"


def _quoted(names: list[str]) -> str:
    """Render a comma-separated list of quoted names.

    Args:
        names: the names to render.

    Returns:
        The quoted names joined by commas.
    """
    return ", ".join(f"'{name}'" for name in names)


def _imports_at_runtime(tree: ast.Module) -> bool:
    """Detect a runtime __import__ call — the fixed form allows top-level imports only.

    Args:
        tree: the parsed module of the candidate.

    Returns:
        True — the code calls ``__import__`` anywhere; False otherwise.
    """
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "__import__"
        for node in ast.walk(tree)
    )


def _undefined_names(tree: ast.Module) -> str | None:  # noqa: C901, PLR0912 — the flat binding union walks every scope kind in one pass
    """Name loads absent from supported bindings — a flat union across scopes.

    Pattern-matching captures are not collected and can produce false positives.
    Whitelisted dunders are exemptions, not supplied execution metadata.

    Args:
        tree: the parsed module of the candidate.

    Returns:
        The violation text naming every undefined name with its first
        load line; ``None`` — every loaded name is bound somewhere, a
        builtin or a namespace dunder, or the module holds a star import
        (the bound set is unknowable, the check suspends).
    """
    bound: set[str] = set()
    loaded: dict[str, int] = {}
    star_imported = False

    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Load):
                loaded.setdefault(node.id, node.lineno)
            else:  # Store or Del — a deleted name was bound somewhere
                bound.add(node.id)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                bound.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == "*":
                    star_imported = True
                else:
                    bound.add(alias.asname or alias.name)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(node.name)
        elif isinstance(node, ast.arguments):
            bound.update(_argument_names(node))
        elif isinstance(node, ast.ExceptHandler) and node.name:
            bound.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)

    if star_imported:
        return None

    missing = sorted(
        (line, name)
        for name, line in loaded.items()
        if name not in bound and name not in _BUILTINS and name not in _NAMESPACE_DUNDERS
    )

    if not missing:
        return None

    clauses = ", ".join(f"'{name}' (line {line})" for line, name in missing)
    noun = "name" if len(missing) == 1 else "names"

    return f"preflight violation: undefined {noun} {clauses}"


def _argument_names(args: ast.arguments) -> set[str]:
    """Collect every parameter name of an arguments node.

    Args:
        args: the arguments node of a function, an async function or a lambda.

    Returns:
        The parameter names — positional, positional-only, keyword-only,
        *args and **kwargs.
    """
    names = {argument.arg for argument in (*args.posonlyargs, *args.args, *args.kwonlyargs)}

    if args.vararg is not None:
        names.add(args.vararg.arg)

    if args.kwarg is not None:
        names.add(args.kwarg.arg)

    return names
