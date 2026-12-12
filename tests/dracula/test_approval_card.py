"""T4.3: the approval card, what it shows, and what an answer is allowed to mean.

Three things are being pinned here, and only the first is obvious:

1. The card shows the *exact* action, including the verbatim arguments, and states any cut.
2. An answer maps to a verdict the orchestrator actually understands. A card inventing a verdict
   would silently deny the user's approval, because the orchestrator treats anything that is not
   "allow" as a refusal.
3. The controller holds the pending card, and only the *matching* resolution clears it - a stale
   `approval.resolved` for an older request must not dismiss the card now on screen.
"""

from __future__ import annotations

import pytest

from dracula.dracula.orb import card as card_mod
from dracula.dracula.orb import card_actions, card_render
from dracula.dracula.orb.card import ApprovalCard, from_request
from dracula.dracula.orb.controller import OrbController

REQUEST = {
    "type": "approval.request",
    "approval_id": "a1",
    "run_id": "r1",
    "call_id": "c1",
    "tool": "shell_run",
    "summary": "Run a shell command",
    "args": {"command": "rm -rf ./build"},
    "tier": 3,
    "reason": "Always needs your approval",
    "can_remember": False,
    "timeout_s": 120,
}


class TestWhatTheCardShows:
    def test_the_plan_measurements_are_the_ones_written_down(self):
        assert card_mod.CARD_WIDTH_PX == 320
        assert card_mod.CARD_RADIUS_PX == 12

    def test_a_request_becomes_a_card_with_its_arguments_intact(self):
        card = from_request(REQUEST)
        assert card.tool == "shell_run"
        assert card.args == {"command": "rm -rf ./build"}
        assert card.tier == 3

    def test_the_target_is_chosen_from_a_fixed_order_not_the_first_string(self):
        card = ApprovalCard(approval_id="a", tool="t", summary="s",
                            args={"recipient": "x@y.z", "path": "a/b", "name": "n"})
        assert card.target == "a/b"  # path outranks recipient, which outranks name

    def test_the_payload_keeps_devanagari_readable(self):
        card = ApprovalCard(approval_id="a", tool="t", summary="s", args={"content": "आज का काम"})
        assert "आज का काम" in card.payload_text()
        assert "\\u" not in card.payload_text()

    def test_a_long_payload_states_that_it_was_cut(self):
        card = ApprovalCard(approval_id="a", tool="t", summary="s", args={"content": "x" * 4000})
        assert not card.payload_is_complete()
        assert "more characters not shown" in card.payload_text()

    def test_an_empty_payload_is_empty_rather_than_an_empty_brace(self):
        card = ApprovalCard(approval_id="a", tool="t", summary="s")
        assert card.payload_text() == ""
        assert card.payload_is_complete()

    def test_red_cards_have_no_session_button(self):
        red = ApprovalCard(approval_id="a", tool="t", summary="s", tier=3, can_remember=True)
        assert "Allow for session" not in red.buttons()

    def test_a_session_button_appears_only_when_the_gateway_offers_it(self):
        offered = ApprovalCard(approval_id="a", tool="t", summary="s", tier=2, can_remember=True)
        assert "Allow for session" in offered.buttons()
        not_offered = ApprovalCard(approval_id="a", tool="t", summary="s", tier=2, can_remember=False)
        assert "Allow for session" not in not_offered.buttons()

    def test_edit_appears_only_when_a_field_is_editable(self):
        assert "Edit" in ApprovalCard(approval_id="a", tool="t", summary="s", editable="path").buttons()
        assert "Edit" not in ApprovalCard(approval_id="a", tool="t", summary="s").buttons()

    def test_editing_replaces_only_the_named_field(self):
        card = ApprovalCard(approval_id="a", tool="t", summary="s",
                            args={"path": "old", "other": "keep"}, editable="path")
        assert card.edited_args("new") == {"path": "new", "other": "keep"}

    def test_editing_a_field_the_card_does_not_carry_is_refused_rather_than_silent(self):
        card = ApprovalCard(approval_id="a", tool="t", summary="s", args={"path": "p"}, editable="content")
        assert card.edited_args("x") is None

    def test_a_request_without_an_id_is_a_refusal_not_an_invented_id(self):
        with pytest.raises(ValueError):
            from_request({"type": "approval.request", "tool": "t"})

    def test_missing_optional_fields_do_not_stop_the_card_being_shown(self):
        card = from_request({"type": "approval.request", "approval_id": "a", "tool": "t"})
        assert card.tier == 1 and card.timeout_s == 120


class TestWhatAnAnswerMeans:
    def test_the_verdicts_are_the_ones_the_orchestrator_honours(self):
        # `orchestrator._execute` compares against "allow" and refuses everything else, so a verdict
        # outside this set is a silent denial of the user's own answer.
        for action in ("approve", "session", "cancel", "edit"):
            decision = card_actions.decide(action, can_remember=True)
            assert decision is not None
            assert decision[0] in ("allow", "deny", "edit")

    def test_approving_is_plain_allow_without_a_grant(self):
        assert card_actions.decide("approve") == ("allow", False)

    def test_a_session_grant_is_allow_plus_remember(self):
        assert card_actions.decide("session", can_remember=True) == ("allow", True)

    def test_a_session_grant_is_refused_when_the_card_did_not_offer_one(self):
        assert card_actions.decide("session", can_remember=False) is None

    def test_escape_cancels_and_enter_approves(self):
        assert card_actions.action_from_key("esc") == "cancel"
        assert card_actions.action_from_key("Enter") == "approve"
        assert card_actions.action_from_key("q") is None

    @pytest.mark.parametrize("word", ["yes", "haan", "हाँ", "हो", "होय", "theek hai"])
    def test_the_plan_s_voice_words_approve(self, word):
        assert card_actions.action_from_word(word) == "approve"

    @pytest.mark.parametrize("word", ["no", "nahi", "नहीं", "नको"])
    def test_the_refusal_words_refuse(self, word):
        assert card_actions.action_from_word(word) == "cancel"

    def test_a_hedged_utterance_decides_nothing(self):
        # Guessing which half of "no, wait" they meant is how a card approves a questioned action.
        for phrase in ("no, wait", "yes but not yet", "", "maybe"):
            assert card_actions.action_from_word(phrase) is None, phrase

    def test_trailing_punctuation_from_a_transcript_is_ignored(self):
        assert card_actions.action_from_word("Yes.") == "approve"


