"""The unified LLM port of the library and the provider factory."""

from ..config import PrettyConfig
from ..engine.renderer import DynamicBinding
from .models import ComplianceFinding, FailureClassification, GroupFailureClassification, ScenarioStep


class LLMProvider:
    """The single LLM port: step code generation, failure classification, the group diagnosis and the verdict."""

    def generate_step_code(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        previous_steps: list[ScenarioStep],
        group_prompt: str | None,
        inputs: dict[str, object],
        declarations: list[str],
        dynamics: list[DynamicBinding],
        snapshot: str,
        structure: str,
        page_url: str | None,
        screenshot: bytes | None,
        skill: str,
        attempt_history: list[str],
        recommendation: str | None,
        guidance: str | None,
    ) -> str:
        """Generate step code of the fixed form working through the standard Playwright sync API.

        Args:
            prompt: the system prompt text supplied by the calling engine;
                applied verbatim as the system message.
            user_instructions: the project's code style instructions supplied
                by the calling engine from the generation_prompt setting;
                empty — the request carries no instructions block, non-empty —
                rendered verbatim as a separate USER INSTRUCTIONS block of the
                user content, identically in both implementations.
            instruction: the prepared instruction of the step — the rendered
                plain-text sentence with actual values embedded; rendered as
                the STEP block; the raw template sentence never reaches the
                request.
            step_type: the type of the step; rendered as a STEP TYPE line
                immediately before the STEP line, identically in both
                implementations; takes no part in step addressing.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order — each the prepared
                instruction recorded at the step's execution plus its
                permanent group membership; rendered by the provider
                implementations as the PREVIOUS STEPS block with the group
                entries marked, identically in both.
            group_prompt: the group prompt of the current step's group;
                None — an ordinary step, no GROUP PROMPT block; non-empty —
                rendered by the provider implementations verbatim as a
                separate GROUP PROMPT block immediately before the PREVIOUS
                STEPS block, identically in both; takes no part in step
                addressing.
            inputs: the call-local input bindings of the step; non-empty —
                rendered by the provider implementations as the INPUTS block
                immediately after the STEP line, one ``name = value`` line
                per binding, identically in both; a dynamic call input renders in
                the DYNAMICS block alone, never here; empty — no block.
            declarations: the declared result names of the step; non-empty —
                rendered by the provider implementations as the RESULTS
                block immediately after the INPUTS block stating the result
                contract — the code returns a dictionary of exactly the
                declared names to non-blank strings observed on the page;
                empty — no block, the success-without-result code form.
            dynamics: the dynamic bindings of the step, in first-reach
                order; non-empty — rendered by the provider implementations
                as the DYNAMICS block immediately after the RESULTS block
                (after the INPUTS block when no declarations), one line per
                binding naming the source phrase, the value shape and the
                ``DYNAMICS["name"]`` access form, identically in both; the
                INPUTS block carries the static bindings only — the
                builders never render a resolved value; empty — no block,
                the request byte-identical to the dynamics-free form.
            snapshot: the accessibility snapshot of the current page.
            structure: the rendered structural element registry of the
                current page — one line per interactive element with its
                runtime-verified unique selector; non-empty — rendered by
                the provider implementations as its own PAGE STRUCTURE
                block immediately after the PAGE SNAPSHOT block of the
                user content, identically in both; empty — no block, the
                request identical to the snapshot-only one; supplied by
                the engine and steering generation paths.
            page_url: the current URL of the page; non-empty — rendered by
                the provider implementations as its own PAGE URL line
                immediately after the PAGE STRUCTURE block of the user
                content, identically in both; None — no line; supplied by
                the engine and steering generation paths.
            screenshot: an optional PNG image of the page; passed only when
                the project enables screenshots.
            skill: the packaged Playwright skill — battle-tested idioms and
                failure-avoidance patterns
                supplied by the calling engine — rendered as the PLAYWRIGHT SKILL
                block after the scenario inputs of the user content,
                identically in both implementations; guidance, not an
                allowlist — everything standard stays allowed.
            attempt_history: the rendered per-step attempt records — every
                record a complete multi-line verbatim record composed by the
                calling engine, the original cached code anchored as record 0
                when it exists, the last record the code being fixed;
                non-empty — rendered as a separate HISTORY block after the
                USER INSTRUCTIONS block, every record verbatim, no
                collapsing, no size limits; empty — no block; the list takes
                the place of the former existing_code, error and
                guidance_history inputs.
            recommendation: the diagnosis of the classification that preceded
                the regeneration; non-empty — rendered as a separate
                RECOMMENDATION block after the HISTORY block, None — no
                block.
            guidance: the engineer guidance message of the interactive
                steering; non-empty — rendered as a separate USER GUIDANCE
                block, None — no block.

        Returns:
            The generated step code of the fixed form, working through the
            standard Playwright sync API — imports from playwright.sync_api
            and the Python standard library only, global at the top level of
            the code block.

        Raises:
            NotImplementedError: the port itself carries no implementation.
        """
        raise NotImplementedError("LLMProvider is a port; use create_provider() to select an implementation")

    def classify_step_failure(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        step_text: str,
        code: str,
        error: str,
        snapshot: str,
        screenshot: bytes | None,
    ) -> FailureClassification:
        """Classify a failed cached step — the former classify_failure, renamed nominally.

        Args:
            prompt: the system prompt text supplied by the calling engine;
                applied verbatim as the system message.
            user_instructions: the project's classification guidance supplied
                by the calling engine from the classification_prompt setting;
                empty — the request carries no instructions block, non-empty —
                rendered verbatim as a separate USER INSTRUCTIONS block placed
                last of the user content, identically in both implementations.
            step_text: the sentence of the failed step — the prepared
                instruction, never the raw template sentence; a non-template
                step passes its sentence unchanged.
            code: the existing step code that failed.
            error: the human-readable description of the failure.
            snapshot: the accessibility snapshot of the current page.
            screenshot: an optional PNG image of the page; passed only when
                the project enables screenshots.

        Returns:
            The classification verdict.

        Raises:
            NotImplementedError: the port itself carries no implementation.
        """
        raise NotImplementedError("LLMProvider is a port; use create_provider() to select an implementation")

    def classify_group_failure(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        group_prompt: str,
        group_steps: list[str],
        previous_steps: list[ScenarioStep],
        step_text: str,
        attempt_history: list[str],
        snapshot: str,
        screenshot: bytes | None,
    ) -> GroupFailureClassification:
        """Diagnose a failed group step with the whole interaction in view.

        Args:
            prompt: the group diagnosis system prompt supplied by the calling
                engine; applied verbatim as the system message.
            user_instructions: the project's classification guidance supplied
                by the calling engine from the classification_prompt setting;
                the diagnosis request carries them exactly as a classification
                request does — empty, no instructions block; non-empty,
                rendered verbatim as a separate USER INSTRUCTIONS block placed
                last of the user content, identically in both implementations.
            group_prompt: the group prompt of the diagnosed group, verbatim.
            group_steps: the composed verbatim traces of the group's steps in
                execution order — each the prepared instruction, the outcome
                and the URL before -> after transition, supplied by the
                calling engine.
            previous_steps: the typed scenario records of the previous steps
                of the test, in execution order — each the prepared
                instruction recorded at the step's execution plus its
                permanent group membership; rendered by the provider
                implementations as the PREVIOUS STEPS block immediately before
                the GROUP STEPS block with the group entries marked,
                identically in both; empty — no block.
            step_text: the prepared instruction of the failed step — never
                the raw template sentence; a non-template step passes its
                sentence unchanged.
            attempt_history: the rendered verbatim records of the failed
                step's attempt history; non-empty — rendered as a separate
                HISTORY block, every record verbatim, no collapsing, no size
                limits; empty — no block.
            snapshot: the accessibility snapshot of the current page.
            screenshot: an optional PNG image of the page; passed only when
                the project enables screenshots.

        Returns:
            The diagnosis verdict — parsed strictly through
            :func:`~prettyplay.llm.parse_group_failure_classification`; a
            degraded answer is the conservative incurable, never a granted
            regeneration.

        Raises:
            NotImplementedError: the port itself carries no implementation.
        """
        raise NotImplementedError("LLMProvider is a port; use create_provider() to select an implementation")

    def check_instruction_compliance(  # noqa: PLR0913, PLR0917 — the signature is fixed by the port contract
        self,
        prompt: str,
        user_instructions: str,
        instruction: str,
        step_type: str,
        inputs: dict[str, object],
        declarations: list[str],
        dynamics: list[DynamicBinding],
        code: str,
        attempt_history: list[str],
        structure: str,
    ) -> list[ComplianceFinding]:
        """Check the successfully executed candidate code in two dimensions.

        Args:
            prompt: the gate system prompt text supplied by the calling
                engine; applied verbatim as the system message.
            user_instructions: the project's generation instructions
                supplied by the calling engine from the generation_prompt
                setting; empty — the request carries no instructions block,
                the verdict then judges the structural priority and adequacy
                dimensions alone.
            instruction: the prepared plain-text instruction of the generated
                step — rendered as the STEP block; the raw template sentence
                never reaches the request.
            step_type: the type of the step; rendered as a STEP TYPE line
                immediately before the STEP line, identically in both
                implementations.
            inputs: the call-local input bindings of the step; non-empty —
                rendered by the provider implementations as the INPUTS block
                immediately after the STEP block, one ``name = value`` line
                per binding, identically in both; a dynamic call input renders in
                the DYNAMICS block alone, never here; empty — no block.
            declarations: the reached capture names of the step; non-empty —
                rendered by the provider implementations as the RESULTS block
                immediately after the INPUTS block stating the exact-key,
                observed non-blank string return contract, identically in
                both; empty — no block, the success-without-result form.
            dynamics: the dynamic bindings of the step, in first-reach
                order; non-empty — rendered by the provider implementations
                as the DYNAMICS block immediately after the RESULTS block
                (after the INPUTS block when no declarations) and before
                the ATTEMPT HISTORY block, one line per binding naming the
                source phrase, the value shape and the ``DYNAMICS["name"]`` access form,
                identically in both; the INPUTS block carries the static
                bindings only — the builders never render a resolved value;
                empty — no block, the request byte-identical to
                the dynamics-free form.
            code: the successfully executed candidate code.
            attempt_history: the rendered per-step attempt records — the
                ground truth of what was already tried; non-empty — rendered
                as a separate ATTEMPT HISTORY block, every record verbatim,
                no collapsing, no size limits; empty — no block.
            structure: the rendered structural element registry the
                generation request carried — the runtime-verified selectors
                the gate checks the candidate's locators against;
                non-empty — rendered as its own PAGE STRUCTURE block
                immediately before the CODE section; empty — no block.

        Returns:
            The parsed findings; an empty list means compliant — one verdict
            request per executed candidate; the block order INSTRUCTIONS
            (when configured), STEP, the optional INPUTS, RESULTS and
            DYNAMICS sections, ATTEMPT HISTORY, the optional PAGE STRUCTURE
            and CODE sections.

        Raises:
            NotImplementedError: the port itself carries no implementation.
        """
        raise NotImplementedError("LLMProvider is a port; use create_provider() to select an implementation")


def create_provider(config: PrettyConfig) -> LLMProvider:
    """Select and construct the LLM provider from configuration — the implementations are interchangeable.

    Args:
        config: project settings; the provider setting selects the SDK
            implementation.

    Returns:
        The selected provider implementation.

    Raises:
        ValueError: the provider setting names no supported provider.
    """
    # deferred: the implementations subclass the port defined in this module,
    # so a top-level import here would be circular
    from .anthropic_provider import AnthropicProvider  # noqa: PLC0415
    from .openai_provider import OpenAIProvider  # noqa: PLC0415

    if config.provider == "openai":
        return OpenAIProvider(config)

    if config.provider == "anthropic":
        return AnthropicProvider(config)

    raise ValueError(f"unsupported provider {config.provider!r}: expected one of openai, anthropic")
