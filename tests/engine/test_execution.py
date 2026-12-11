"""Tests for the run_step_code execution routine of the prettyplay.engine cell."""

import inspect
import logging
import sys
from collections.abc import Callable
from functools import partial
from unittest import mock

import pytest
from playwright.sync_api import Error
from prettyplay.driver import PageFacade
from prettyplay.driver.page import _DialogRouter
from prettyplay.engine import format_step_error, resolve_dynamics, run_step_code
from prettyplay.engine.renderer import DynamicBinding, StepMemory
from prettyplay.failures import PrettyplayError

#: the generated import header — executes on the calling thread, inert without a Playwright session
GENERATED_HEADER_CODE = "from playwright.sync_api import expect\n\n\ndef step(page):\n    assert page is not None\n"


class RawPage:
    """The genuine-page stand-in handed to the step function inside the run primitive."""

    def __init__(self) -> None:
        self.seen_failures: list[BaseException] = []
        self.seen_values: list[object] = []
        self.default_timeouts: list[float] = []

    def remember(self, failure: BaseException) -> None:
        self.seen_failures.append(failure)

    def observe(self, value: object) -> None:
        self.seen_values.append(value)

    def set_default_timeout(self, timeout: float) -> None:
        self.default_timeouts.append(timeout)


class RecordingHandle:
    """Minimal PageFacade-shaped fake: ``run`` records the action and executes it against the raw page."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Callable[[RawPage], object]]] = []
        self.raw = RawPage()

    def run(self, action: Callable[[RawPage], object]) -> object:
        self.calls.append(("run", action))

        return action(self.raw)


class TestRunStepCodeContract:
    """Contract tests: facade import, exact signature of the routine."""

    def test_run_step_code_importable_from_facade(self) -> None:
        assert callable(run_step_code)

    def test_signature_matches_contract(self) -> None:
        signature = inspect.signature(run_step_code)
        parameters = list(signature.parameters.values())

        assert [parameter.name for parameter in parameters] == [
            "code",
            "page",
            "action_timeout_ms",
            "baseline_timeout_ms",
            "dynamics",
            "vars",
            "memory",
        ]
        assert parameters[0].annotation in (str, "str")
        assert parameters[1].annotation in (PageFacade, PageFacade.__name__)
        assert parameters[2].kind == inspect.Parameter.KEYWORD_ONLY
        assert parameters[2].default is None
        assert parameters[3].kind == inspect.Parameter.KEYWORD_ONLY
        assert parameters[3].default == 30_000.0
        assert parameters[4].kind == inspect.Parameter.KEYWORD_ONLY
        assert parameters[4].default is None
        assert parameters[5].kind == inspect.Parameter.KEYWORD_ONLY
        assert parameters[5].default is None
        assert parameters[6].kind == inspect.Parameter.KEYWORD_ONLY
        assert parameters[6].default is None
        assert signature.return_annotation == dict[str, str] | None

    def test_returning_step_function_dictionary_comes_back(self) -> None:
        handle = RecordingHandle()
        code = 'def step(page):\n    return {"name": "Dune"}\n'

        result = run_step_code(code, handle)

        assert result == {"name": "Dune"}

    def test_none_returning_step_function_comes_back_as_none(self) -> None:
        handle = RecordingHandle()
        code = "def step(page):\n    return None\n"

        result = run_step_code(code, handle)

        assert result is None

    def test_step_code_namespace_exposes_no_context(self) -> None:
        handle = RecordingHandle()
        code = 'def step(page):\n    return {"seen": step_inputs["vars"]["item"]}\n'

        with pytest.raises(NameError, match="step_inputs"):  # self-contained code: no context global exists
            run_step_code(code, handle)


class TestResolveDynamicsContract:
    """Contract tests: facade import, exact signature of the resolver routine."""

    def test_resolve_dynamics_importable_from_facade(self) -> None:
        assert callable(resolve_dynamics)

    def test_resolve_dynamics_listed_in_the_facade_all(self) -> None:
        import prettyplay.engine  # noqa: PLC0415 — cell facade check

        assert "resolve_dynamics" in prettyplay.engine.__all__

    def test_signature_matches_contract(self) -> None:
        signature = inspect.signature(resolve_dynamics)
        parameters = list(signature.parameters.values())

        assert [parameter.name for parameter in parameters] == ["bindings", "vars", "memory"]
        assert parameters[0].annotation == list[DynamicBinding]
        assert parameters[1].annotation == dict[str, object] | None
        assert parameters[2].annotation == StepMemory
        assert signature.return_annotation == dict[str, object]


class TestRunStepCodeLogic:
    """Logic tests: the run primitive as the single boundary, exception identity, isolation."""

    def test_run_step_code_runs_the_whole_step_through_the_run_primitive(self) -> None:
        handle = RecordingHandle()

        assert run_step_code(GENERATED_HEADER_CODE, handle) is None  # the header code's step returns None implicitly

        assert len(handle.calls) == 1  # one run unit — the whole step-function call

    def test_the_probe_bound_sets_and_restores_the_page_default_timeout_inside_the_worker(self) -> None:
        handle = RecordingHandle()
        code = "def step(page):\n    return {'name': str(page is not None)}\n"

        result = run_step_code(code, handle, action_timeout_ms=8000)

        assert result == {"name": "True"}
        # set before the step call, restored to the library default after — the probe never leaks
        assert handle.raw.default_timeouts == [8000, 30_000.0]

    def test_the_probe_bound_restores_the_passed_baseline(self) -> None:
        handle = RecordingHandle()
        code = "def step(page):\n    return None\n"

        run_step_code(code, handle, action_timeout_ms=8000, baseline_timeout_ms=60_000)

        assert handle.raw.default_timeouts == [8000, 60_000]  # the configured browser timeout baseline

    def test_the_probe_bound_restores_on_a_failing_step(self) -> None:
        handle = RecordingHandle()
        code = "def step(page):\n    raise AssertionError('boom')\n"

        with pytest.raises(AssertionError, match="boom"):
            run_step_code(code, handle, action_timeout_ms=8000)

        assert handle.raw.default_timeouts == [8000, 30_000.0]  # the finally restores on the failure path too

    def test_without_the_probe_bound_no_timeout_is_set(self) -> None:
        handle = RecordingHandle()

        run_step_code(GENERATED_HEADER_CODE, handle)

        assert handle.raw.default_timeouts == []  # the normal default timeouts apply untouched
        kind, action = handle.calls[0]
        assert kind == "run"
        assert callable(action)
        assert action.__name__ == "step"  # the resolved namespace["step"] itself — no wrapper built here

    def test_result_passes_through_as_the_same_object(self) -> None:
        handle = RecordingHandle()
        code = (
            "def step(page):\n"
            '    result = {"name": "Dune", "kind": "book"}\n'
            "    page.observe(result)\n"
            "    return result\n"
        )

        returned = run_step_code(code, handle)

        assert returned is handle.raw.seen_values[0]  # identity — no re-wrapping through either boundary
        assert returned == {"name": "Dune", "kind": "book"}  # values verbatim

    def test_result_rides_the_single_run_unit(self) -> None:
        handle = RecordingHandle()
        code = 'def step(page):\n    return {"name": "Dune"}\n'

        returned = run_step_code(code, handle)

        assert len(handle.calls) == 1  # one run unit — the result is its outcome, no second boundary crossing
        assert returned == {"name": "Dune"}

    def test_run_step_code_propagates_step_failures_untouched(self) -> None:
        handle = RecordingHandle()
        code = (
            "def step(page):\n"
            "    try:\n"
            "        raise AssertionError('boom')\n"
            "    except AssertionError as failure:\n"
            "        page.remember(failure)\n"
            "        raise\n"
        )

        with pytest.raises(AssertionError, match="boom") as caught:
            run_step_code(code, handle)

        assert len(handle.raw.seen_failures) == 1
        assert caught.value is handle.raw.seen_failures[0]  # identity preserved — the very object raised inside

    def test_syntax_error_propagates_outward(self) -> None:
        handle = RecordingHandle()

        with pytest.raises(SyntaxError):
            run_step_code("def step(page):\n    page.goto(\n", handle)

        assert handle.calls == []  # the compile failure happens on the calling thread — no run unit at all

    def test_code_without_step_function_raises_outward(self) -> None:
        handle = RecordingHandle()

        with pytest.raises(KeyError):
            run_step_code("def other(page):\n    pass\n", handle)

        assert handle.calls == []  # the resolution failure happens on the calling thread — no run unit at all

    def test_namespace_is_isolated_between_calls(self) -> None:
        first = RecordingHandle()
        second = RecordingHandle()

        run_step_code("MARKER = 'first'\n\ndef step(page):\n    assert MARKER == 'first'\n", first)

        with pytest.raises(NameError):  # the first code's MARKER did not leak into the second namespace
            run_step_code("def step(page):\n    assert MARKER == 'first'\n", second)

    def test_step_module_not_registered_in_sys_modules(self) -> None:
        run_step_code("def step(page):\n    assert page is not None\n", RecordingHandle())

        assert "<prettyplay-step>" not in sys.modules
        assert [name for name in sys.modules if "prettyplay-step" in name] == []


class TestResolveDynamicsLogic:
    """Logic tests: source resolution, callable firing, the defensive loud errors."""

    def test_resolves_vars_and_memory_bindings_in_first_reach_order(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})
        bindings = [
            DynamicBinding(name="otp", source="vars"),
            DynamicBinding(name="item", source="memory"),
        ]

        values = resolve_dynamics(bindings, {"otp": "111"}, memory)

        assert values == {"vars.otp": "111", "item": "Book"}  # the call input under its qualified key

    def test_callable_vars_value_fires_and_keeps_its_result(self) -> None:
        def fetch_otp() -> str:
            return "111"

        values = resolve_dynamics([DynamicBinding(name="otp", source="vars")], {"otp": fetch_otp}, StepMemory())

        assert values == {"vars.otp": "111"}

    def test_one_name_from_two_sources_resolves_through_two_keys(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})
        bindings = [
            DynamicBinding(name="item", source="memory"),
            DynamicBinding(name="item", source="vars"),
        ]

        values = resolve_dynamics(bindings, {"item": "token"}, memory)

        assert values == {"item": "Book", "vars.item": "token"}  # the capture and the call input of one name

    def test_several_memory_bindings_resolve_through_one_snapshot(self) -> None:
        """Two captures of one resolution read a single snapshot — each under its bare key, in binding order."""
        memory = StepMemory()
        memory.publish({"item": "Book", "user": "Ada"})
        bindings = [DynamicBinding(name="item", source="memory"), DynamicBinding(name="user", source="memory")]

        with mock.patch.object(memory, "snapshot", wraps=memory.snapshot) as snapshot:
            values = resolve_dynamics(bindings, None, memory)

        assert values == {"item": "Book", "user": "Ada"}
        assert list(values) == ["item", "user"]  # first-reach order — the bare capture keys
        assert snapshot.call_count == 1  # one snapshot serves every memory binding of the resolution

    def test_resolve_dynamics_missing_vars_name_raises_loudly(self) -> None:
        with pytest.raises(PrettyplayError) as excinfo:
            resolve_dynamics([DynamicBinding(name="otp", source="vars")], None, StepMemory())

        assert "'vars.otp'" in str(excinfo.value)  # the defensive direct-caller branch
        assert "call input" in str(excinfo.value)

    def test_resolve_dynamics_missing_memory_name_raises_loudly(self) -> None:
        with pytest.raises(PrettyplayError) as excinfo:
            resolve_dynamics([DynamicBinding(name="item", source="memory")], None, StepMemory())

        assert "'item'" in str(excinfo.value)  # symmetric with the vars branch
        assert "published capture" in str(excinfo.value)


class TestRunStepCodeDynamics:
    """Logic tests: the per-execution DYNAMICS write — replace, freshness, hygiene."""

    def test_run_step_code_writes_resolved_values_before_the_step_call(self) -> None:
        handle = RecordingHandle()
        memory = StepMemory()
        memory.publish({"item": "Book"})
        code = (
            'DYNAMICS = {"item": "stale", "junk": "leftover"}\n'
            "def step(page):\n"
            '    return {"seen": DYNAMICS["item"], "residue": "junk" in DYNAMICS}\n'
        )

        result = run_step_code(code, handle, dynamics=[DynamicBinding(name="item", source="memory")], memory=memory)

        assert result == {"seen": "Book", "residue": False}
        # the stale value is gone (update) and the unmentioned key too (clear): replace, not merge

    def test_callable_dynamic_fires_once_per_execution(self) -> None:
        memory = StepMemory()
        values = ["111", "222"]
        fires = 0

        def counter() -> str:
            nonlocal fires

            fires += 1
            return values.pop(0) if values else "x"

        code = 'def step(page):\n    return {"otp": DYNAMICS["vars.otp"]}\n'
        run_closure = partial(
            run_step_code,
            code,
            RecordingHandle(),
            dynamics=[DynamicBinding(name="otp", source="vars")],
            vars={"otp": counter},
            memory=memory,
        )

        first = run_closure()
        second = run_closure()

        assert fires == 2  # one fire per execution — the closure re-resolves on every invocation
        assert first == {"otp": "111"}
        assert second == {"otp": "222"}

    def test_memory_dynamic_reads_latest_published_capture(self) -> None:
        memory = StepMemory()
        memory.publish({"item": "Book"})
        code = 'def step(page):\n    return DYNAMICS["item"]\n'
        bindings = [DynamicBinding(name="item", source="memory")]

        first = run_step_code(code, RecordingHandle(), dynamics=bindings, memory=memory)
        memory.publish({"item": "Tome"})
        second = run_step_code(code, RecordingHandle(), dynamics=bindings, memory=memory)

        assert first == "Book"
        assert second == "Tome"  # a republished capture is what the subsequent execution observes

    def test_non_string_dynamic_keeps_native_type(self) -> None:
        code = 'def step(page):\n    return {"t": type(DYNAMICS["vars.total"]).__name__}\n'

        result = run_step_code(
            code, RecordingHandle(), dynamics=[DynamicBinding(name="total", source="vars")], vars={"total": 199.95}
        )

        assert result == {"t": "float"}  # no stringification on the dynamic channel

    def test_callable_failure_names_its_input_and_chains_the_cause(self) -> None:
        handle = RecordingHandle()

        def boom() -> str:
            raise RuntimeError("mailbox unreachable")

        with pytest.raises(PrettyplayError) as excinfo:
            run_step_code(
                'def step(page):\n    return {"otp": DYNAMICS["vars.otp"]}\n',
                handle,
                dynamics=[DynamicBinding(name="otp", source="vars")],
                vars={"otp": boom},
            )

        assert str(excinfo.value) == "the dynamic input 'otp' failed to resolve: mailbox unreachable"

        assert isinstance(excinfo.value.__cause__, RuntimeError)  # the original stays the cause
        assert handle.calls == []  # the resolution failure happens before the step call — no run unit at all

    def test_a_resolved_callable_failure_is_formatted_with_the_input_name(self) -> None:
        def boom() -> str:
            raise RuntimeError("mailbox unreachable")

        with pytest.raises(PrettyplayError) as excinfo:
            resolve_dynamics([DynamicBinding(name="otp", source="vars")], {"otp": boom}, StepMemory())

        assert format_step_error(excinfo.value) == (
            "PrettyplayError: the dynamic input 'otp' failed to resolve: mailbox unreachable"
        )

    def test_dynamics_dict_created_when_code_defines_none(self) -> None:
        code = 'def step(page):\n    return {"otp": DYNAMICS["vars.otp"]}\n'

        result = run_step_code(
            code, RecordingHandle(), dynamics=[DynamicBinding(name="otp", source="vars")], vars={"otp": "111"}
        )

        assert result == {"otp": "111"}  # the executor created and bound the dict the code never defined

    def test_the_module_dict_holds_exactly_the_declared_keys(self) -> None:
        """A call input occupies its qualified key alone — the bare name is never aliased."""
        code = (
            "DYNAMICS = {}\n"
            "def step(page):\n"
            '    return {"keys": sorted(DYNAMICS), "input": DYNAMICS["vars.otp"], "bare": "otp" in DYNAMICS}\n'
        )

        result = run_step_code(
            code, RecordingHandle(), dynamics=[DynamicBinding(name="otp", source="vars")], vars={"otp": "111"}
        )

        assert result == {"keys": ["vars.otp"], "input": "111", "bare": False}

    def test_a_bare_read_of_a_qualified_declaration_raises_key_error(self) -> None:
        code = 'DYNAMICS = {}\ndef step(page):\n    return DYNAMICS["otp"]\n'

        with pytest.raises(KeyError):  # nothing is fabricated for a key the sentence did not declare
            run_step_code(
                code, RecordingHandle(), dynamics=[DynamicBinding(name="otp", source="vars")], vars={"otp": "111"}
            )

    def test_no_dynamics_execution_is_byte_identical(self) -> None:
        handle = RecordingHandle()
        code = 'DYNAMICS = {"item": "own"}\ndef step(page):\n    return DYNAMICS["item"]\n'

        result = run_step_code(code, handle)

        assert result == "own"
        assert len(handle.calls) == 1  # the code's own dict untouched — the whole write step is skipped


class FakeStockWaiter:
    """Fake stock event waiter of ``expect_event``/``expect_popup``: fed by the page event.

    The page hands the fired event's payload to the armed waiter inside the
    ``with`` block; ``value`` stays readable after the block, as with the
    stock waiter.
    """

    def __init__(self) -> None:
        self._payload: object = None
        self._delivered = False

    def deliver(self, payload: object) -> None:
        """Hand the fired event's payload to the armed waiter."""
        self._payload = payload
        self._delivered = True

    def __enter__(self) -> "FakeStockWaiter":
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        return None  # the payload stays readable after the block

    @property
    def value(self) -> object:
        """The event payload; reading before the event fired fails loudly."""
        assert self._delivered, "value read before the event fired"
        return self._payload


