"""Tests for the PreparedStep model and render_step function of the prettyplay.engine.renderer cell."""

import inspect
import re
from unittest import mock

import jinja2.filters
import prettyplay.engine.renderer.render as render_module
import pydantic
import pytest
from prettyplay.engine.renderer import DynamicBinding, PreparedStep, StepMemory, render_step
from prettyplay.failures import PrettyplayError


class TestPreparedStepContract:
    """Contract tests: facade import, kw_only shape, empty defaults, frozen."""

    def test_is_importable_from_facade(self) -> None:
        assert isinstance(PreparedStep, type)

    def test_is_listed_in_the_facade_all(self) -> None:
        import prettyplay.engine.renderer  # noqa: PLC0415 — cell facade check

        assert "PreparedStep" in prettyplay.engine.renderer.__all__

    def test_is_a_pydantic_base_model(self) -> None:
        assert issubclass(PreparedStep, pydantic.BaseModel)

    def test_declares_exactly_five_fields(self) -> None:
        assert set(PreparedStep.model_fields) == {
            "instruction",
            "addressing_text",
            "inputs",
            "declarations",
            "dynamics",
        }

    def test_fields_have_empty_defaults(self) -> None:
        prepared = PreparedStep()

        assert prepared.instruction == ""
        assert prepared.addressing_text == ""
        assert prepared.inputs == {}
        assert prepared.declarations == []
        assert prepared.dynamics == []

    def test_inputs_accept_non_string_values(self) -> None:
        prepared = PreparedStep(inputs={"n": 7})

        assert prepared.inputs == {"n": 7}

    def test_dynamics_accepts_dynamic_bindings(self) -> None:
        prepared = PreparedStep(dynamics=[DynamicBinding(name="otp", source="vars")])

        assert prepared.dynamics == [DynamicBinding(name="otp", source="vars")]

    def test_exposes_the_addressing_text_attribute(self) -> None:
        prepared = PreparedStep(instruction="click Save", addressing_text="click Save")

        assert prepared.addressing_text == "click Save"

    def test_construction_is_keyword_only(self) -> None:
        for parameter in inspect.signature(PreparedStep).parameters.values():
            assert parameter.kind is inspect.Parameter.KEYWORD_ONLY

    def test_model_is_frozen(self) -> None:
        prepared = PreparedStep(instruction="click Save")

        with pytest.raises(pydantic.ValidationError):
            prepared.instruction = "click Cancel"  # type: ignore[misc]

    def test_has_declarations_is_a_plain_property(self) -> None:
        assert isinstance(inspect.getattr_static(PreparedStep, "has_declarations"), property)

        assert PreparedStep().has_declarations is False
        assert PreparedStep(declarations=["name"]).has_declarations is True

    def test_dynamic_names_is_a_plain_property(self) -> None:
        assert isinstance(inspect.getattr_static(PreparedStep, "dynamic_names"), property)

        assert PreparedStep().dynamic_names == []
        assert PreparedStep(
            dynamics=[DynamicBinding(name="otp", source="vars"), DynamicBinding(name="item", source="memory")]
        ).dynamic_names == ["vars.otp", "item"]  # first-reach order — the pre-flight declaration


class TestDynamicBindingContract:
    """Contract tests: facade import, kw_only shape, empty defaults, frozen."""

    def test_is_importable_from_facade(self) -> None:
        assert isinstance(DynamicBinding, type)

    def test_is_listed_in_the_facade_all(self) -> None:
        import prettyplay.engine.renderer  # noqa: PLC0415 — cell facade check

        assert "DynamicBinding" in prettyplay.engine.renderer.__all__

    def test_is_a_pydantic_base_model(self) -> None:
        assert issubclass(DynamicBinding, pydantic.BaseModel)

    def test_declares_exactly_three_fields(self) -> None:
        assert set(DynamicBinding.model_fields) == {"name", "source", "shape"}

    def test_fields_are_strings_with_empty_defaults(self) -> None:
        binding = DynamicBinding()

        assert binding.name == ""
        assert binding.source == ""
        assert binding.shape == ""

    def test_construction_is_keyword_only(self) -> None:
        binding = DynamicBinding(name="otp", source="vars", shape="str")

        assert binding.name == "otp"
        assert binding.source == "vars"
        assert binding.shape == "str"

        with pytest.raises(TypeError):
            DynamicBinding("otp", "vars")  # type: ignore[misc]

    def test_model_is_frozen(self) -> None:
        binding = DynamicBinding(name="otp", source="vars")

        with pytest.raises(pydantic.ValidationError):
            binding.source = "memory"  # type: ignore[misc]

    def test_key_is_a_plain_property(self) -> None:
        assert isinstance(inspect.getattr_static(DynamicBinding, "key"), property)

        assert DynamicBinding(name="otp", source="vars").key == "vars.otp"  # a call input — the qualified key
        assert DynamicBinding(name="item", source="memory").key == "item"  # a capture — the bare name
        assert DynamicBinding().key == ""  # the empty model carries the empty key

    def test_key_stays_out_of_the_field_set_and_the_dump(self) -> None:
        binding = DynamicBinding(name="otp", source="vars", shape="str")

        assert set(DynamicBinding.model_fields) == {"name", "source", "shape"}
        assert "key" not in binding.model_dump()


