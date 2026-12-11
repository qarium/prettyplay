"""The render point: step templates become prepared instructions with capture declarations."""

import re
import secrets
from typing import ClassVar

from jinja2 import Environment, StrictUndefined, UndefinedError, nodes
from jinja2.exceptions import TemplateSyntaxError
from jinja2.ext import Extension
from jinja2.parser import Parser
from pydantic import BaseModel, ConfigDict

from ...failures import PrettyplayError
from .memory import StepMemory

#: The Jinja error text of an attribute miss on the inputs namespace — ``'dict object' has
#: no attribute 'x'``. The vars namespace is the only plain-dict root of the render context,
#: so a miss names the qualified ``vars.x`` form.
_ATTRIBUTE_MISS = re.compile(r"^'dict object' has no attribute '([^']+)'$")


def _runtime_key(name: str, source: str) -> str:
    """Build the runtime key of one dynamic reference — its name in the ``DYNAMICS`` channel.

    Args:
        name: The referenced name — a call input name or a memory capture name.
        source: The namespace label of the reference — ``vars`` or ``memory``.

    Returns:
        ``vars.`` plus the name for a call input, the bare name for a memory
        capture — the canonical body of the tag. The two shapes never collide:
        a capture name is a single Jinja identifier and never holds a dot.
    """
    return f"vars.{name}" if source == "vars" else name


class DynamicBinding(BaseModel):
    """One dynamic reference of a step sentence — the runtime value channel binding.

    Args:
        name: The referenced name — a call input name for the ``vars`` source, a
            memory capture name for the ``memory`` source.
        source: The namespace label of the reference — one of the closed set
            ``vars`` | ``memory``.
        shape: The shape of the referenced value as observed at render — a type
            name, ``dict`` with its string key names, ``list``, ``None`` or
            ``callback``; metadata the requests carry instead of the value.
    """

    model_config = ConfigDict(kw_only=True, frozen=True)

    name: str = ""
    source: str = ""
    shape: str = ""

    @property
    def key(self) -> str:
        """Return the runtime key of the reference — the name it occupies in the ``DYNAMICS`` channel.

        Returns:
            ``vars.`` plus the name for a call input, the bare name for a memory
            capture; the empty key of the empty model.
        """
        return _runtime_key(self.name, self.source)


#: The cap of key names one dict shape lists — a wider mapping stays ``dict`` without names.
_SHAPE_KEY_CAP = 12


def _value_shape(value: object) -> str:
    """Describe the shape of one dynamic value for the requests — a type, never the value.

    Args:
        value: The referenced value of the render snapshot — the call input or
            the published capture.

    Returns:
        ``callback`` for a callable (its result exists only at execution);
        ``dict`` plus its string key names for a mapping, the first keys up to
        the cap; ``list`` for a list or a tuple; ``None`` for None; the type
        name of any other value.
    """
    if callable(value):
        return "callback"
    if value is None:
        return "None"
    if isinstance(value, dict):
        keys = [key for key in value if isinstance(key, str)][:_SHAPE_KEY_CAP]

        return f"dict: {', '.join(keys)}" if keys else "dict"
    if isinstance(value, (list, tuple)):
        return "list"

    return type(value).__name__


class PreparedStep(BaseModel):
    """The render product of one step sentence — what the agent cycle works with after preparation.

    Args:
        instruction: The prepared plain-text instruction with actual values embedded.
        addressing_text: The addressing text — the same rendered sentence with the
            reached capture tags kept verbatim; what the caller builds the cache
            identity from.
        inputs: The call-local input bindings of this step, values of any type as
            passed; empty — none.
        declarations: The reached capture-tag names, in execution order; empty — no memory writes.
        dynamics: The reached dynamic references, in first-reach order; empty — no
            runtime reads.
    """

    model_config = ConfigDict(kw_only=True, frozen=True)

    instruction: str = ""
    addressing_text: str = ""
    inputs: dict[str, object] = {}
    declarations: list[str] = []
    dynamics: list[DynamicBinding] = []

    @property
    def has_declarations(self) -> bool:
        """Report whether the step declared any result captures.

        Returns:
            Whether at least one capture tag was reached during rendering.
        """
        return bool(self.declarations)

    @property
    def dynamic_names(self) -> list[str]:
        """List the runtime keys of the dynamic inputs the step sentence declares, in first-reach order.

        Returns:
            The keys of the reached dynamic tags — ``vars.``-qualified for a call
            input, the capture name for a memory reference — the declaration the
            pre-flight gate checks the step code against; empty — the step
            declares none.
        """
        return [binding.key for binding in self.dynamics]