class FakeStepDialog:
    """Fake Playwright dialog of a step capture; mirrors the driver's handled-state guard."""

    def __init__(self, message: str) -> None:
        self.message = message
        self.state = "open"
        self.accept_calls = 0

    def accept(self, prompt_text: str | None = None) -> None:
        if self.state != "open":
            raise Error("Cannot accept dialog which is already handled!")
        self.state = "accepted"
        self.accept_calls += 1


class FakeCloseContext:
    """Fake isolated browser context behind a capture page."""

    def __init__(self) -> None:
        self.close_calls = 0

    def close(self) -> None:
        self.close_calls += 1


class FakeDialogCapturePage:
    """Fake genuine page of the taught dialog capture: the Delete click fires the dialog.

    The fired dialog dispatches to the registered routing handler (the router
    records it) and to the armed stock capture alike — exactly the interplay of
    the runtime wiring with the prompt-taught idiom.
    """

    def __init__(self, router: _DialogRouter) -> None:
        self._router = router
        self.dialog = FakeStepDialog("Delete?")
        self._armed: FakeStockWaiter | None = None
        self.calls: list[tuple[str, ...]] = []
        self.context = FakeCloseContext()

    def expect_event(self, event: str) -> FakeStockWaiter:
        self.calls.append(("expect_event", event))
        self._armed = FakeStockWaiter()
        return self._armed

    def get_by_role(self, role: str, name: str | None = None) -> "FakeDialogButton":
        self.calls.append(("get_by_role", role, name))
        return FakeDialogButton(self)

    def fire_dialog(self) -> None:
        """Dispatch the dialog event to the routing handler and the armed capture."""
        self._router.record(self.dialog)
        if self._armed is not None:
            self._armed.deliver(self.dialog)