class TestDynamicBindingLogic:
    """Logic tests: value equality, immutability, plain-string sources, native input types."""

    def test_dynamic_binding_is_an_immutable_value_carrier(self) -> None:
        first = DynamicBinding(name="otp", source="vars")
        second = DynamicBinding(name="otp", source="vars")

        assert first == second

        with pytest.raises(pydantic.ValidationError):
            first.name = "item"  # type: ignore[misc]

        for source in ("vars", "memory"):
            assert DynamicBinding(name="x", source=source).source == source
            assert type(DynamicBinding(name="x", source=source).source) is str

    def test_one_name_from_two_sources_is_two_unequal_bindings_with_two_keys(self) -> None:
        capture = DynamicBinding(name="item", source="memory")
        call_input = DynamicBinding(name="item", source="vars")

        assert capture != call_input
        assert (capture.key, call_input.key) == ("item", "vars.item")  # the two keys never collide

    def test_prepared_step_inputs_keep_native_types(self) -> None:
        sentinel = object()

        prepared = PreparedStep(instruction="i", addressing_text="a", inputs={"otp": sentinel, "n": 7})

        assert prepared.inputs["otp"] is sentinel
        assert prepared.inputs["n"] == 7
        assert type(prepared.inputs["n"]) is int


class TestRenderStepContract:
    """Contract tests: facade import, signature shape, return type."""

    def test_is_importable_from_facade(self) -> None:
        assert inspect.isfunction(render_step)

    def test_is_listed_in_the_facade_all(self) -> None:
        import prettyplay.engine.renderer  # noqa: PLC0415 — cell facade check

        assert "render_step" in prettyplay.engine.renderer.__all__

    def test_signature_matches_the_contract(self) -> None:
        parameters = inspect.signature(render_step).parameters

        assert list(parameters) == ["text", "step_type", "memory", "vars"]

    def test_signature_types_match_the_contract(self) -> None:
        annotations = render_step.__annotations__

        assert annotations["text"] is str
        assert annotations["step_type"] is str
        assert annotations["memory"] is StepMemory
        assert annotations["vars"] == dict[str, object] | None
        assert annotations["return"] is PreparedStep

    def test_returns_a_prepared_step_for_a_plain_sentence(self) -> None:
        prepared = render_step("click Save", "action", StepMemory(), None)

        assert isinstance(prepared, PreparedStep)


class TestDynamicReferencesContract:
    """Contract tests: the {% dynamic %} reference grammar of render_step."""

    def test_accepts_any_typed_vars_and_returns_a_dynamics_list(self) -> None:
        prepared = render_step("click Save", "action", StepMemory(), {"otp": object(), "n": 7})

        assert isinstance(prepared, PreparedStep)
        assert isinstance(prepared.dynamics, list)

    def test_vars_annotation_is_any_typed(self) -> None:
        annotations = render_step.__annotations__

        assert annotations["vars"] == dict[str, object] | None

    def test_reached_vars_reference_appends_its_binding(self) -> None:
        prepared = render_step("enter {% dynamic vars.otp %}", "action", StepMemory(), {"otp": "111"})

        assert prepared.dynamics == [DynamicBinding(name="otp", source="vars", shape="str")]

    def test_reached_memory_reference_appends_its_binding(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})

        prepared = render_step("open the {% dynamic item %}", "action", memory, None)

        assert prepared.dynamics == [DynamicBinding(name="item", source="memory", shape="str")]