class VarExtension(Extension):
    """The ``{% var name %}`` capture-declaration tag of step templates.

    A reached tag records its name into the per-render declaration list of the
    extension instance and renders to empty text — it declares a result slot,
    it supplies no value. One instance lives in one environment, and one
    environment serves one render, so the declaration list is per-render.
    """

    tags: ClassVar[set[str]] = {"var"}

    def __init__(self, environment: Environment) -> None:
        """Construct the extension with an empty per-render declaration list.

        Args:
            environment: The Jinja environment this extension is registered in.
        """
        super().__init__(environment)

        self.declarations: list[str] = []

    def parse(self, parser: Parser) -> nodes.Output:
        """Parse one capture tag into an output node that records its name when reached.

        Args:
            parser: The active Jinja parser positioned at the ``var`` tag token.

        Returns:
            The output node rendering to empty text and recording the capture name.

        Raises:
            PrettyplayError: The token after ``var`` is not a single Jinja identifier.
        """
        tag_token = parser.stream.expect("name:var")
        name_token = next(parser.stream)

        if name_token.type != "name":
            raise PrettyplayError(
                f"the var capture tag expects a single Jinja identifier name, got {name_token.value!r}"
            )

        call = self.call_method("_record", [nodes.Const(name_token.value)], lineno=tag_token.lineno)

        return nodes.Output([call]).set_lineno(tag_token.lineno)  # type: ignore[return-value]

    def _record(self, name: str) -> str:
        """Record one reached capture name and render to empty text.

        Args:
            name: The capture name reached during rendering.

        Returns:
            The empty text the tag renders to.

        Raises:
            PrettyplayError: The name is the reserved ``vars`` namespace or is already recorded.
        """
        if name == "vars":
            raise PrettyplayError("the capture name 'vars' is reserved for the call inputs namespace")

        if name in self.declarations:
            raise PrettyplayError(f"the capture name {name!r} is declared twice in one step")

        self.declarations.append(name)

        return ""


#: The tag grammar of the source scan — tag begins with the optional whitespace-control
#: characters Jinja accepts (``-``, ``+``, ``~``), the block and variable ends, the
#: ``{% var name %}`` and ``{% dynamic name %}`` shapes, and one leading identifier.
#: Jinja validates names. ``{% static expr %}`` is the plain interpolation in tag form —
#: it needs no span and takes the generic block skip.
_TAG_BEGIN = re.compile(r"\{[{%#][-+~]?")
_VAR_TAG = re.compile(r"\{%[-+~]?\s*var\s+([^\s%}]+)\s*[-+~]?%\}")
#: The dotted ``vars.name`` body tolerates whitespace around the dot — Jinja's
#: lexer tokenizes ``name``/``dot``/``name`` regardless of spacing, so the scan
#: must agree or the span queue desyncs from what the parser reaches.
_DYNAMIC_TAG = re.compile(r"\{%[-+~]?\s*dynamic\s+([^\s%}.]+(?:\s*\.\s*[^\s%}.]+)?)\s*[-+~]?%\}")
_BLOCK_END = re.compile(r"[-+~]?%\}")
_VARIABLE_END = re.compile(r"[-+~]?\}\}")
_RAW_BLOCK_END = re.compile(r"\s*[-+~]?%\}")
_RAW_END = re.compile(r"\{%[-+~]?\s*endraw(?![A-Za-z0-9_])")
_LEADING_IDENTIFIER = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)")


def _string_end(source: str, start: int) -> int:
    """Find the index just past the closing quote of the string literal at ``start``.

    Args:
        source: The template source being scanned.
        start: The index of the opening quote.

    Returns:
        The index just past the matching closing quote — the source length when
        the string is unterminated.
    """
    quote = source[start]
    cursor = start + 1

    while cursor < len(source):
        if source[cursor] == quote:
            backslashes = 0
            escaped = cursor - 1

            while escaped > start and source[escaped] == "\\":
                backslashes += 1
                escaped -= 1

            if backslashes % 2 == 0:
                return cursor + 1

        cursor += 1

    return cursor