class FakeDialogButton:
    """Fake located button: the click fires the page's dialog event."""

    def __init__(self, page: FakeDialogCapturePage) -> None:
        self._page = page

    def click(self) -> None:
        self._page.calls.append(("click",))
        self._page.fire_dialog()


class FakePopupPage:
    """Fake popup page: ``bring_to_front`` records; the popup fires one unclaimed dialog."""

    def __init__(self, router: _DialogRouter) -> None:
        self._router = router
        self.dialog = FakeStepDialog("Leave the site?")
        self.front_calls = 0

    def bring_to_front(self) -> None:
        self.front_calls += 1
        self._router.record(self.dialog)  # the popup's own dialog — no capture armed for it


class FakePopupCapturePage:
    """Fake genuine page of the taught popup capture: the docs link opens the popup."""

    def __init__(self, popup: FakePopupPage) -> None:
        self._popup = popup
        self._armed: FakeStockWaiter | None = None
        self.calls: list[tuple[str, ...]] = []
        self.context = FakeCloseContext()

    def expect_popup(self) -> FakeStockWaiter:
        self.calls.append(("expect_popup",))
        self._armed = FakeStockWaiter()
        return self._armed

    def get_by_role(self, role: str, name: str | None = None) -> "FakePopupLink":
        self.calls.append(("get_by_role", role, name))
        return FakePopupLink(self)

    def open_popup(self) -> None:
        """Dispatch the popup event to the armed capture."""
        assert self._armed is not None, "the popup fired with no capture armed"
        self._armed.deliver(self._popup)