class TestDynamicReferencesLogic:
    """Logic tests: the dynamic reference scenarios of the design — placeholders, bindings, hygiene."""

    def test_dynamic_reference_renders_placeholder_and_verbatim_tag(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})

        prepared = render_step("open the item named {% dynamic item %}", "action", memory, None)

        assert prepared.instruction == "open the item named <dynamic:item>"
        assert prepared.addressing_text == "open the item named {% dynamic item %}"
        assert prepared.dynamics == [DynamicBinding(name="item", source="memory", shape="str")]

    def test_dynamic_bindings_recorded_in_first_reach_order_with_dedup(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})
        fetch_otp = lambda: "111"  # noqa: E731 — the plan's callable input

        prepared = render_step(
            "enter {% dynamic vars.otp %} for {% dynamic item %} then {% dynamic vars.otp %}",
            "action",
            memory,
            {"otp": fetch_otp, "total": 199.95},
        )

        assert [(b.name, b.source) for b in prepared.dynamics] == [("otp", "vars"), ("item", "memory")]
        assert prepared.instruction == "enter <dynamic:vars.otp> for <dynamic:item> then <dynamic:vars.otp>"

    def test_dynamic_reference_valid_in_assertion(self) -> None:
        prepared = render_step("the total shows {% dynamic vars.total %}", "assertion", StepMemory(), {"total": 199.95})

        assert prepared.dynamics == [DynamicBinding(name="total", source="vars", shape="float")]

    def test_static_non_string_interpolation_stringifies(self) -> None:
        prepared = render_step("the total shows {{ vars.total }}", "assertion", StepMemory(), {"total": 199.95})

        assert prepared.instruction == "the total shows 199.95"
        assert prepared.addressing_text == "the total shows 199.95"

    def test_render_never_invokes_callable_inputs(self) -> None:
        calls: list[int] = []
        probe = lambda: calls.append(1) or "111"  # noqa: E731 — the plan's probe

        prepared = render_step(
            "enter {% dynamic vars.otp %} and see {{ vars.otp }}", "action", StepMemory(), {"otp": probe}
        )

        assert calls == []
        assert prepared.dynamics == [DynamicBinding(name="otp", source="vars", shape="callback")]
        assert prepared.instruction == f"enter <dynamic:vars.otp> and see {probe}"
        assert "111" not in prepared.instruction.replace(str(probe), "")

    def test_dynamic_reference_to_absent_vars_entry_fails_at_render(self) -> None:
        with pytest.raises(PrettyplayError) as excinfo:
            render_step("enter {% dynamic vars.otp %}", "action", StepMemory(), None)

        assert "'vars.otp'" in str(excinfo.value)
        assert "call input" in str(excinfo.value)

    def test_dynamic_reference_to_unpublished_capture_fails_at_render(self) -> None:
        with pytest.raises(PrettyplayError) as excinfo:
            render_step("open {% dynamic item %}", "action", StepMemory(), None)

        assert "'item'" in str(excinfo.value)
        assert "published capture" in str(excinfo.value)

    @pytest.mark.parametrize("text", ["{% dynamic vars.otp.extra %}", "{% dynamic vars.123 %}", '{% dynamic "otp" %}'])
    def test_dynamic_tag_grammar_rejects_non_identifier(self, text: str) -> None:
        with pytest.raises(PrettyplayError, match="the dynamic reference tag expects one Jinja identifier"):
            render_step(text, "action", StepMemory(), {"otp": "111"})

    def test_dynamic_same_name_from_two_sources_binds_both(self) -> None:
        """One name serves both sources in one step — each through its own runtime key."""
        memory = StepMemory()
        memory.publish({"item": "Book"})

        prepared = render_step(
            "open {% dynamic item %} then type {% dynamic vars.item %}", "action", memory, {"item": "token"}
        )

        assert prepared.dynamics == [
            DynamicBinding(name="item", source="memory", shape="str"),
            DynamicBinding(name="item", source="vars", shape="str"),
        ]
        assert prepared.dynamic_names == ["item", "vars.item"]  # first-reach order — two keys of one name
        assert prepared.instruction == "open <dynamic:item> then type <dynamic:vars.item>"
        assert prepared.addressing_text == "open {% dynamic item %} then type {% dynamic vars.item %}"

    def test_dynamic_same_name_from_two_sources_keeps_the_tag_order_and_the_dedup(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})

        prepared = render_step(
            "type {% dynamic vars.item %} for {% dynamic item %} and again {% dynamic vars.item %}",
            "action",
            memory,
            {"item": "token"},
        )

        assert [(b.name, b.source) for b in prepared.dynamics] == [("item", "vars"), ("item", "memory")]
        assert prepared.dynamic_names == ["vars.item", "item"]
        assert prepared.instruction == "type <dynamic:vars.item> for <dynamic:item> and again <dynamic:vars.item>"

    def test_every_placeholder_of_the_instruction_names_a_binding_key(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})

        prepared = render_step(
            "open {% dynamic item %} and enter {% dynamic vars.otp %} for {% dynamic vars.item %}",
            "action",
            memory,
            {"otp": "111", "item": "token"},
        )

        placeholders = re.findall(r"<dynamic:([^>]+)>", prepared.instruction)

        assert placeholders == ["item", "vars.otp", "vars.item"]
        assert set(placeholders) == set(prepared.dynamic_names)  # the placeholder carries the runtime key

    def test_authored_qualified_placeholder_literal_coexists_with_real_tag(self) -> None:
        prepared = render_step(
            "enter <dynamic:vars.otp> then {% dynamic vars.otp %}", "action", StepMemory(), {"otp": "1"}
        )

        assert prepared.instruction == "enter <dynamic:vars.otp> then <dynamic:vars.otp>"
        assert prepared.addressing_text == "enter <dynamic:vars.otp> then {% dynamic vars.otp %}"

    def test_lone_vars_dynamic_name_is_the_unavailable_memory_error(self) -> None:
        with pytest.raises(PrettyplayError) as excinfo:
            render_step("read {% dynamic vars %}", "action", StepMemory(), {"x": 1})

        assert "'vars'" in str(excinfo.value)
        assert "published capture" in str(excinfo.value)
        assert "the dynamic reference tag expects" not in str(excinfo.value)

    def test_inactive_branch_contributes_no_binding(self) -> None:
        prepared = render_step(
            "{% if false %}{% dynamic vars.otp %}{% endif %}done", "action", StepMemory(), {"otp": 1}
        )

        assert prepared.dynamics == []
        assert prepared.instruction == "done"
        assert prepared.addressing_text == "done"

    def test_raw_block_keeps_dynamic_tag_literal(self) -> None:
        prepared = render_step("{% raw %}{% dynamic vars.otp %} {% endraw %}", "action", StepMemory(), None)

        assert prepared.instruction == "{% dynamic vars.otp %} "
        assert prepared.addressing_text == "{% dynamic vars.otp %} "
        assert prepared.dynamics == []

    def test_authored_placeholder_literal_coexists_with_real_tag(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})

        prepared = render_step("open <dynamic:item> named {% dynamic item %}", "action", memory, None)

        assert prepared.instruction.count("<dynamic:item>") == 2
        assert prepared.instruction == "open <dynamic:item> named <dynamic:item>"
        assert prepared.addressing_text == "open <dynamic:item> named {% dynamic item %}"

    def test_dynamic_dotted_reference_tolerates_whitespace_around_the_dot(self) -> None:
        """``{% dynamic vars . otp %}`` — the spaced form Jinja's parser accepts — renders, not restore-fails."""
        prepared = render_step("fill {% dynamic vars . otp %} now", "action", StepMemory(), {"otp": "1"})

        assert prepared.instruction == "fill <dynamic:vars.otp> now"
        assert prepared.addressing_text == "fill {% dynamic vars . otp %} now"  # the span stays verbatim
        assert prepared.dynamics == [DynamicBinding(name="otp", source="vars", shape="str")]
        assert prepared.dynamic_names == ["vars.otp"]  # the key is canonical whatever the spacing

    def test_dynamic_reference_in_loop_body_dedups_the_binding_and_repeats_the_placeholder(self) -> None:
        prepared = render_step(
            "{% for i in [1, 2] %}[{% dynamic vars.otp %}]{% endfor %}", "action", StepMemory(), {"otp": 1}
        )

        assert prepared.instruction == "[<dynamic:vars.otp>][<dynamic:vars.otp>]"  # one placeholder per occurrence
        assert prepared.addressing_text == "[{% dynamic vars.otp %}][{% dynamic vars.otp %}]"  # the tag span twice
        assert prepared.dynamics == [DynamicBinding(name="otp", source="vars", shape="int")]  # one binding, not two

    @pytest.mark.parametrize(
        ("value", "shape"),
        [
            ("111", "str"),
            (7, "int"),
            (199.95, "float"),
            (True, "bool"),
            (None, "None"),
            ([1, 2], "list"),
            ({"login": "a", "password": "b"}, "dict: login, password"),
            ({}, "dict"),
            ({1: "a"}, "dict"),  # no string key to name
            (object(), "object"),
        ],
    )
    def test_binding_shape_names_the_type_never_the_value(self, value: object, shape: str) -> None:
        prepared = render_step("enter {% dynamic vars.value %}", "action", StepMemory(), {"value": value})

        assert prepared.dynamics == [DynamicBinding(name="value", source="vars", shape=shape)]

    def test_callable_input_shape_names_the_callback(self) -> None:
        fetch_otp = lambda: "111111"  # noqa: E731 — the plan's callable input

        prepared = render_step("enter {% dynamic vars.otp %}", "action", StepMemory(), {"otp": fetch_otp})

        assert prepared.dynamics == [DynamicBinding(name="otp", source="vars", shape="callback")]
        assert "111111" not in prepared.dynamics[0].shape  # the result exists only at execution

    def test_dict_shape_never_carries_a_value_and_caps_its_key_names(self) -> None:
        secret = {"token": "s3cret-value", **{f"key{number}": number for number in range(12)}}

        prepared = render_step("enter {% dynamic vars.data %}", "action", StepMemory(), {"data": secret})

        assert prepared.dynamics[0].shape == (
            "dict: token, key0, key1, key2, key3, key4, key5, key6, key7, key8, key9, key10"
        )
        assert "s3cret-value" not in prepared.dynamics[0].shape  # key names only — a value never renders

    def test_dynamic_tag_with_whitespace_control_keeps_its_span(self) -> None:
        prepared = render_step("A {%- dynamic vars.otp -%} B", "action", StepMemory(), {"otp": 1})

        assert prepared.instruction == "A<dynamic:vars.otp>B"  # the control characters still strip the output spaces
        assert prepared.addressing_text == "A{%- dynamic vars.otp -%}B"  # the address keeps the verbatim tag

    def test_dynamic_marker_collision_with_data_fails_loudly(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "\ue000dynamic 0 0000000000000000\ue001"})

        with (
            mock.patch.object(render_module.secrets, "token_hex", return_value="0000000000000000"),
            pytest.raises(PrettyplayError, match="marker appeared 2 times"),
        ):
            render_step("Say {{ name }} and {% dynamic vars.otp %}", "action", memory, {"otp": "1"})