def _skip_quoted(source: str, position: int, end: re.Pattern[str]) -> int:
    """Find the end of one tag, stepping over the quoted strings inside it.

    Args:
        source: The template source being scanned.
        position: The first index after the tag-begin marker.
        end: The tag-end pattern — ``%}``- or ``}}``-shaped.

    Returns:
        The index just past the tag end — the source length when the tag never ends.
    """
    cursor = position

    while cursor < len(source):
        character = source[cursor]

        if character in {"'", '"'}:
            cursor = _string_end(source, cursor)

            continue

        match = end.match(source, cursor)

        if match is not None:
            return match.end()

        cursor += 1

    return cursor


def _tag_spans(source: str) -> tuple[list[str], list[str]]:
    """Collect the exact source spans of every ``{% var ... %}`` and ``{% dynamic ... %}`` tag.

    The scan mirrors the Jinja lexer closely enough to agree with what the parser
    reaches: quoted strings inside tags never end a tag, ``{% raw %}`` contents and
    ``{# ... #}`` comments are data, and only blocks of the exact tag shapes the
    two marked extensions parse are collected — in source order, which is the
    parse order of the single-pass parser.

    Args:
        source: The raw step sentence — the template source, verbatim.

    Returns:
        The verbatim tag spans of the source — the capture tag queue and the
        dynamic reference tag queue, each in source order.
    """
    var_spans: list[str] = []
    dynamic_spans: list[str] = []
    position = 0

    while (begin := _TAG_BEGIN.search(source, position)) is not None:
        cursor = begin.end()

        if begin.group(0)[1] == "#":
            comment_end = source.find("#}", cursor)
            position = len(source) if comment_end < 0 else comment_end + 2
            continue

        if begin.group(0)[1] == "{":
            position = _skip_quoted(source, cursor, _VARIABLE_END)
            continue

        tag = _VAR_TAG.match(source, begin.start())

        if tag is not None:
            var_spans.append(tag.group(0))
            position = tag.end()
            continue

        tag = _DYNAMIC_TAG.match(source, begin.start())

        if tag is not None:
            dynamic_spans.append(tag.group(0))
            position = tag.end()
            continue

        word = _LEADING_IDENTIFIER.match(source, cursor)

        if word is None:
            break

        if word.group(1) == "raw":
            raw_end = _RAW_END.search(source, word.end())

            if raw_end is None:
                break

            closing = _RAW_BLOCK_END.match(source, raw_end.end())

            if closing is None:
                break

            position = closing.end()
            continue

        position = _skip_quoted(source, word.end(), _BLOCK_END)

    return var_spans, dynamic_spans


def _new_marker(kind: str, occurrence: int) -> str:
    """Build one unique opaque marker standing for one reached tag occurrence.

    Args:
        kind: The marker kind — ``capture`` or ``dynamic``.
        occurrence: The zero-based index of the reached tag within this render.

    Returns:
        A fresh marker string — unique and unpredictable inside one render.
    """
    return f"{kind} {occurrence} {secrets.token_hex(8)}"


class _MarkedVarExtension(VarExtension):
    """The capture extension of the addressing render — a reached tag emits a unique marker.

    A reached ``{% var name %}`` runs the reserved/duplicate checks and the
    declaration recording of the base extension, then returns a unique opaque
    marker instead of the empty text: the single render output carries one marker
    per reached occurrence, and the post-render pass removes the markers for the
    instruction and replaces them with their recorded tag source spans for the
    addressing text. One instance lives in one environment, and one environment
    serves one render, so the span queue and the marker map are per-render.
    """

    def __init__(self, environment: Environment) -> None:
        """Construct the extension with an empty span queue and marker map.

        Args:
            environment: The Jinja environment this extension is registered in.
        """
        super().__init__(environment)

        self.spans: list[str] = []
        self.markers: dict[str, str] = {}

    def parse(self, parser: Parser) -> nodes.Output:
        """Parse one capture tag into an output node carrying its exact source span.

        Args:
            parser: The active Jinja parser positioned at the ``var`` tag token.

        Returns:
            The output node emitting the occurrence marker and recording the
            capture name and the tag source span when reached.

        Raises:
            PrettyplayError: The token after ``var`` is not a single Jinja identifier.
        """
        tag_token = parser.stream.expect("name:var")
        name_token = next(parser.stream)

        if name_token.type != "name":
            raise PrettyplayError(
                f"the var capture tag expects a single Jinja identifier name, got {name_token.value!r}"
            )

        span = self.spans.pop(0) if self.spans else ""

        call = self.call_method("_record", [nodes.Const(name_token.value), nodes.Const(span)], lineno=tag_token.lineno)

        return nodes.Output([call]).set_lineno(tag_token.lineno)  # type: ignore[return-value]

    def _record(self, name: str, span: str) -> str:
        """Record one reached capture occurrence and emit its unique marker.

        Args:
            name: The capture name reached during rendering.
            span: The verbatim source span of this tag, bound at parse time.

        Returns:
            The marker standing for this reached occurrence in the render output.

        Raises:
            PrettyplayError: The name is the reserved ``vars`` namespace or is already recorded.
        """
        super()._record(name)

        marker = _new_marker("capture", len(self.markers))
        self.markers[marker] = span

        return marker