class TestTheControllerHoldsTheCard:
    def test_a_request_opens_the_card_and_the_state(self):
        orb = OrbController(state="idle")
        state = orb.on_event(dict(REQUEST))
        assert state == "awaiting_approval"
        assert orb.pending is not None
        assert orb.pending.approval_id == "a1"

    def test_the_matching_resolution_clears_it(self):
        orb = OrbController(state="idle")
        orb.on_event(dict(REQUEST))
        orb.on_event({"type": "approval.resolved", "approval_id": "a1", "decision": "allow"})
        assert orb.pending is None
        assert orb.state == "idle"

    def test_a_stale_resolution_leaves_the_current_card_alone(self):
        orb = OrbController(state="idle")
        orb.on_event(dict(REQUEST))
        orb.on_event({"type": "approval.resolved", "approval_id": "older", "decision": "allow"})
        assert orb.pending is not None, "a stale message dismissed the card now on screen"

    def test_hiding_the_orb_drops_the_card(self):
        orb = OrbController(state="idle")
        orb.on_event(dict(REQUEST))
        orb.hide()
        assert orb.pending is None

    def test_a_request_without_an_id_still_shows_waiting_but_has_no_card(self):
        orb = OrbController(state="idle")
        state = orb.on_event({"type": "approval.request", "tool": "t", "summary": "s"})
        assert state == "awaiting_approval"
        assert orb.pending is None


class TestTheCardDraws:
    def _card(self, **kwargs) -> ApprovalCard:
        base = {"approval_id": "a", "tool": "files_write", "summary": "Write a note", "tier": 2}
        base.update(kwargs)
        return ApprovalCard(**base)  # type: ignore[arg-type]

    def test_the_width_is_the_plan_s_at_one_pixel_per_point(self):
        assert card_render.render_card(self._card()).width == 320

    def test_the_height_follows_the_content(self):
        # The bug this guards: the first version produced a 320x607 card for a two-line action,
        # because the height was computed supersampled and then scaled again.
        small = card_render.render_card(self._card())
        big = card_render.render_card(
            self._card(tool="shell_run", tier=3,
                       args={"command": "rm -rf ./build && npm run build && cp -r dist ../backup"})
        )
        assert small.height < big.height
        assert small.height < 320, f"a two-line card was {small.height} px tall"

    def test_an_empty_card_draws_at_all(self):
        image = card_render.render_card(ApprovalCard(approval_id="a", tool="t", summary="s"))
        assert image.width == 320 and image.height > 0

    def test_the_corners_are_rounded_and_the_body_is_dark(self):
        image = card_render.render_card(self._card())
        assert image.getpixel((0, 0))[3] == 0, "the top-left corner should be transparent"
        inner = image.getpixel((160, image.height // 2))
        assert inner[3] == 255 and max(inner[:3]) < 40, "the body should be opaque and dark"

    def test_the_height_helper_agrees_with_the_rendered_image(self):
        card = self._card(args={"path": "notes/today.md", "content": "# hi"})
        assert card_render.height_for(card) == card_render.render_card(card).height

    @pytest.mark.parametrize("dpi", [1.0, 1.25, 1.5, 2.0])
    def test_high_dpi_scales_the_whole_card_proportionally(self, dpi):
        # The unit bug that shipped scaled the height twice: the card stayed 320 wide and doubled in
        # height. The invariant that catches it is proportionality - both dimensions scale by dpi and
        # the aspect ratio is unchanged - not a fixed aspect range, because a short card is short and
        # correctly so.
        base = card_render.render_card(self._card(), dpi=1.0)
        scaled = card_render.render_card(self._card(), dpi=dpi)
        assert scaled.width == round(base.width * dpi)
        assert scaled.height == round(base.height * dpi)
        assert abs(scaled.height / scaled.width - base.height / base.width) < 0.01

    def test_a_hindi_payload_draws_without_raising(self):
        image = card_render.render_card(
            self._card(summary="नमस्ते", args={"content": "आज का काम: कार्ड बनाना"})
        )
        assert image.width == 320


class TestTheCardIsReachable:
    """A card nothing can ask for is dead code, so the package entry point is exercised."""

    def test_compose_card_returns_png_bytes_the_webview_can_show(self):
        from dracula.dracula import orb

        payload = orb.compose_card(ApprovalCard(approval_id="a", tool="t", summary="s"))
        assert payload.startswith(b"\x89PNG\r\n\x1a\n")

    def test_the_package_exports_the_card_modules_without_shadowing_them(self):
        # The T2.4/T3.3 failure: re-exporting `render` as a function broke `render.render`. A guard
        # that the new names are still modules, not bound functions.
        import types

        from dracula.dracula import orb

        for name in ("card", "card_actions", "card_render"):
            assert isinstance(getattr(orb, name), types.ModuleType), name