class TestRenderStepLogic:
    """Logic tests: substitution, namespaces, capture declarations, authoring errors."""

    def test_render_substitutes_memory_value_into_instruction(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "Book"})

        prepared = render_step("Open the item named {{ name }}", "action", memory, None)

        assert prepared.instruction == "Open the item named Book"
        assert prepared.inputs == {}
        assert prepared.declarations == []
        assert prepared.has_declarations is False

    def test_render_reads_vars_namespace_separately_from_memory(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "Book"})

        prepared = render_step(
            "The page contains {{ name }} and {{ vars.expected }}", "assertion", memory, {"expected": "Details"}
        )

        assert prepared.instruction == "The page contains Book and Details"
        assert prepared.inputs == {"expected": "Details"}

    def test_render_capture_tag_declares_result_and_renders_empty(self) -> None:
        prepared = render_step("Read the first item name into {% var name %}", "action", StepMemory(), None)

        assert prepared.declarations == ["name"]
        assert prepared.has_declarations is True
        assert prepared.instruction == "Read the first item name into "

    def test_render_unicode_capture_name_preserves_its_tag_in_address(self) -> None:
        sentence = "Read the drink into {% var café %}"

        prepared = render_step(sentence, "action", StepMemory(), None)

        assert prepared.declarations == ["café"]
        assert prepared.instruction == "Read the drink into "
        assert prepared.addressing_text == sentence

    def test_render_inactive_branch_declares_nothing(self) -> None:
        prepared = render_step("{% if false %}{% var x %}{% endif %}click Save", "action", StepMemory(), None)

        assert prepared.declarations == []
        assert prepared.instruction == "click Save"

    def test_render_duplicate_capture_name_raises_authoring_error(self) -> None:
        with pytest.raises(PrettyplayError, match="x") as excinfo:
            render_step("{% var x %}{% var x %} go", "action", StepMemory(), None)

        assert "twice" in str(excinfo.value)

    def test_render_capture_in_loop_body_reached_twice_raises(self) -> None:
        with pytest.raises(PrettyplayError, match="x"):
            render_step("{% for i in [1, 2] %}{% var x %}{% endfor %}", "action", StepMemory(), None)

    def test_render_malformed_standard_jinja_is_an_authoring_error(self) -> None:
        with pytest.raises(PrettyplayError) as excinfo:
            render_step("{% if x %}", "action", StepMemory(), None)

        assert "if" in str(excinfo.value)
        assert "line 1" in str(excinfo.value)

    def test_render_expression_failure_is_an_authoring_error(self) -> None:
        with pytest.raises(PrettyplayError, match="failed to evaluate") as excinfo:
            render_step("Open {{ 1 / 0 }}", "action", StepMemory(), None)

        assert "{{ 1 / 0 }}" in str(excinfo.value)
        assert isinstance(excinfo.value.__cause__, ZeroDivisionError)

    @pytest.mark.parametrize("text", ["{% var vars %}", "{% var 1x %}"])
    def test_render_reserved_and_invalid_capture_names_raise(self, text: str) -> None:
        with pytest.raises(PrettyplayError, match="var"):
            render_step(text, "action", StepMemory(), None)

    def test_a_dotted_capture_name_is_malformed_so_runtime_keys_never_collide(self) -> None:
        """A capture name is a single Jinja identifier — a dotted one would collide with a call input key."""
        with pytest.raises(PrettyplayError, match="malformed"):
            render_step("Read {% var item.name %}", "action", StepMemory(), None)

    def test_render_unavailable_name_raises_naming_the_name(self) -> None:
        with pytest.raises(PrettyplayError, match="missing"):
            render_step("Open {{ missing }}", "action", StepMemory(), None)

    def test_render_missing_vars_input_names_the_qualified_name(self) -> None:
        with pytest.raises(PrettyplayError, match=r"vars\.x"):
            render_step("Show {{ vars.x }}", "action", StepMemory(), None)

    def test_render_capture_in_expectation_raises(self) -> None:
        with pytest.raises(PrettyplayError):
            render_step("The page shows {% var x %}", "assertion", StepMemory(), None)

        prepared = render_step("The page shows {% var x %}", "action", StepMemory(), None)

        assert prepared.declarations == ["x"]

    def test_render_same_step_cannot_read_its_own_capture(self) -> None:
        with pytest.raises(PrettyplayError, match="name"):
            render_step("Read {{ name }} and {% var name %}", "action", StepMemory(), None)

    def test_render_captured_value_containing_jinja_stays_literal(self) -> None:
        memory = StepMemory()
        memory.publish({"payload": "{{ boom }}"})

        prepared = render_step("Type {{ payload }}", "action", memory, None)

        assert prepared.instruction == "Type {{ boom }}"

    def test_render_author_written_default_and_is_defined_keep_behavior(self) -> None:
        default = render_step("{{ missing | default('n/a') }}", "action", StepMemory(), None)
        defined = render_step("{% if missing is defined %}x{% else %}y{% endif %}", "action", StepMemory(), None)

        assert default.instruction == "n/a"
        assert defined.instruction == "y"

    def test_render_raw_block_stays_literal(self) -> None:
        prepared = render_step("a {% raw %}{{ x }}{% endraw %} b", "action", StepMemory(), None)

        assert prepared.instruction == "a {{ x }} b"

    def test_render_memory_name_equal_to_input_name_keeps_both_accessible(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "mem"})

        prepared = render_step("{{ name }} and {{ vars.name }}", "action", memory, {"name": "in"})

        assert prepared.instruction == "mem and in"

    def test_render_does_not_mutate_memory(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "Book"})

        render_step("Read {{ name }} into {% var title %}", "action", memory, None)

        assert memory.snapshot() == {"name": "Book"}

    def test_render_reads_the_pre_step_snapshot(self) -> None:
        memory = StepMemory()
        memory.publish({"kind": "novel"})

        prepared = render_step("Read the {{ kind }} into {% var name %}", "action", memory, None)

        assert prepared.instruction == "Read the novel into "
        assert memory.snapshot() == {"kind": "novel"}

    def test_render_uses_a_fresh_environment_per_call(self) -> None:
        first = render_step("{% var a %}", "action", StepMemory(), None)
        second = render_step("{% var a %}", "action", StepMemory(), None)

        assert first.declarations == ["a"]
        assert second.declarations == ["a"]