class _ReferenceTagExtension(Extension):
    """The reference tag extension — ``{% static expr %}`` and ``{% dynamic name %}``.

    The static tag is the explicit form of the plain interpolation: any Jinja
    expression, its value rendered into both texts exactly as ``{{ expr }}``
    renders it — no marker, no binding.

    A reached dynamic tag checks availability against the same snapshot and
    inputs the plain interpolation reads, records a :class:`DynamicBinding` on
    first reach of a source and name — a call input occupies the
    ``vars.``-qualified key of the runtime channel, a memory capture its bare
    name, so one name may arrive from both sources in one step — and returns a
    unique opaque marker instead of any value: the single render output
    carries one marker per reached occurrence, and the post-render pass
    replaces the markers with the ``<dynamic:KEY>`` placeholder for the
    instruction and the recorded tag source span for the addressing text. The
    value never enters either text.
    One instance lives in one environment, and one environment serves one
    render, so the span queue and the marker map are per-render.
    """

    tags: ClassVar[set[str]] = {"dynamic", "static"}

    def __init__(self, environment: Environment) -> None:
        """Construct the extension with empty per-render state.

        Args:
            environment: The Jinja environment this extension is registered in.
        """
        super().__init__(environment)

        self.spans: list[str] = []
        self.markers: dict[str, tuple[str, str]] = {}
        self.bindings: list[DynamicBinding] = []
        self.reached: set[str] = set()
        self.vars_inputs: dict[str, object] = {}
        self.memory_snapshot: dict[str, str] = {}

    def parse(self, parser: Parser) -> nodes.Output:
        """Parse one reference tag into its output node.

        ``{% static expr %}`` takes any Jinja expression and becomes the plain
        output of that expression — the ``{{ expr }}`` interpolation in tag
        form. The dynamic grammar accepts exactly one Jinja identifier — a
        memory-capture reference — or the ``vars.``-prefixed form — a
        call-input reference. Any other shape (an attribute chain, a literal,
        a filter) is an authoring error mirroring the capture-tag grammar
        wording.

        Args:
            parser: The active Jinja parser positioned at the ``static`` or
                the ``dynamic`` tag token.

        Returns:
            The static tag's expression as the output node; the dynamic tag's
            output node emitting the occurrence marker and recording the
            binding when the tag is reached.

        Raises:
            PrettyplayError: The dynamic tag body is not one identifier or
                ``vars.identifier``.
        """
        tag_token = next(parser.stream)

        if tag_token.value == "static":
            # the block end stays to the caller — Jinja's own statement loop consumes it
            expression = parser.parse_expression()

            return nodes.Output([expression]).set_lineno(tag_token.lineno)  # type: ignore[return-value]

        first = next(parser.stream)

        if first.type != "name":
            raise self._grammar_error(first.value)

        name = first.value
        source = "memory"

        if first.value == "vars" and parser.stream.current.type == "dot":
            next(parser.stream)
            member = next(parser.stream)

            if member.type != "name":
                raise self._grammar_error(member.value)

            name = member.value
            source = "vars"

        if parser.stream.current.type != "block_end":
            raise self._grammar_error(parser.stream.current.value)

        span = self.spans.pop(0) if self.spans else ""

        call = self.call_method(
            "_record", [nodes.Const(name), nodes.Const(source), nodes.Const(span)], lineno=tag_token.lineno
        )

        return nodes.Output([call]).set_lineno(tag_token.lineno)  # type: ignore[return-value]

    @staticmethod
    def _grammar_error(value: object) -> PrettyplayError:
        """Build the grammar authoring error of the dynamic reference tag.

        Args:
            value: The offending token value the parser saw.

        Returns:
            The error naming the expected form and the offending value.
        """
        return PrettyplayError(
            f"the dynamic reference tag expects one Jinja identifier or vars.identifier, got {value!r}"
        )

    def _record(self, name: str, source: str, span: str) -> str:
        """Check one reached dynamic reference and emit its unique marker.

        Availability runs against the render snapshot — the same data the
        plain interpolation reads — before any page, cache or LLM involvement.
        First reach of a source and name appends the binding; a repeated
        reference to the same name through the same source stays allowed and
        adds no duplicate binding.

        Args:
            name: The referenced name reached during rendering.
            source: The namespace label of the reference — ``vars`` or ``memory``.
            span: The verbatim source span of this tag, bound at parse time.

        Returns:
            The marker standing for this reached occurrence in the render output.

        Raises:
            PrettyplayError: The referenced name is unavailable in its source.
        """
        if source == "vars" and name not in self.vars_inputs:
            raise PrettyplayError(f"the dynamic reference 'vars.{name}' is not a call input of this step")

        if source == "memory" and name not in self.memory_snapshot:
            raise PrettyplayError(f"the dynamic reference '{name}' is not a published capture of this test")

        key = _runtime_key(name, source)

        if key not in self.reached:
            self.reached.add(key)
            value = self.vars_inputs[name] if source == "vars" else self.memory_snapshot[name]

            self.bindings.append(DynamicBinding(name=name, source=source, shape=_value_shape(value)))

        marker = _new_marker("dynamic", len(self.markers))
        self.markers[marker] = (key, span)

        return marker