class FakePopupLink:
    """Fake located link: the click opens the page's popup."""

    def __init__(self, page: FakePopupCapturePage) -> None:
        self._page = page

    def click(self) -> None:
        self._page.calls.append(("click",))
        self._page.open_popup()


def capture_handle(page: object) -> PageFacade:
    """Build a hand-built PageFacade over a capture page; the context is the page's own."""
    return PageFacade(page, page.context)  # type: ignore[attr-defined]


class TestRunStepCodeStockCaptures:
    """Logic tests: the dialog/popup capture forms run as step code."""

    def test_taught_dialog_capture_resolves_once_through_the_router_interplay(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        router = _DialogRouter(accept_dialogs=True)
        page = FakeDialogCapturePage(router)
        handle = capture_handle(page)
        handle._router = router  # the session wiring: the routing handler records into the shared router
        code = (
            "def step(page) -> None:\n"
            "    with page.expect_event('dialog') as info:\n"
            "        page.get_by_role('button', name='Delete').click()\n"
            "    dialog = info.value\n"
            "    assert dialog.message == 'Delete?'\n"
            "    dialog.accept()\n"
        )

        with caplog.at_level(logging.WARNING, logger="prettyplay"):
            run_step_code(code, handle)

        assert page.calls == [
            ("expect_event", "dialog"),
            ("get_by_role", "button", "Delete"),
            ("click",),
        ]
        assert page.dialog.accept_calls == 1  # resolved exactly once — by the capture, never the router
        assert page.dialog.state == "accepted"
        assert router._pending == []  # the recorded entry drained through the already-handled skip
        assert [record for record in caplog.records if record.levelno >= logging.WARNING] == []  # the skip is silent

    def test_taught_popup_capture_opens_the_popup_and_the_router_takes_its_dialog(self) -> None:
        router = _DialogRouter(accept_dialogs=True)
        popup = FakePopupPage(router)
        page = FakePopupCapturePage(popup)
        handle = capture_handle(page)
        handle._router = router
        code = (
            "def step(page) -> None:\n"
            "    with page.expect_popup() as popup_info:\n"
            "        page.get_by_role('link', name='Open docs').click()\n"
            "    popup = popup_info.value\n"
            "    popup.bring_to_front()\n"
        )

        run_step_code(code, handle)

        assert page.calls == [
            ("expect_popup",),
            ("get_by_role", "link", "Open docs"),
            ("click",),
        ]
        assert popup.front_calls == 1  # the taught flow reached the popup page itself
        assert popup.dialog.state == "accepted"  # the popup's unclaimed dialog — the unit-tail resolver took it
        assert popup.dialog.accept_calls == 1
        assert router._pending == []