class TestAddressingRender:
    """Logic tests: both texts of one render — the addressing-text scenarios of the design."""

    @pytest.mark.parametrize(
        ("source", "instruction"),
        [
            ("{# Ignore {% var hidden %} #}Read {% var actual %}", "Read "),
            (
                "{{ 'quoted \\' {% var hidden %} }}' }} {% var actual %}",
                "quoted ' {% var hidden %} }} ",
            ),
            (
                "{% set label = 'quoted \\' {% var hidden %} %}' %}{{ label }} {% var actual %}",
                "quoted ' {% var hidden %} %} ",
            ),
            ('{{ "backslash \\\\" }} {% var actual %}', "backslash \\ "),
        ],
        ids=["comment", "escaped-expression-quote", "escaped-block-quote", "escaped-backslash"],
    )
    def test_render_ignores_capture_syntax_in_comments_and_quoted_data(self, source: str, instruction: str) -> None:
        prepared = render_step(source, "action", StepMemory(), None)

        assert prepared.instruction == instruction
        assert prepared.addressing_text == instruction + "{% var actual %}"
        assert prepared.declarations == ["actual"]

    @pytest.mark.parametrize(
        "source",
        [
            '{{ "unterminated',
            "{{ vars.name",
            '{% set label = "unterminated',
            "{# unfinished comment {% var hidden %}",
            "{% raw %}unclosed {% var hidden %}",
            "{% raw %}unclosed {% endraw wrong %}",
            "{% 42 %}",
        ],
    )
    def test_render_malformed_scanner_boundaries_raise_authoring_error(self, source: str) -> None:
        memory = StepMemory()
        memory.publish({"existing": "preserved"})

        with pytest.raises(PrettyplayError, match="the step template is malformed"):
            render_step(source, "action", memory, None)

        assert memory.snapshot() == {"existing": "preserved"}

    def test_render_produces_both_texts_of_one_render(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "Book"})

        prepared = render_step(
            "For the item named {{ name }}, read its tags into {% var tags %}", "action", memory, None
        )

        assert prepared.instruction == "For the item named Book, read its tags into "
        assert prepared.addressing_text == "For the item named Book, read its tags into {% var tags %}"
        assert prepared.declarations == ["tags"]

    def test_render_both_texts_observe_one_snapshot_and_branches(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "Book", "kind": "short"})

        prepared = render_step(
            "{% if kind == 'short' %}The {{ name }} briefly{% else %}The {{ name }} at length{% endif %}"
            " — note {% var n %}",
            "action",
            memory,
            None,
        )

        assert prepared.instruction == "The Book briefly — note "
        assert prepared.addressing_text == "The Book briefly — note {% var n %}"
        assert "at length" not in prepared.addressing_text

    def test_render_nondeterministic_filter_is_evaluated_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls: list[str] = []

        def counted_choice(sequence: list[str]) -> str:
            calls.append("call")

            return "A" if len(calls) == 1 else "B"

        monkeypatch.setattr(jinja2.filters.random, "choice", counted_choice)

        prepared = render_step("Open {{ ['A', 'B']|random }} {% var found %}", "action", StepMemory(), None)

        assert len(calls) == 1
        assert prepared.instruction == "Open A "
        assert prepared.addressing_text == "Open A {% var found %}"
        assert prepared.declarations == ["found"]

    def test_render_preserves_reached_capture_tag_source(self) -> None:
        prepared = render_step(
            "A{%var x%}{% if false %}{% var hidden %}{% endif %}B{% var  y %}", "action", StepMemory(), None
        )

        assert prepared.instruction == "AB"
        assert prepared.addressing_text == "A{%var x%}B{% var  y %}"
        assert prepared.declarations == ["x", "y"]

    def test_render_data_never_reparsed_in_addressing_text(self) -> None:
        memory = StepMemory()
        memory.publish({"captured": "read {% var x %} then {{ y }}"})

        prepared = render_step("Echo {{ captured }}", "action", memory, None)

        assert prepared.instruction == "Echo read {% var x %} then {{ y }}"
        assert prepared.addressing_text == prepared.instruction
        assert prepared.declarations == []

    def test_plain_sentence_and_identical_render_share_one_address(self) -> None:
        from prettyplay.cache import StepIdentity, normalize_step_text  # noqa: PLC0415 — the addressing consumer

        memory = StepMemory()
        memory.publish({"name": "Book"})

        plain = render_step("Open the item named Book", "action", memory, None)
        template = render_step("Open the item named {{ name }}", "action", memory, None)

        assert plain.addressing_text == "Open the item named Book"
        assert template.addressing_text == "Open the item named Book"

        first = StepIdentity(
            cache_key="k", step_type="action", normalized_text=normalize_step_text(plain.addressing_text)
        )
        second = StepIdentity(
            cache_key="k", step_type="action", normalized_text=normalize_step_text(template.addressing_text)
        )

        assert first.filename == second.filename

    def test_render_marker_collision_with_data_fails_loudly(self) -> None:
        memory = StepMemory()
        memory.publish({"name": "\ue000capture 0 0000000000000000\ue001"})

        with (
            mock.patch.object(render_module.secrets, "token_hex", return_value="0000000000000000"),
            pytest.raises(PrettyplayError, match="marker"),
        ):
            render_step("Say {{ name }} and {% var x %}", "action", memory, None)


