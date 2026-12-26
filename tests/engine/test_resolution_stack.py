from __future__ import annotations

import unittest
from dataclasses import replace

from frozendict import frozendict

from backend.engine import (
    ActionCompletedEvent,
    ActionCost,
    ActionDefinition,
    ActionFrame,
    ActionGrant,
    ActionRegistry,
    ActiveEffect,
    ApplyEffectOp,
    CancelParentFrameOp,
    ChoiceFrame,
    CombatPhase,
    CombatState,
    DiceRoller,
    EndTurnIntent,
    EndTurnOp,
    EngineContext,
    EngineError,
    GMOverrideIntent,
    GMOverrideOp,
    HookRegistry,
    InterruptTurnOp,
    ModStage,
    MoveIntent,
    PatchResourcesOp,
    PromptKind,
    PromptOption,
    PushFrameOp,
    ReactionGrant,
    RespondPromptIntent,
    SelectTurnIntent,
    StartCombatIntent,
    StatModifier,
    TransformStateOp,
    TriggerEntry,
    TriggerHook,
    TriggerTiming,
    UseActionIntent,
    step,
)
from tests.engine.helpers import make_entity


class TestResolutionStack(unittest.TestCase):
    def test_smart_reaction_window_and_nested_move_cancel(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="overwatch",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_MOVE_START,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (
                    PatchResourcesOp("a1", {"hp": s.entities["a1"].resources.hp - 3}),
                    CancelParentFrameOp("Overwatch hit"),
                ),
            )
        )
        entities = frozendict(
            {
                "a1": make_entity("a1", name="Allied", team=1, position=(0, 0)),
                "h1": make_entity(
                    "h1",
                    name="Hostile",
                    team=2,
                    position=(1, 0),
                    granted_reactions=(ReactionGrant("overwatch", "Overwatch"),),
                ),
            }
        )
        ctx = EngineContext(actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        # Move triggers BEFORE_MOVE_START -> opens TimingWindowFrame reaction prompt
        res = step(state, MoveIntent("a1", ((0, 1), (0, 2))), ctx)
        self.assertIsNotNone(res.pending_prompt)
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.REACTION)

        # Hostile takes Overwatch -> deals 3 dmg and cancels MoveFrame!
        res2 = step(
            res.state,
            RespondPromptIntent(
                prompt_id=res.pending_prompt.prompt_id,
                choice_id="reaction:h1:overwatch",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertIsNone(res2.pending_prompt)
        self.assertEqual(res2.state.entities["a1"].resources.hp, 7)
        self.assertEqual(res2.state.entities["a1"].position, (0, 0))
        assert res2.state.active_turn is not None
        self.assertEqual(
            res2.state.active_turn.reactions_used_by_actor.get("h1", 0), 1
        )
        self.assertEqual(
            res2.state.entities["h1"].granted_reactions[0].uses_since_last_turn, 1
        )

        # Moving again on SAME turn: Hostile spent 1/turn reaction -> smart window skips!
        res3 = step(res2.state, MoveIntent("a1", ((0, 1),)), ctx)
        self.assertIsNone(res3.pending_prompt)
        self.assertEqual(res3.state.entities["a1"].position, (0, 1))

    def test_reaction_economy_turn_vs_round_reset_and_unlimited_per_round(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="overwatch",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_MOVE_START,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="mimic_mesh",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.AFTER_MOVE,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (),
            )
        )
        entities = frozendict(
            {
                "a1": make_entity("a1", name="A1", team=1, position=(0, 0)),
                "a2": make_entity("a2", name="A2", team=1, position=(0, 5)),
                "h1": make_entity(
                    "h1",
                    name="H1",
                    team=2,
                    position=(1, 0),
                    granted_reactions=(
                        ReactionGrant(
                            "overwatch", "Overwatch", max_uses_per_round=1
                        ),
                    ),
                ),
                "h2": make_entity(
                    "h2",
                    name="H2",
                    team=2,
                    position=(2, 0),
                    granted_reactions=(
                        ReactionGrant(
                            "mimic_mesh",
                            "Mimic Mesh",
                            max_uses_per_round=None,
                        ),
                    ),
                ),
            }
        )
        ctx = EngineContext(actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        # h1 uses overwatch on a1's BEFORE_MOVE_START
        res = step(state, MoveIntent("a1", ((0, 1),)), ctx)
        assert res.pending_prompt is not None
        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h1:overwatch",
                actor_id="h1",
            ),
            ctx,
        )
        # AFTER_MOVE opens reaction window for h2's Mimic Mesh!
        self.assertIsNotNone(res.pending_prompt)
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.REACTION)
        state = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h2:mimic_mesh",
                actor_id="h2",
            ),
            ctx,
        ).state
        self.assertEqual(
            state.entities["h2"].granted_reactions[0].uses_since_last_turn, 1
        )
        state = step(state, EndTurnIntent(), ctx).state

        # h1 takes turn -> h1's reaction uses_since_last_turn resets (h2 hasn't taken turn yet)
        state = step(state, SelectTurnIntent("h1"), ctx).state
        self.assertEqual(
            state.entities["h1"].granted_reactions[0].uses_since_last_turn, 0
        )
        self.assertEqual(
            state.entities["h2"].granted_reactions[0].uses_since_last_turn, 1
        )
        state = step(state, EndTurnIntent(), ctx).state

        # a2 moves -> BOTH h1 (reset on its turn) AND h2 (max_uses_per_round=None) can react!
        state = step(state, SelectTurnIntent("a2"), ctx).state
        res2 = step(state, MoveIntent("a2", ((0, 6),)), ctx)
        assert res2.pending_prompt is not None
        self.assertIn(
            "reaction:h1:overwatch",
            {o.choice_id for o in res2.pending_prompt.options},
        )
        res2 = step(
            res2.state,
            RespondPromptIntent(
                res2.pending_prompt.prompt_id, "pass", actor_id="h1"
            ),
            ctx,
        )
        # AFTER_MOVE offers h2's Mimic Mesh again despite h2 not having taken a turn yet
        assert res2.pending_prompt is not None
        self.assertIn(
            "reaction:h2:mimic_mesh",
            {o.choice_id for o in res2.pending_prompt.options},
        )

    def test_duplicate_reaction_grants_and_trigger_timing_override(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="turret_shot",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.AFTER_ACTION,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="prepared_shot",
                cost=ActionCost.REACTION,
                reaction_timing=None,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="ping",
                cost=ActionCost.QUICK,
                handler=lambda s, eid, p, c: (),
            )
        )
        hooks = HookRegistry()
        # Allow 2 reactions per turn (like Gorgon) so both Turret Drones can fire
        hooks.register_budget_modifier(
            lambda s, eid, b, c: replace(b, reactions_per_turn=2)
        )
        # Verify ActionFilterHook receives ReactionGrant
        seen_grants: list[object] = []
        hooks.register_action_filter(
            lambda s, eid, g, c: seen_grants.append(g) or True
        )

        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    team=1,
                    granted_actions=(ActionGrant("ping", "Ping", ActionCost.QUICK),),
                ),
                "h1": make_entity(
                    "h1",
                    team=2,
                    granted_reactions=(
                        ReactionGrant(
                            "turret_shot",
                            "Turret Drone #1",
                            source_id="drone_1",
                            uses_remaining=2,
                        ),
                        ReactionGrant(
                            "turret_shot",
                            "Turret Drone #2",
                            source_id="drone_2",
                            uses_remaining=1,
                        ),
                        ReactionGrant(
                            "prepared_shot",
                            "Prepared Action",
                            trigger_timing=TriggerTiming.BEFORE_ACTION,
                            uses_remaining=1,
                        ),
                    ),
                ),
            }
        )
        ctx = EngineContext(actions=actions, hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        # BEFORE_ACTION triggers prepared_shot via ReactionGrant.trigger_timing override
        res = step(state, UseActionIntent("a1", "ping"), ctx)
        assert res.pending_prompt is not None
        self.assertEqual(
            {o.choice_id for o in res.pending_prompt.options},
            {"reaction:h1:prepared_shot", "pass"},
        )
        self.assertTrue(any(isinstance(g, ReactionGrant) for g in seen_grants))

        # Pass prepared_shot -> action executes -> AFTER_ACTION offers BOTH Turret Drones distinctly
        res = step(
            res.state,
            RespondPromptIntent(res.pending_prompt.prompt_id, "pass", actor_id="h1"),
            ctx,
        )
        assert res.pending_prompt is not None
        self.assertEqual(
            {o.choice_id for o in res.pending_prompt.options},
            {
                "reaction:h1:turret_shot:drone_1",
                "reaction:h1:turret_shot:drone_2",
                "pass",
            },
        )

        # Fire Drone #2 -> debits ONLY Drone #2's uses_remaining (1 -> 0)
        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h1:turret_shot:drone_2",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertEqual(res.state.entities["h1"].granted_reactions[0].uses_remaining, 2)
        self.assertEqual(res.state.entities["h1"].granted_reactions[1].uses_remaining, 0)
        # Because reactions_per_turn == 2, TimingWindowFrame stays alive and still offers Drone #1!
        assert res.pending_prompt is not None
        self.assertEqual(
            {o.choice_id for o in res.pending_prompt.options},
            {"reaction:h1:turret_shot:drone_1", "pass"},
        )
        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h1:turret_shot:drone_1",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertIsNone(res.pending_prompt)
        self.assertEqual(res.state.entities["h1"].granted_reactions[0].uses_remaining, 1)
        self.assertEqual(res.state.entities["h1"].granted_reactions[1].uses_remaining, 0)

    def test_unified_timing_window_raw_ordering_triggers_and_reactions(self) -> None:
        log: list[str] = []
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="other_react",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.ON_TURN_START,
                handler=lambda s, eid, p, c: log.append("other_react") or (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="active_react",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.ON_TURN_START,
                handler=lambda s, eid, p, c: log.append("active_react") or (),
            )
        )
        hooks = HookRegistry()
        # Other-character high priority (runs first in other bucket automatically)
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_other_high",
                timing=TriggerTiming.ON_TURN_START,
                priority=10,
                source_entity_id="h1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("other_high") or (),
            )
        )
        # Other-character priority 0 trigger (competes with h1's other_react in same bucket!)
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_other_0",
                timing=TriggerTiming.ON_TURN_START,
                priority=0,
                source_entity_id="h1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("other_0") or (),
            )
        )
        # Active-character priority 10 trigger (runs ONLY after other bucket clears!)
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_active_high",
                timing=TriggerTiming.ON_TURN_START,
                priority=10,
                source_entity_id="a1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("active_high") or (),
            )
        )
        # Active-character priority 0 trigger (competes with a1's active_react)
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_active_0",
                timing=TriggerTiming.ON_TURN_START,
                priority=0,
                source_entity_id="a1",
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append("active_0") or (),
            )
        )

        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    name="A1",
                    team=1,
                    granted_reactions=(ReactionGrant("active_react", "Active React"),),
                ),
                "h1": make_entity(
                    "h1",
                    name="H1",
                    team=2,
                    granted_reactions=(ReactionGrant("other_react", "Other React"),),
                ),
            }
        )
        ctx = EngineContext(actions=actions, hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state

        # Select a1 -> t_other_high auto-fires first, then opens mixed REACTION prompt for other bucket (other_react + t_other_0)
        res = step(state, SelectTurnIntent("a1"), ctx)
        self.assertEqual(log, ["other_high"])
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.REACTION)
        self.assertEqual(
            {o.choice_id for o in res.pending_prompt.options},
            {"reaction:h1:other_react", "t_other_0", "pass"},
        )

        # Non-GM reactor (h1) cannot order another character's trigger in the other bucket
        with self.assertRaises(EngineError):
            step(
                res.state,
                RespondPromptIntent(
                    res.pending_prompt.prompt_id, "t_other_0", actor_id="h1"
                ),
                ctx,
            )

        # h1 takes other_react -> executes, then t_other_0 auto-fires (only 1 trigger left in other bucket),
        # then t_active_high auto-fires, then opens mixed REACTION prompt for active bucket (active_react + t_active_0)!
        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h1:other_react",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertEqual(log, ["other_high", "other_react", "other_0", "active_high"])
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.REACTION)
        self.assertEqual(
            {o.choice_id for o in res.pending_prompt.options},
            {"reaction:a1:active_react", "t_active_0", "pass"},
        )

        # a1 passes reaction -> t_active_0 auto-fires and window pops cleanly
        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id, "pass", actor_id="a1"
            ),
            ctx,
        )
        self.assertIsNone(res.pending_prompt)
        self.assertEqual(
            log, ["other_high", "other_react", "other_0", "active_high", "active_0"]
        )

    def test_multi_reactor_pass_and_responder_validation(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="overwatch",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_MOVE_START,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, eid, p, c: (),
            )
        )
        entities = frozendict(
            {
                "a1": make_entity("a1", team=1, position=(0, 0)),
                "h1": make_entity(
                    "h1",
                    team=2,
                    granted_reactions=(ReactionGrant("overwatch", "Overwatch"),),
                ),
                "h2": make_entity(
                    "h2",
                    team=2,
                    granted_reactions=(ReactionGrant("overwatch", "Overwatch"),),
                ),
            }
        )
        ctx = EngineContext(actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        res = step(state, MoveIntent("a1", ((0, 1),)), ctx)
        assert res.pending_prompt is not None
        pid = res.pending_prompt.prompt_id

        # Unauthorized actor (a1) rejected
        with self.assertRaises(EngineError):
            step(res.state, RespondPromptIntent(pid, "pass", actor_id="a1"), ctx)

        # Missing actor_id without as_gm=True rejected
        with self.assertRaises(EngineError):
            step(res.state, RespondPromptIntent(pid, "reaction:h1:overwatch"), ctx)

        # h1 cannot select h2's reaction option
        with self.assertRaises(EngineError):
            step(
                res.state,
                RespondPromptIntent(pid, "reaction:h2:overwatch", actor_id="h1"),
                ctx,
            )

        # h1 passes -> only h1's reaction is declined; h2 is still prompted!
        res2 = step(
            res.state, RespondPromptIntent(pid, "pass", actor_id="h1"), ctx
        )
        assert res2.pending_prompt is not None
        self.assertEqual(res2.pending_prompt.allowed_actor_ids, ("h2",))
        self.assertEqual(
            {o.choice_id for o in res2.pending_prompt.options},
            {"reaction:h2:overwatch", "pass"},
        )

        # GM pass (as_gm=True) declines all remaining offered reactions
        res3 = step(
            res2.state,
            RespondPromptIntent(
                res2.pending_prompt.prompt_id, "pass", as_gm=True
            ),
            ctx,
        )
        self.assertIsNone(res3.pending_prompt)
        self.assertEqual(res3.state.entities["a1"].position, (0, 1))

    def test_gm_only_order_prompt_validation(self) -> None:
        hooks = HookRegistry()
        for hid in ("t1", "t2"):
            hooks.register_trigger(
                TriggerHook(
                    hook_id=hid,
                    timing=TriggerTiming.ON_TURN_START,
                    source_entity_id="h1",
                    predicate=lambda s, p, c: True,
                    handler=lambda s, t, p, c: (),
                )
            )
        entities = frozendict(
            {
                "a1": make_entity("a1", team=1),
                "h1": make_entity("h1", team=2),
            }
        )
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        res = step(state, SelectTurnIntent("a1"), ctx)
        assert res.pending_prompt is not None
        self.assertTrue(res.pending_prompt.gm_only)

        # Non-GM player actor cannot resolve GM-only prompt (even with actor_id=None)
        with self.assertRaises(EngineError):
            step(
                res.state,
                RespondPromptIntent(
                    res.pending_prompt.prompt_id, "t1", actor_id="a1"
                ),
                ctx,
            )
        with self.assertRaises(EngineError):
            step(
                res.state,
                RespondPromptIntent(res.pending_prompt.prompt_id, "t1"),
                ctx,
            )

        # GM with as_gm=True succeeds
        res2 = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id, "t1", actor_id="a1", as_gm=True
            ),
            ctx,
        )
        self.assertIsNone(res2.pending_prompt)

    def test_choice_frame_cancel_parent_frame_with_pushed_child(self) -> None:
        executed: list[str] = []
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="parent_act",
                cost=ActionCost.QUICK,
                handler=lambda s, a, p, c: executed.append("parent") or (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="child_act",
                cost=ActionCost.FREE,
                handler=lambda s, a, p, c: executed.append("child") or (),
            )
        )
        hooks = HookRegistry()
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_open_choice",
                timing=TriggerTiming.BEFORE_ACTION,
                predicate=lambda s, p, c: p.get("action_id") == "parent_act",
                handler=lambda s, t, p, c: (
                    PushFrameOp(
                        ChoiceFrame(
                            frame_seq=0,
                            actor_id="a1",
                            title="Cancel parent?",
                            options=(PromptOption("yes", "Cancel & follow up"),),
                            callback_hook_id="cb_cancel",
                            payload={"source": "hook"},
                        )
                    ),
                ),
            )
        )

        def cb_cancel(s, opt, payload, c):
            # Push child ActionFrame ABOVE ChoiceFrame, AND cancel parent ActionFrame BELOW ChoiceFrame!
            return (
                PushFrameOp(
                    ActionFrame(
                        frame_seq=0,
                        actor_id="a1",
                        action_id="child_act",
                        cost=ActionCost.FREE,
                        payload={"note": "child"},
                    )
                ),
                CancelParentFrameOp("aborted by choice"),
            )

        hooks.register_choice_callback("cb_cancel", cb_cancel)
        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    team=1,
                    granted_actions=(
                        ActionGrant("parent_act", "Parent", ActionCost.QUICK),
                    ),
                ),
            }
        )
        ctx = EngineContext(actions=actions, hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        res = step(state, UseActionIntent("a1", "parent_act"), ctx)
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.CHOICE)

        res2 = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id, "yes", actor_id="a1"
            ),
            ctx,
        )
        self.assertIsNone(res2.pending_prompt)
        # Child ran, parent was cancelled!
        self.assertEqual(executed, ["child"])

    def test_interrupt_turn_op_pauses_and_resumes_stack(self) -> None:
        log: list[str] = []
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="ping",
                cost=ActionCost.QUICK,
                handler=lambda s, a, p, c: log.append(f"ping:{a}") or (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="hijack",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_ACTION,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, a, p, c: (
                    InterruptTurnOp(actor_id=a, consume_activation=True),
                ),
            )
        )
        hooks = HookRegistry()
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_start_log",
                timing=TriggerTiming.ON_TURN_START,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: log.append(
                    f"turn_start:{p['actor_ids']}"
                )
                or (),
            )
        )

        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    team=1,
                    granted_actions=(ActionGrant("ping", "Ping", ActionCost.QUICK),),
                ),
                "h1": make_entity(
                    "h1",
                    team=2,
                    granted_actions=(ActionGrant("ping", "Ping", ActionCost.QUICK),),
                    granted_reactions=(ReactionGrant("hijack", "Hijack Turn"),),
                ),
            }
        )
        ctx = EngineContext(actions=actions, hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state
        self.assertEqual(log, ["turn_start:('a1',)"])

        # a1 uses ping -> h1 reacts with hijack -> InterruptTurnOp pauses a1's turn & stack!
        res = step(state, UseActionIntent("a1", "ping"), ctx)
        assert res.pending_prompt is not None
        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h1:hijack",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertIsNone(res.pending_prompt)
        assert res.state.active_turn is not None
        self.assertEqual(res.state.active_turn.actor_ids, ("h1",))
        self.assertEqual(len(res.state.paused_turns), 1)
        self.assertEqual(
            res.state.paused_turns[0].turn.reactions_used_by_actor.get("h1", 0), 1
        )
        self.assertEqual(res.state.activations_remaining["h1"], 0)
        # ON_TURN_START fired cleanly once for h1!
        self.assertEqual(log, ["turn_start:('a1',)", "turn_start:('h1',)"])

        # h1 acts during interrupting turn and ends its turn
        state = step(res.state, UseActionIntent("h1", "ping"), ctx).state
        state = step(state, EndTurnIntent(), ctx).state

        # Paused turn for a1 resumed automatically with preserved reaction count and finished a1's pending ping!
        self.assertEqual(state.paused_turns, ())
        assert state.active_turn is not None
        self.assertEqual(state.active_turn.actor_ids, ("a1",))
        self.assertEqual(state.active_turn.reactions_used_by_actor.get("h1", 0), 1)
        self.assertEqual(state.phase, CombatPhase.IN_TURN)
        self.assertEqual(
            log,
            ["turn_start:('a1',)", "turn_start:('h1',)", "ping:h1", "ping:a1"],
        )

    def test_end_turn_op_and_in_flight_action_move_cancellation(self) -> None:
        executed: list[str] = []
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="swing",
                cost=ActionCost.QUICK,
                handler=lambda s, a, p, c: executed.append("swing") or (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="stun_counter",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_ACTION,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, a, p, c: (EndTurnOp("stunned"),),
            )
        )
        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    team=1,
                    position=(0, 0),
                    granted_actions=(
                        ActionGrant("swing", "Swing", ActionCost.QUICK),
                    ),
                ),
                "h1": make_entity(
                    "h1",
                    team=2,
                    granted_reactions=(
                        ReactionGrant("stun_counter", "Stun Counter"),
                    ),
                ),
            }
        )
        ctx = EngineContext(actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        # h1 counters with EndTurnOp -> cancels a1's ActionFrame and ends a1's turn!
        res = step(state, UseActionIntent("a1", "swing"), ctx)
        assert res.pending_prompt is not None
        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h1:stun_counter",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertEqual(executed, [])
        self.assertIsNone(res.state.active_turn)
        self.assertEqual(res.state.next_team, 2)

        # In-flight MoveFrame aborted when actor becomes unable to move mid-path
        hooks = HookRegistry()
        immobilized = {"a1": False}
        hooks.register_budget_modifier(
            lambda s, eid, b, c: replace(b, can_move=not immobilized.get(eid, False))
        )
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_trap",
                timing=TriggerTiming.ON_STEP_ENTER,
                predicate=lambda s, p, c: p.get("to_pos") == (0, 1),
                handler=lambda s, t, p, c: (
                    TransformStateOp(
                        lambda st: (immobilized.__setitem__("a1", True), st)[1]
                    ),
                ),
            )
        )
        ctx2 = EngineContext(hooks=hooks)
        s2 = step(
            CombatState(combat_id="c2", entities=entities),
            StartCombatIntent(),
            ctx2,
        ).state
        s2 = step(s2, SelectTurnIntent("a1"), ctx2).state
        res_move = step(s2, MoveIntent("a1", ((0, 1), (0, 2), (0, 3))), ctx2)
        # Stopped at (0, 1) because can_move became False on step 0!
        self.assertEqual(res_move.state.entities["a1"].position, (0, 1))

        # Involuntary move still succeeds even while immobilized (can_move=False)
        res_push = step(
            res_move.state,
            MoveIntent("a1", ((0, 2), (0, 3)), involuntary=True),
            ctx2,
        )
        self.assertEqual(res_push.state.entities["a1"].position, (0, 3))

        # ActionFrame.EXECUTE aborts if cost becomes blocked during BEFORE_ACTION
        blocked_flag = {"blocked": False}
        hooks3 = HookRegistry()
        hooks3.register_budget_modifier(
            lambda s, eid, b, c: replace(
                b,
                blocked_costs=frozenset({ActionCost.QUICK})
                if blocked_flag["blocked"]
                else frozenset(),
            )
        )
        hooks3.register_trigger(
            TriggerHook(
                hook_id="t_block_quick",
                timing=TriggerTiming.BEFORE_ACTION,
                predicate=lambda s, p, c: p.get("action_id") == "swing",
                handler=lambda s, t, p, c: (
                    TransformStateOp(
                        lambda st: (blocked_flag.__setitem__("blocked", True), st)[1]
                    ),
                ),
            )
        )
        executed.clear()
        ctx3 = EngineContext(actions=actions, hooks=hooks3)
        s3 = step(
            CombatState(combat_id="c3", entities=frozendict({"a1": entities["a1"]})),
            StartCombatIntent(),
            ctx3,
        ).state
        s3 = step(s3, SelectTurnIntent("a1"), ctx3).state
        res_blk = step(s3, UseActionIntent("a1", "swing"), ctx3)
        self.assertEqual(executed, [])
        assert res_blk.state.active_turn is not None
        self.assertEqual(res_blk.state.active_turn.spent_by_actor["a1"].quick_actions, 0)

    def test_lockstep_linked_movement(self) -> None:
        seen_on_step: list[tuple[tuple[int, int] | None, tuple[int, int] | None]] = []
        hooks = HookRegistry()
        hooks.register_linked_mover_hook(
            lambda s, eid, c: ("rider", "dead_rider", eid) if eid == "mech" else ()
        )
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_check_pos",
                timing=TriggerTiming.ON_STEP_ENTER,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: (
                    seen_on_step.append(
                        (s.entities["mech"].position, s.entities["rider"].position)
                    ),
                    (),
                )[1],
            )
        )
        entities = frozendict(
            {
                "mech": make_entity("mech", team=1, position=(0, 0)),
                "rider": make_entity("rider", team=1, position=(0, 0)),
                "dead_rider": make_entity(
                    "dead_rider", team=1, position=(0, 0), destroyed=True
                ),
            }
        )
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("mech"), ctx).state
        state = step(state, MoveIntent("mech", ((1, 0), (2, 0))), ctx).state

        self.assertEqual(state.entities["mech"].position, (2, 0))
        self.assertEqual(state.entities["rider"].position, (2, 0))
        self.assertEqual(state.entities["dead_rider"].position, (0, 0))
        # Rider moved atomically BEFORE ON_STEP_ENTER fired on each step!
        self.assertEqual(seen_on_step, [((1, 0), (1, 0)), ((2, 0), (2, 0))])

    def test_trigger_entry_payload_is_immutable(self) -> None:
        seen_entries: list[TriggerEntry] = []
        hooks = HookRegistry()
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_immut",
                timing=TriggerTiming.ON_TURN_START,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: seen_entries.append(t) or (),
            )
        )
        entities = frozendict({"a1": make_entity("a1", name="A1", team=1)})
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        step(state, SelectTurnIntent("a1"), ctx)
        self.assertEqual(len(seen_entries), 1)
        self.assertIsInstance(seen_entries[0].payload, frozendict)

    def test_failed_step_does_not_leak_roll_overrides_or_records(self) -> None:
        def _roll_then_fail(state, actor_id, payload, ctx):
            ctx.rng.roll(1, 20, label="attack")
            if payload.get("fail"):
                raise EngineError("boom")
            return ()

        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="strike",
                cost=ActionCost.QUICK,
                handler=_roll_then_fail,
                allow_duplicate=True,
            )
        )
        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    name="A1",
                    team=1,
                    granted_actions=(
                        ActionGrant("strike", "Strike", ActionCost.QUICK),
                    ),
                ),
            }
        )
        ctx = EngineContext(rng=DiceRoller(seed=123), actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        with self.assertRaises(EngineError):
            step(
                state,
                UseActionIntent(
                    actor_id="a1",
                    action_id="strike",
                    payload=frozendict({"fail": True}),
                    roll_overrides=frozendict({"attack": (20,)}),
                ),
                ctx,
            )

        res = step(state, UseActionIntent(actor_id="a1", action_id="strike"), ctx)
        self.assertEqual(len(res.dice_rolls), 1)
        self.assertFalse(res.dice_rolls[0].overridden)

    def test_action_uses_remaining_decrement_and_before_action_reaction(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="limited_shot",
                cost=ActionCost.QUICK,
                handler=lambda s, a, p, c: (),
                allow_duplicate=True,
            )
        )
        actions.register(
            ActionDefinition(
                action_id="counter",
                cost=ActionCost.REACTION,
                handler=lambda s, a, p, c: (),
                reaction_timing=TriggerTiming.BEFORE_ACTION,
            )
        )
        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    name="A1",
                    team=1,
                    granted_actions=(
                        ActionGrant(
                            "limited_shot",
                            "Limited Shot",
                            ActionCost.QUICK,
                            uses_remaining=1,
                        ),
                    ),
                ),
                "h1": make_entity(
                    "h1",
                    name="H1",
                    team=2,
                    granted_reactions=(
                        ReactionGrant("counter", "Counter", uses_remaining=1),
                    ),
                ),
            }
        )
        ctx = EngineContext(actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state

        res = step(state, UseActionIntent("a1", "limited_shot"), ctx)
        assert res.pending_prompt is not None
        self.assertEqual(res.pending_prompt.kind, PromptKind.REACTION)

        res = step(
            res.state,
            RespondPromptIntent(
                res.pending_prompt.prompt_id,
                "reaction:h1:counter",
                actor_id="h1",
            ),
            ctx,
        )
        self.assertEqual(
            res.state.entities["h1"].granted_reactions[0].uses_remaining, 0
        )
        self.assertEqual(
            res.state.entities["a1"].granted_actions[0].uses_remaining, 0
        )
        with self.assertRaises(EngineError):
            step(res.state, UseActionIntent("a1", "limited_shot"), ctx)

    def test_standard_moves_zero_blocks_movement(self) -> None:
        hooks = HookRegistry()
        hooks.register_budget_modifier(
            lambda s, eid, b, c: replace(b, standard_moves=0)
        )
        entities = frozendict(
            {
                "a1": make_entity("a1", name="A1", team=1, position=(0, 0)),
            }
        )
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state
        with self.assertRaises(EngineError):
            step(state, MoveIntent("a1", path=((1, 0),)), ctx)

    def test_end_turn_op_preserves_already_executed_action_and_debits(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="self_end",
                cost=ActionCost.QUICK,
                handler=lambda s, a, p, c: (EndTurnOp("self_end"),),
            )
        )
        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    team=1,
                    granted_actions=(
                        ActionGrant(
                            "self_end", "Self End", ActionCost.QUICK, uses_remaining=1
                        ),
                    ),
                ),
                "h1": make_entity("h1", team=2),
            }
        )
        ctx = EngineContext(actions=actions)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state
        res = step(state, UseActionIntent("a1", "self_end"), ctx)

        self.assertIn(
            ActionCompletedEvent("a1", "self_end", cancelled=False), res.events
        )
        self.assertEqual(res.state.entities["a1"].granted_actions[0].uses_remaining, 0)
        self.assertIsNone(res.state.active_turn)
        self.assertEqual(res.state.next_team, 2)

    def test_reaction_revalidation_and_immediate_charge_debit(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="ping",
                cost=ActionCost.QUICK,
                handler=lambda s, a, p, c: (),
            )
        )
        actions.register(
            ActionDefinition(
                action_id="one_shot_rx",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.BEFORE_ACTION,
                reaction_predicate=lambda s, eid, p, c: p.get("actor_id") != eid,
                handler=lambda s, a, p, c: (),
            )
        )
        hooks = HookRegistry()
        hooks.register_budget_modifier(
            lambda s, eid, b, c: replace(
                b, blocked_costs=b.blocked_costs | frozenset({ActionCost.REACTION})
            )
            if any(e.effect_id == "no_rx" for e in s.entities[eid].active_effects)
            else b
        )
        entities = frozendict(
            {
                "a1": make_entity(
                    "a1",
                    team=1,
                    granted_actions=(ActionGrant("ping", "Ping", ActionCost.QUICK),),
                ),
                "h1": make_entity(
                    "h1",
                    team=2,
                    granted_reactions=(
                        ReactionGrant(
                            "one_shot_rx",
                            "One Shot",
                            uses_remaining=1,
                            max_uses_per_round=None,
                        ),
                    ),
                ),
            }
        )
        ctx = EngineContext(actions=actions, hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("a1"), ctx).state
        res = step(state, UseActionIntent("a1", "ping"), ctx)
        assert res.pending_prompt is not None
        pid = res.pending_prompt.prompt_id

        # GM override blocks reactions while prompt is open -> stale reaction rejected!
        gm_state = step(
            res.state,
            GMOverrideIntent(
                GMOverrideOp.ADD_EFFECT,
                target_entity_id="h1",
                payload={"effect": ActiveEffect("no_rx", "No Rx", data={"src": "gm"})},
            ),
            ctx,
        ).state
        self.assertIsInstance(gm_state.entities["h1"].active_effects[0].data, frozendict)
        with self.assertRaises(EngineError):
            step(
                gm_state,
                RespondPromptIntent(pid, "reaction:h1:one_shot_rx", actor_id="h1"),
                ctx,
            )

    def test_noop_pass_rejected_and_interrupt_guards(self) -> None:
        actions = ActionRegistry()
        actions.register(
            ActionDefinition(
                action_id="co_rx",
                cost=ActionCost.REACTION,
                reaction_timing=TriggerTiming.ON_TURN_START,
                handler=lambda s, a, p, c: (),
            )
        )
        hooks = HookRegistry()
        hooks.register_turn_co_actor_hook(
            lambda s, primary_id, c: ("a2",) if primary_id == "a1" else ()
        )
        entities = frozendict(
            {
                "a1": make_entity("a1", team=1),
                "a2": make_entity(
                    "a2",
                    team=1,
                    activations_per_round=0,
                    granted_reactions=(ReactionGrant("co_rx", "Co Rx"),),
                ),
                "h1": make_entity("h1", team=2),
            }
        )
        ctx = EngineContext(actions=actions, hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        res = step(state, SelectTurnIntent("a1"), ctx)
        assert res.pending_prompt is not None
        # a1 is in allowed_actor_ids (active bucket) but has no offered reactions -> pass must raise EngineError
        with self.assertRaises(EngineError):
            step(
                res.state,
                RespondPromptIntent(
                    res.pending_prompt.prompt_id, "pass", actor_id="a1"
                ),
                ctx,
            )

        # InterruptTurnOp without active turn raises EngineError
        hooks_bad = HookRegistry()
        hooks_bad.register_trigger(
            TriggerHook(
                hook_id="t_bad_interrupt",
                timing=TriggerTiming.ON_ROUND_START,
                predicate=lambda s, p, c: True,
                handler=lambda s, t, p, c: (InterruptTurnOp("h1"),),
            )
        )
        with self.assertRaises(EngineError):
            step(
                CombatState(combat_id="c2", entities=entities),
                StartCombatIntent(),
                EngineContext(hooks=hooks_bad),
            )

        # consume_activation=True enforces activation > 0 even with bypass_schedule=True
        s_zero = step(
            CombatState(combat_id="c3", entities=entities),
            StartCombatIntent(),
            EngineContext(),
        ).state
        s_zero = replace(
            s_zero, activations_remaining=frozendict({"a1": 0, "h1": 1})
        )
        with self.assertRaises(EngineError):
            step(
                s_zero,
                SelectTurnIntent("a1", consume_activation=True, bypass_schedule=True),
                EngineContext(),
            )

    def test_move_empty_path_mid_move_speed_drop_and_dynamic_unlinking(self) -> None:
        hooks = HookRegistry()
        hooks.register_linked_mover_hook(
            lambda s, eid, c: ("rider",)
            if eid == "mech"
            and any(e.effect_id == "linked" for e in s.entities["rider"].active_effects)
            else ()
        )
        hooks.register_trigger(
            TriggerHook(
                hook_id="t_step_drop",
                timing=TriggerTiming.ON_STEP_ENTER,
                predicate=lambda s, p, c: p.get("to_pos") == (1, 0),
                handler=lambda s, t, p, c: (
                    ApplyEffectOp(
                        "mech",
                        ActiveEffect(
                            "slowed_cap",
                            "Speed 2",
                            stat_modifiers=(StatModifier("speed", ModStage.CAP, 2),),
                        ),
                    ),
                    TransformStateOp(
                        lambda st: replace(
                            st,
                            entities=frozendict(
                                {
                                    **st.entities,
                                    "rider": replace(
                                        st.entities["rider"], active_effects=()
                                    ),
                                }
                            ),
                        )
                    ),
                ),
            )
        )
        entities = frozendict(
            {
                "mech": make_entity("mech", team=1, position=(0, 0)),
                "rider": make_entity(
                    "rider",
                    team=1,
                    position=(0, 0),
                    active_effects=(ActiveEffect("linked", "Linked"),),
                ),
            }
        )
        ctx = EngineContext(hooks=hooks)
        state = step(
            CombatState(combat_id="c1", entities=entities),
            StartCombatIntent(),
            ctx,
        ).state
        state = step(state, SelectTurnIntent("mech"), ctx).state

        # Empty MoveIntent path rejected
        with self.assertRaises(EngineError):
            step(state, MoveIntent("mech", ()), ctx)

        # 4-step path: after step 0 at (1, 0), speed drops to 2 and rider unlinks!
        # Step 1 moves mech to (2, 0) WITHOUT dragging rider, then step 2 is blocked by speed=2!
        res = step(
            state, MoveIntent("mech", ((1, 0), (2, 0), (3, 0), (4, 0))), ctx
        )
        self.assertEqual(res.state.entities["mech"].position, (2, 0))
        self.assertEqual(res.state.entities["rider"].position, (1, 0))


if __name__ == "__main__":
    unittest.main()