def _restore_tag_sources(output: str, markers: dict[str, str]) -> tuple[str, str]:
    """Derive the instruction and the addressing text from one marker-carrying output.

    Args:
        output: The single rendered text with one marker per reached capture tag.
        markers: The per-render map of emitted markers to their tag source spans.

    Returns:
        The instruction — the markers removed, the clean sentence for LLM
        requests — and the addressing text — the markers replaced by their
        tag source spans, the ready layer every event and log record carries
        and the cache identity addresses by.

    Raises:
        PrettyplayError: A marker appears in the output more than once, or its tag
            source span was not recovered — the two texts would disagree.
    """
    instruction = output
    addressing_text = output

    for marker, span in markers.items():
        occurrences = output.count(marker)

        if occurrences != 1 or not span:
            raise PrettyplayError(
                f"the step render could not restore a capture tag source: "
                f"its marker appeared {occurrences} times in the output"
            )

        instruction = instruction.replace(marker, "")
        addressing_text = addressing_text.replace(marker, span)

    return instruction, addressing_text


def _restore_dynamic_sources(
    output: str, markers: dict[str, tuple[str, str]], instruction: str, addressing_text: str
) -> tuple[str, str]:
    """Fold the dynamic markers of one render into the two texts.

    Args:
        output: The single rendered text with one marker per reached dynamic tag.
        markers: The per-render map of emitted markers to the runtime key of
            their reference and its tag source span.
        instruction: The instruction with the capture markers already folded.
        addressing_text: The addressing text with the capture tags already folded.

    Returns:
        The instruction — each marker replaced by the ``<dynamic:KEY>``
        placeholder carrying the runtime key, the value-independent sentence the
        requests carry — and the addressing text — each marker replaced by its
        tag source span, keeping the address independent of the value.

    Raises:
        PrettyplayError: A marker appears in the output more than once, or its tag
            source span was not recovered — the two texts would disagree.
    """
    for marker, (key, span) in markers.items():
        occurrences = output.count(marker)

        if occurrences != 1:
            raise PrettyplayError(
                f"the step render could not restore a dynamic reference source: "
                f"its marker appeared {occurrences} times in the output"
            )

        if not span:
            raise PrettyplayError(
                "the step render could not restore a dynamic reference source: "
                "its tag span was not recovered by the source scan"
            )

        instruction = instruction.replace(marker, f"<dynamic:{key}>")
        addressing_text = addressing_text.replace(marker, span)

    return instruction, addressing_text