class TestStaticTag:
    """Logic tests: the explicit static form of the plain interpolation — the value enters both texts."""

    def test_static_tag_renders_like_the_plain_interpolation(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})

        tagged = render_step("code {% static vars.code %} and {% static item %}", "action", memory, {"code": "A1"})
        plain = render_step("code {{ vars.code }} and {{ item }}", "action", memory, {"code": "A1"})

        assert tagged.instruction == plain.instruction == "code A1 and Book"
        assert tagged.addressing_text == plain.addressing_text == "code A1 and Book"
        assert tagged.dynamics == []  # the channel stays closed — a static read never binds
        assert tagged.declarations == []

    @pytest.mark.parametrize(
        ("expression", "rendered"),
        [
            ("vars.tags | join(', ')", "a, b"),
            ("vars.number + 1", "2"),
            ("vars.text ~ '!'", "x!"),
            ("'literal'", "literal"),
        ],
    )
    def test_static_tag_accepts_any_jinja_expression(self, expression: str, rendered: str) -> None:
        inputs = {"tags": ["a", "b"], "number": 1, "text": "x"}

        prepared = render_step(f"show {{% static {expression} %}}", "action", StepMemory(), inputs)

        assert prepared.instruction == f"show {rendered}"
        assert prepared.addressing_text == f"show {rendered}"
        assert prepared.dynamics == []

    def test_static_tag_with_whitespace_control(self) -> None:
        prepared = render_step("A {%- static vars.code -%} B", "action", StepMemory(), {"code": "1"})

        assert prepared.instruction == prepared.addressing_text == "A1B"

    def test_static_tag_of_a_callable_renders_its_str_form(self) -> None:
        fetch = lambda: "111"  # noqa: E731 — the plan's callable input

        prepared = render_step("enter {% static vars.otp %}", "action", StepMemory(), {"otp": fetch})

        assert prepared.instruction == f"enter {fetch}"  # callables belong behind the dynamic tag
        assert prepared.dynamics == []

    def test_empty_static_tag_is_malformed(self) -> None:
        with pytest.raises(PrettyplayError, match="the step template is malformed"):
            render_step("show {% static %}", "action", StepMemory(), None)

    def test_static_tag_of_an_unavailable_name_fails_naming_it(self) -> None:
        with pytest.raises(PrettyplayError, match=r"'vars\.missing' is undefined"):
            render_step("show {% static vars.missing %}", "action", StepMemory(), None)

    def test_static_tag_in_an_inactive_branch_renders_nothing(self) -> None:
        prepared = render_step(
            "{% if false %}{% static vars.code %}{% endif %}done", "action", StepMemory(), {"code": "1"}
        )

        assert prepared.instruction == prepared.addressing_text == "done"

    def test_static_tag_inside_a_raw_block_stays_literal(self) -> None:
        prepared = render_step("{% raw %}{% static vars.code %}{% endraw %}", "action", StepMemory(), None)

        assert prepared.instruction == prepared.addressing_text == "{% static vars.code %}"

    def test_static_tag_string_carrying_a_dynamic_tag_keeps_the_span_scan_in_sync(self) -> None:
        prepared = render_step(
            '{% static "{% dynamic vars.code %}" %}|{% dynamic vars.code %}|{% var name %}',
            "action",
            StepMemory(),
            {"code": "1"},
        )

        assert prepared.instruction == "{% dynamic vars.code %}|<dynamic:vars.code>|"
        assert prepared.addressing_text == "{% dynamic vars.code %}|{% dynamic vars.code %}|{% var name %}"
        assert [binding.name for binding in prepared.dynamics] == ["code"]
        assert prepared.declarations == ["name"]

    def test_static_and_dynamic_tags_coexist_in_one_sentence(self) -> None:
        prepared = render_step(
            "enter {% static vars.code %} then {% dynamic vars.otp %}",
            "action",
            StepMemory(),
            {"code": "A1", "otp": "111"},
        )

        assert prepared.instruction == "enter A1 then <dynamic:vars.otp>"
        assert prepared.addressing_text == "enter A1 then {% dynamic vars.otp %}"
        assert [binding.name for binding in prepared.dynamics] == ["otp"]

    def test_static_tag_addresses_exactly_like_the_plain_interpolation(self) -> None:
        from prettyplay.cache import StepIdentity, normalize_step_text  # noqa: PLC0415 — the addressing consumer

        tagged = render_step("enter {% static vars.code %}", "action", StepMemory(), {"code": "A1"})
        plain = render_step("enter {{ vars.code }}", "action", StepMemory(), {"code": "A1"})

        first = StepIdentity(
            cache_key="k", step_type="action", normalized_text=normalize_step_text(tagged.addressing_text)
        )
        second = StepIdentity(
            cache_key="k", step_type="action", normalized_text=normalize_step_text(plain.addressing_text)
        )

        assert first.filename == second.filename