def _unavailable_name(error: UndefinedError, inputs: dict[str, object]) -> str:
    """Name the unavailable value of one render failure.

    Args:
        error: The undefined-value error raised by the render.
        inputs: The call-local input bindings of the render.

    Returns:
        The unavailable name — the qualified ``vars.x`` form for a miss on the
        inputs namespace, the Jinja diagnostic text otherwise.
    """
    match = _ATTRIBUTE_MISS.match(str(error))

    if match and match.group(1) not in inputs:
        return f"'vars.{match.group(1)}' is undefined"

    return str(error)


def render_step(text: str, step_type: str, memory: StepMemory, vars: dict[str, object] | None) -> PreparedStep:
    """Render one step sentence from a snapshot of memory and call inputs into a prepared step.

    Compiles the sentence through a fresh Jinja environment — plain text, strict
    undefined values, the ``{% var %}`` capture extension and the
    ``{% static expr %}`` / ``{% dynamic name %}`` reference tags — and renders
    it exactly once with the memory snapshot and the inputs namespace: both
    texts of the product come from that one evaluation, so they observe the
    same values and the same branch decisions. A static tag is the plain
    interpolation in tag form — its value enters both texts exactly as
    ``{{ expr }}`` places it. A reached dynamic reference checks availability
    against that snapshot and records its binding — a call input under its
    ``vars.``-qualified runtime key, a capture under its bare name — but its
    value never enters either text: the instruction carries a ``<dynamic:KEY>``
    placeholder and the addressing text keeps the tag verbatim. All authoring
    errors raise ``PrettyplayError`` naming the problem and the offending
    name, before any browser execution.

    Args:
        text: The raw step sentence as written by the engineer — the template source.
        step_type: The step kind — action or assertion.
        memory: The test memory; the render reads its snapshot and never mutates it.
        vars: The call-local input bindings, values of any type as passed — a
            callable is never invoked here, execution resolves it; None — none.

    Returns:
        The render product of the sentence — the instruction, the addressing
        text, the inputs, the capture declarations and the dynamic bindings
        of one render.

    Raises:
        PrettyplayError: The template is malformed, a capture name is invalid or
            duplicated, a value is unavailable, a dynamic reference names an
            unavailable input or capture, an assertion declares captures, or the
            rendered output collided with a marker.
    """
    snapshot = memory.snapshot()
    inputs = {} if vars is None else dict(vars)

    environment = Environment(
        autoescape=False, undefined=StrictUndefined, extensions=[_MarkedVarExtension, _ReferenceTagExtension]
    )
    var_extension = next(ext for ext in environment.extensions.values() if isinstance(ext, _MarkedVarExtension))
    dynamic_extension = next(ext for ext in environment.extensions.values() if isinstance(ext, _ReferenceTagExtension))
    var_extension.spans, dynamic_extension.spans = _tag_spans(text)
    dynamic_extension.vars_inputs = inputs
    dynamic_extension.memory_snapshot = snapshot

    try:
        template = environment.from_string(text)
    except TemplateSyntaxError as error:
        raise PrettyplayError(f"the step template is malformed: {error.message} (line {error.lineno})") from error

    try:
        output = template.render(snapshot, vars=inputs)
    except UndefinedError as error:
        name = _unavailable_name(error, inputs)

        raise PrettyplayError(f"the step template references an unavailable name: {name}") from error
    except PrettyplayError:
        raise
    except Exception as error:
        raise PrettyplayError(f"the step template {text!r} failed to evaluate: {error}") from error

    instruction, addressing_text = _restore_tag_sources(output, var_extension.markers)
    instruction, addressing_text = _restore_dynamic_sources(
        output, dynamic_extension.markers, instruction, addressing_text
    )

    declarations = list(var_extension.declarations)
    dynamics = list(dynamic_extension.bindings)

    if step_type == "assertion" and declarations:
        names = ", ".join(declarations)

        raise PrettyplayError(f"a step expectation cannot declare result captures: {names}")

    return PreparedStep(
        instruction=instruction,
        addressing_text=addressing_text,
        inputs=inputs,
        declarations=declarations,
        dynamics=dynamics,
    )
