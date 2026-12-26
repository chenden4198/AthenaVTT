from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

import pytest
from frozendict import frozendict

from backend.engine import (
    ActionCompletedEvent,
    ActionCost,
    ActionDefinition,
    ActionGrant,
    ActionRegistry,
    ActionStartedEvent,
    ActiveEffect,
    ApplyEffectOp,
    CancelParentFrameOp,
    ChoiceFrame,
    CombatEndedEvent,
    CombatPhase,
    CombatRewoundEvent,
    CombatStartedEvent,
    CombatState,
    CombatTimeline,
    Duration,
    DurationKind,
    EffectExpiredEvent,
    EndTurnIntent,
    EndTurnOp,
    EngineContext,
    EngineError,
    EngineOp,
    EntityId,
    EntityKind,
    EntitySubtype,
    GMOverrideEvent,
    GMOverrideIntent,
    GMOverrideOp,
    GMRewindIntent,
    HookRegistry,
    Intent,
    InterruptTurnOp,
    LogEntry,
    MoveCompletedEvent,
    MoveFrame,
    MoveIntent,
    MoveStepEvent,
    PromptKind,
    PromptOption,
    PushFrameOp,
    ReactionGrant,
    ReactionTakenEvent,
    RemoveEffectOp,
    RespondPromptIntent,
    RoundEndedEvent,
    RoundStartedEvent,
    SelectTurnIntent,
    StartCombatIntent,
    TransformStateOp,
    TriggerEntry,
    TriggerFiredEvent,
    TriggerHook,
    TriggerTiming,
    TurnBudget,
    TurnEndedEvent,
    TurnStartedEvent,
    UseActionIntent,
    derive_legal_actions,
    derive_turn_budget,
    eligible_next_actors,
    has_independent_turn,
    is_hostile,
)
from tests.engine.helpers import make_entity, make_stats


def _has_effect(state: CombatState, entity_id: EntityId, effect_id: str) -> bool:
    entity = state.entities.get(entity_id)
    if entity is None:
        return False
    return any(eff.effect_id == effect_id for eff in entity.active_effects)


def _symbiosis_host(state: CombatState, goblin_id: EntityId) -> EntityId | None:
    goblin = state.entities.get(goblin_id)
    if goblin is None:
        return None
    for eff in goblin.active_effects:
        if eff.effect_id == "symbiosis":
            host = eff.data.get("host_id")
            if isinstance(host, str):
                return host
    return None


def _build_scenario() -> tuple[CombatTimeline, EngineContext, list[str]]:
    trace: list[str] = []
    actions = ActionRegistry()
    hooks = HookRegistry()

    # ------------------------------------------------------------------
    # Action definitions (lightweight stubs logging trace + minimal ops)
    # ------------------------------------------------------------------

    def handle_skirmish(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:skirmish:{actor_id}")
        ops: list[EngineOp] = []
        if payload.get("apply_eot_marker") and state.active_turn is not None:
            ops.append(
                ApplyEffectOp(
                    entity_id=actor_id,
                    effect=ActiveEffect(
                        effect_id=f"{actor_id}_eot",
                        name=f"{actor_id} EOT Marker",
                        source_entity_id=actor_id,
                        duration=Duration(
                            DurationKind.END_OF_CURRENT_TURN,
                            applied_on_turn_id=state.active_turn.turn_id,
                        ),
                    ),
                )
            )
        return tuple(ops)

    actions.register(
        ActionDefinition(
            action_id="skirmish",
            cost=ActionCost.QUICK,
            handler=handle_skirmish,
        )
    )

    def handle_invade(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:invade:{actor_id}")
        ops: list[EngineOp] = []
        if payload.get("apply_eot_marker") and state.active_turn is not None:
            ops.append(
                ApplyEffectOp(
                    entity_id=actor_id,
                    effect=ActiveEffect(
                        effect_id=f"{actor_id}_eot",
                        name=f"{actor_id} EOT Marker",
                        source_entity_id=actor_id,
                        duration=Duration(
                            DurationKind.END_OF_CURRENT_TURN,
                            applied_on_turn_id=state.active_turn.turn_id,
                        ),
                    ),
                )
            )
        return tuple(ops)

    actions.register(
        ActionDefinition(
            action_id="invade",
            cost=ActionCost.QUICK,
            handler=handle_invade,
        )
    )

    def handle_overcharge_stub(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:overcharge:{actor_id}")
        return ()

    actions.register(
        ActionDefinition(
            action_id="overcharge_stub",
            cost=ActionCost.OVERCHARGE,
            handler=handle_overcharge_stub,
        )
    )

    def handle_convergence_point(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        mode = payload.get("mode")
        target = payload.get("target")
        if not isinstance(mode, str) or not isinstance(target, str):
            raise TypeError("convergence_point requires mode and target")
        trace.append(f"r{state.round_number}:convergence_point:{mode}:{target}")
        if mode == "pause_now":
            return (InterruptTurnOp(actor_id=target, consume_activation=True),)
        if mode == "after_turn":
            return (
                ApplyEffectOp(
                    entity_id=actor_id,
                    effect=ActiveEffect(
                        effect_id="convergence_after_turn",
                        name="Convergence Point (After Turn)",
                        source_entity_id=actor_id,
                        duration=Duration(DurationKind.UNTIL_CLEARED),
                        data=frozendict(
                            {
                                "next_actor": target,
                                "round_number": state.round_number,
                            }
                        ),
                    ),
                ),
            )
        raise RuntimeError(f"Unknown convergence_point mode '{mode}'")

    actions.register(
        ActionDefinition(
            action_id="convergence_point",
            cost=ActionCost.PROTOCOL,
            handler=handle_convergence_point,
        )
    )

    def handle_symbiosis(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        host_id = payload.get("host_id", "striker")
        if not isinstance(host_id, str):
            raise TypeError("symbiosis requires string host_id")
        trace.append(f"r{state.round_number}:symbiosis:{actor_id}->{host_id}")
        turn_id = state.active_turn.turn_id if state.active_turn is not None else None
        host_pos = state.entities[host_id].position

        def attach_goblin(s: CombatState) -> CombatState:
            gob = s.entities[actor_id]
            updated = replace(gob, activations_per_round=0, position=host_pos)
            return replace(s, entities=frozendict({**s.entities, actor_id: updated}))

        return (
            ApplyEffectOp(
                entity_id=actor_id,
                effect=ActiveEffect(
                    effect_id="symbiosis",
                    name="Symbiosis",
                    source_entity_id=actor_id,
                    duration=Duration(DurationKind.UNTIL_CLEARED),
                    data=frozendict({"host_id": host_id}),
                ),
            ),
            # Start-of-next-turn warmup effects on BOTH host and goblin to prove
            # shared-turn start-of-turn ticking fires for both co-actors on striker's
            # next shared turn (Round 1, Turn 5).
            ApplyEffectOp(
                entity_id=host_id,
                effect=ActiveEffect(
                    effect_id="symbiosis_sync_host",
                    name="Symbiosis Sync (Host)",
                    source_entity_id=actor_id,
                    duration=Duration(
                        DurationKind.START_OF_NEXT_TURN,
                        applied_on_turn_id=turn_id,
                    ),
                ),
            ),
            ApplyEffectOp(
                entity_id=actor_id,
                effect=ActiveEffect(
                    effect_id="symbiosis_sync_goblin",
                    name="Symbiosis Sync (Goblin)",
                    source_entity_id=actor_id,
                    duration=Duration(
                        DurationKind.START_OF_NEXT_TURN,
                        applied_on_turn_id=turn_id,
                    ),
                ),
            ),
            TransformStateOp(attach_goblin),
        )

    actions.register(
        ActionDefinition(
            action_id="symbiosis",
            cost=ActionCost.QUICK,
            handler=handle_symbiosis,
        )
    )

    def handle_detach(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:detach:{actor_id}")

        def restore_independent(s: CombatState) -> CombatState:
            gob = s.entities[actor_id]
            return replace(
                s,
                entities=frozendict(
                    {**s.entities, actor_id: replace(gob, activations_per_round=1)}
                ),
            )

        return (
            RemoveEffectOp(entity_id=actor_id, effect_id="symbiosis", reason="detached"),
            TransformStateOp(restore_independent),
        )

    actions.register(
        ActionDefinition(
            action_id="detach",
            cost=ActionCost.QUICK,
            handler=handle_detach,
        )
    )

    def handle_prepare(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:prepare:{actor_id}")
        deferred_grant = ReactionGrant(
            action_id="prepared_shot",
            name="Prepared Shot",
            source_id="prepare_r3",
            uses_remaining=1,
            max_uses_per_round=1,
            trigger_timing=TriggerTiming.AFTER_MOVE,
        )

        def add_grant(s: CombatState) -> CombatState:
            ent = s.entities[actor_id]
            updated = replace(
                ent, granted_reactions=(*ent.granted_reactions, deferred_grant)
            )
            return replace(s, entities=frozendict({**s.entities, actor_id: updated}))

        return (TransformStateOp(add_grant),)

    actions.register(
        ActionDefinition(
            action_id="prepare",
            cost=ActionCost.QUICK,
            handler=handle_prepare,
        )
    )

    def handle_prepared_shot(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        mover = payload.get("actor_id")
        trace.append(f"r{state.round_number}:prepared_shot:{actor_id}->{mover}")
        return ()

    def pred_prepared_shot(
        state: CombatState,
        reactor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> bool:
        mover_id = payload.get("actor_id")
        if not isinstance(mover_id, str) or payload.get("cancelled"):
            return False
        reactor = state.entities[reactor_id]
        mover = state.entities.get(mover_id)
        return mover is not None and is_hostile(reactor, mover)

    # Note: reaction_timing is intentionally None on ActionDefinition so the engine
    # must honor ReactionGrant.trigger_timing == TriggerTiming.AFTER_MOVE.
    actions.register(
        ActionDefinition(
            action_id="prepared_shot",
            cost=ActionCost.REACTION,
            handler=handle_prepared_shot,
            reaction_timing=None,
            reaction_predicate=pred_prepared_shot,
        )
    )

    def handle_choice_strike(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:choice_strike_prompt:{actor_id}")
        frame = ChoiceFrame(
            frame_seq=0,
            actor_id=actor_id,
            title="Commit Choice Strike?",
            options=(
                PromptOption(choice_id="confirm", label="Commit Strike"),
                PromptOption(choice_id="decline", label="Abort Strike"),
            ),
            callback_hook_id="choice_strike_cb",
        )
        return (PushFrameOp(frame),)

    actions.register(
        ActionDefinition(
            action_id="choice_strike",
            cost=ActionCost.QUICK,
            handler=handle_choice_strike,
        )
    )

    def choice_strike_callback(
        state: CombatState,
        option: PromptOption,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:choice_strike_cb:{option.choice_id}")
        if option.choice_id == "decline":
            return (CancelParentFrameOp(reason="player_declined"),)
        return ()

    hooks.register_choice_callback("choice_strike_cb", choice_strike_callback)

    def handle_puppet_move(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        drone_id = payload.get("drone_id", "turret_drone_1")
        raw_path = payload.get("path", ())
        if not isinstance(drone_id, str) or not isinstance(raw_path, tuple):
            raise TypeError("puppet_move requires drone_id and tuple path")
        path = tuple(raw_path)
        trace.append(f"r{state.round_number}:puppet_move:{actor_id}->{drone_id}")
        frame = MoveFrame(
            frame_seq=0,
            actor_id=drone_id,
            path=path,
            involuntary=True,
        )
        return (PushFrameOp(frame),)

    actions.register(
        ActionDefinition(
            action_id="puppet_move",
            cost=ActionCost.QUICK,
            handler=handle_puppet_move,
        )
    )

    def handle_overwatch(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        mover = payload.get("actor_id")
        trace.append(f"r{state.round_number}:overwatch:{actor_id}->{mover}")
        return ()

    def pred_overwatch(
        state: CombatState,
        reactor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> bool:
        if payload.get("involuntary"):
            return False
        mover_id = payload.get("actor_id")
        if not isinstance(mover_id, str):
            return False
        reactor = state.entities[reactor_id]
        mover = state.entities.get(mover_id)
        if mover is None or not is_hostile(reactor, mover):
            return False
        return ctx.spatial.in_threat(state, reactor_id, mover_id, weapon_threat=2)

    actions.register(
        ActionDefinition(
            action_id="overwatch",
            cost=ActionCost.REACTION,
            handler=handle_overwatch,
            reaction_timing=TriggerTiming.BEFORE_MOVE_START,
            reaction_predicate=pred_overwatch,
        )
    )

    def handle_brace(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        attacker = payload.get("actor_id")
        trace.append(f"r{state.round_number}:brace:{actor_id}<-{attacker}")
        return ()

    def pred_brace(
        state: CombatState,
        reactor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> bool:
        if state.round_number != 1:
            return False
        return (
            payload.get("action_id") == "overwatch"
            and payload.get("actor_id") == "ultra"
            and state.active_turn is not None
            and reactor_id in state.active_turn.actor_ids
        )

    actions.register(
        ActionDefinition(
            action_id="brace",
            cost=ActionCost.REACTION,
            handler=handle_brace,
            reaction_timing=TriggerTiming.BEFORE_ACTION,
            reaction_predicate=pred_brace,
        )
    )

    def handle_turret_attack(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trigger_actor = payload.get("actor_id")
        trace.append(f"r{state.round_number}:turret_attack:{actor_id}->{trigger_actor}")
        return ()

    def pred_turret_attack(
        state: CombatState,
        reactor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> bool:
        if state.round_number not in (1, 2):
            return False
        if payload.get("cancelled") or payload.get("action_id") != "skirmish":
            return False
        acting_id = payload.get("actor_id")
        if not isinstance(acting_id, str):
            return False
        reactor = state.entities[reactor_id]
        acting = state.entities.get(acting_id)
        if acting is None or not is_hostile(reactor, acting):
            return False
        # In Round 1 fire only after Gorgon has moved/armed its drone (on ultra/sniper),
        # and in Round 2 fire on ultra's turn after Gorgon's turn so Round 3's
        # InterruptTurnOp proves reaction refresh.
        if state.round_number == 1:
            return acting_id in ("ultra", "sniper")
        return acting_id == "ultra" and state.activations_remaining.get("gorgon", 0) == 0

    actions.register(
        ActionDefinition(
            action_id="turret_attack",
            cost=ActionCost.REACTION,
            handler=handle_turret_attack,
            reaction_timing=TriggerTiming.AFTER_ACTION,
            reaction_predicate=pred_turret_attack,
        )
    )

    def handle_mimic_mesh(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        mover = payload.get("actor_id")
        trace.append(f"r{state.round_number}:mimic_mesh:{actor_id}->{mover}")
        return ()

    def pred_mimic_mesh(
        state: CombatState,
        reactor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> bool:
        if state.round_number not in (1, 4):
            return False
        if payload.get("cancelled") or payload.get("involuntary"):
            return False
        mover_id = payload.get("actor_id")
        if not isinstance(mover_id, str):
            return False
        reactor = state.entities[reactor_id]
        mover = state.entities.get(mover_id)
        return mover is not None and is_hostile(reactor, mover)

    actions.register(
        ActionDefinition(
            action_id="mimic_mesh",
            cost=ActionCost.REACTION,
            handler=handle_mimic_mesh,
            reaction_timing=TriggerTiming.AFTER_MOVE,
            reaction_predicate=pred_mimic_mesh,
        )
    )

    def handle_atlas_counter(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        target_id = payload.get("actor_id")
        if not isinstance(target_id, str):
            raise TypeError("atlas_counter expected acting target_id")
        trace.append(f"r{state.round_number}:atlas_counter:{actor_id}->{target_id}")
        if state.round_number == 4 and target_id == "sniper":
            turn_id = (
                state.active_turn.turn_id if state.active_turn is not None else None
            )
            return (
                ApplyEffectOp(
                    entity_id=target_id,
                    effect=ActiveEffect(
                        effect_id="stunned",
                        name="Stunned",
                        source_entity_id=actor_id,
                        duration=Duration(
                            DurationKind.END_OF_NEXT_TURN,
                            applied_on_turn_id=turn_id,
                        ),
                    ),
                ),
                EndTurnOp(reason="stunned_mid_turn"),
            )
        return ()

    def pred_atlas_counter(
        state: CombatState,
        reactor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> bool:
        if state.round_number != 4 or payload.get("action_id") != "skirmish":
            return False
        acting_id = payload.get("actor_id")
        if not isinstance(acting_id, str):
            return False
        reactor = state.entities[reactor_id]
        acting = state.entities.get(acting_id)
        return acting is not None and is_hostile(reactor, acting)

    actions.register(
        ActionDefinition(
            action_id="atlas_counter",
            cost=ActionCost.REACTION,
            handler=handle_atlas_counter,
            reaction_timing=TriggerTiming.BEFORE_ACTION,
            reaction_predicate=pred_atlas_counter,
        )
    )

    def handle_stun_strike(
        state: CombatState,
        actor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        target = payload.get("actor_id")
        trace.append(f"r{state.round_number}:stun_strike_rx:{actor_id}->{target}")
        return ()

    def pred_stun_strike_rx(
        state: CombatState,
        reactor_id: EntityId,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> bool:
        return (
            state.round_number == 2
            and payload.get("actor_id") == "amber"
            and payload.get("action_id") == "skirmish"
        )

    actions.register(
        ActionDefinition(
            action_id="stun_strike",
            cost=ActionCost.REACTION,
            handler=handle_stun_strike,
            reaction_timing=TriggerTiming.BEFORE_ACTION,
            reaction_predicate=pred_stun_strike_rx,
        )
    )

    # ------------------------------------------------------------------
    # Hook registrations (budgets, co-actors, linked movers, triggers)
    # ------------------------------------------------------------------

    def budget_modifier(
        state: CombatState,
        entity_id: EntityId,
        budget: TurnBudget,
        ctx: EngineContext,
    ) -> TurnBudget:
        if entity_id == "gorgon":
            budget = replace(budget, reactions_per_turn=2)
        if _has_effect(state, entity_id, "symbiosis"):
            budget = replace(
                budget,
                can_move=False,
                standard_moves=0,
                move_spaces=0,
                overcharges_per_turn=0,
                blocked_costs=budget.blocked_costs | frozenset({ActionCost.OVERCHARGE}),
            )
        if _has_effect(state, entity_id, "stunned"):
            budget = replace(
                budget,
                can_move=False,
                standard_moves=0,
                move_spaces=0,
                quick_actions=0,
                full_actions=0,
                overcharges_per_turn=0,
                blocked_costs=budget.blocked_costs
                | frozenset(
                    {
                        ActionCost.QUICK,
                        ActionCost.FULL,
                        ActionCost.PROTOCOL,
                        ActionCost.FREE,
                        ActionCost.OVERCHARGE,
                        ActionCost.REACTION,
                    }
                ),
            )
        return budget

    hooks.register_budget_modifier(budget_modifier)

    def resolve_symbiosis_co_actors(
        state: CombatState, primary_id: EntityId, ctx: EngineContext
    ) -> tuple[EntityId, ...]:
        attached = [
            ent_id
            for ent_id in state.entities
            if _symbiosis_host(state, ent_id) == primary_id
        ]
        return tuple(attached)

    hooks.register_turn_co_actor_hook(resolve_symbiosis_co_actors)

    def resolve_symbiosis_linked_movers(
        state: CombatState, mover_id: EntityId, ctx: EngineContext
    ) -> tuple[EntityId, ...]:
        attached = [
            ent_id
            for ent_id in state.entities
            if _symbiosis_host(state, ent_id) == mover_id
        ]
        return tuple(attached)

    hooks.register_linked_mover_hook(resolve_symbiosis_linked_movers)

    def select_next_turn_hook(
        state: CombatState, ctx: EngineContext
    ) -> tuple[EntityId, ...] | None:
        amber = state.entities.get("amber")
        if amber is None:
            return None
        for eff in amber.active_effects:
            if eff.effect_id != "convergence_after_turn":
                continue
            target = eff.data.get("next_actor")
            target_round = eff.data.get("round_number")
            if (
                isinstance(target, str)
                and target_round == state.round_number
                and state.activations_remaining.get(target, 0) > 0
            ):
                return (target,)
        return None

    hooks.select_next_turn = select_next_turn_hook

    # Controller passive triggers + Round 2/4/5 scenario triggers

    def _on_turn_start_hazard(
        state: CombatState,
        entry: TriggerEntry,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:trigger:ctrl_turn_start_hazard")
        return ()

    hooks.register_trigger(
        TriggerHook(
            hook_id="ctrl_turn_start_hazard",
            timing=TriggerTiming.ON_TURN_START,
            source_entity_id="controller",
            label="Controller Hazard Zone",
            predicate=lambda s, p, c: (
                s.round_number == 2 and "striker" in _tuple_of_str(p.get("actor_ids"))
            ),
            handler=_on_turn_start_hazard,
        )
    )

    def _on_step_enter_mine(
        state: CombatState,
        entry: TriggerEntry,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        striker_pos = state.entities["striker"].position
        goblin_pos = state.entities["goblin"].position
        assert striker_pos == (2, 2)
        assert goblin_pos == (2, 2)
        assert payload.get("linked_actor_ids") == ("goblin",)
        trace.append(
            f"r{state.round_number}:trigger:ctrl_mine@{striker_pos}:goblin@{goblin_pos}"
        )
        return ()

    hooks.register_trigger(
        TriggerHook(
            hook_id="ctrl_step_mine",
            timing=TriggerTiming.ON_STEP_ENTER,
            source_entity_id="controller",
            label="Controller Mine",
            predicate=lambda s, p, c: (
                s.round_number == 2
                and p.get("actor_id") == "striker"
                and p.get("to_pos") == (2, 2)
            ),
            handler=_on_step_enter_mine,
        )
    )

    def _on_round_end_pulse(
        state: CombatState,
        entry: TriggerEntry,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:trigger:ctrl_round_end_pulse")
        if state.round_number == 1:
            return (
                ApplyEffectOp(
                    entity_id="striker",
                    effect=ActiveEffect(
                        effect_id="r1_pulse_tag_host",
                        name="Round 1 Pulse Tag (Host)",
                        source_entity_id="controller",
                        duration=Duration(DurationKind.START_OF_NEXT_TURN),
                    ),
                ),
                ApplyEffectOp(
                    entity_id="goblin",
                    effect=ActiveEffect(
                        effect_id="r1_pulse_tag_goblin",
                        name="Round 1 Pulse Tag (Goblin)",
                        source_entity_id="controller",
                        duration=Duration(DurationKind.START_OF_NEXT_TURN),
                    ),
                ),
            )
        return ()

    hooks.register_trigger(
        TriggerHook(
            hook_id="ctrl_round_end_pulse",
            timing=TriggerTiming.ON_ROUND_END,
            source_entity_id="controller",
            label="Controller Round-End Pulse",
            predicate=lambda s, p, c: True,
            handler=_on_round_end_pulse,
        )
    )

    def _on_r5_round_end_surge(
        state: CombatState,
        entry: TriggerEntry,
        payload: Mapping[str, object],
        ctx: EngineContext,
    ) -> tuple[EngineOp, ...]:
        trace.append(f"r{state.round_number}:trigger:r5_round_end_surge")
        return ()

    hooks.register_trigger(
        TriggerHook(
            hook_id="r5_round_end_surge",
            timing=TriggerTiming.ON_ROUND_END,
            source_entity_id="controller",
            label="Round 5 Environmental Surge",
            predicate=lambda s, p, c: p.get("round_number") == 5,
            handler=_on_r5_round_end_surge,
        )
    )

    # Round 2 simultaneous triggers for Lancer RAW other-before-active ordering
    hooks.register_trigger(
        TriggerHook(
            hook_id="ctrl_r2_jammer",
            timing=TriggerTiming.BEFORE_ACTION,
            source_entity_id="controller",
            label="Controller Signal Jammer",
            priority=0,
            predicate=lambda s, p, c: (
                s.round_number == 2
                and p.get("actor_id") == "amber"
                and p.get("action_id") == "skirmish"
            ),
            handler=lambda s, e, p, c: (
                trace.append(f"r{s.round_number}:trigger:ctrl_r2_jammer"),
                (),
            )[1],
        )
    )

    hooks.register_trigger(
        TriggerHook(
            hook_id="amber_r2_self_trigger",
            timing=TriggerTiming.BEFORE_ACTION,
            source_entity_id="amber",
            label="Amber Phantom Self Telemetry",
            priority=0,
            predicate=lambda s, p, c: (
                s.round_number == 2
                and p.get("actor_id") == "amber"
                and p.get("action_id") == "skirmish"
            ),
            handler=lambda s, e, p, c: (
                trace.append(f"r{s.round_number}:trigger:amber_r2_self_trigger"),
                (),
            )[1],
        )
    )

    # Round 4 ON_TURN_END trigger to verify EndTurnOp still fires ON_TURN_END
    hooks.register_trigger(
        TriggerHook(
            hook_id="r4_sniper_turn_end_check",
            timing=TriggerTiming.ON_TURN_END,
            source_entity_id="controller",
            label="Sniper Turn-End Telemetry",
            predicate=lambda s, p, c: (
                s.round_number == 4 and "sniper" in _tuple_of_str(p.get("actor_ids"))
            ),
            handler=lambda s, e, p, c: (
                trace.append(f"r{s.round_number}:trigger:r4_sniper_turn_end_check"),
                (),
            )[1],
        )
    )

    def should_end_after_round_6(
        state: CombatState, ctx: EngineContext
    ) -> str | None:
        if state.phase == CombatPhase.ROUND_END and state.round_number >= 6:
            return "sitrep_complete_round_6"
        return None

    hooks.should_end_combat = should_end_after_round_6

    # ------------------------------------------------------------------
    # Fixed Cast
    # ------------------------------------------------------------------

    amber = make_entity(
        "amber",
        name="Amber Phantom",
        team=1,
        position=(0, 0),
        base_stats=make_stats(speed=4),
        granted_actions=(
            ActionGrant("convergence_point", "Convergence Point", ActionCost.PROTOCOL),
            ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),
        ),
        granted_reactions=(
            ReactionGrant(
                action_id="overwatch",
                name="Overwatch",
                source_id="amber_ow",
                max_uses_per_round=1,
            ),
        ),
    )

    goblin = make_entity(
        "goblin",
        name="Goblin",
        team=1,
        position=(1, 0),
        base_stats=make_stats(speed=5),
        granted_actions=(
            ActionGrant("symbiosis", "Symbiosis", ActionCost.QUICK),
            ActionGrant("detach", "Detach", ActionCost.QUICK),
            ActionGrant("invade", "Invade", ActionCost.QUICK),
            ActionGrant("overcharge_stub", "Overcharge", ActionCost.OVERCHARGE),
        ),
        granted_reactions=(
            ReactionGrant(
                action_id="overwatch",
                name="Overwatch",
                source_id="goblin_ow",
                max_uses_per_round=1,
            ),
        ),
    )

    striker = make_entity(
        "striker",
        name="Host Mech",
        team=1,
        position=(4, 1),
        base_stats=make_stats(speed=4),
        granted_actions=(
            ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),
            ActionGrant("prepare", "Prepare", ActionCost.QUICK),
            ActionGrant("choice_strike", "Choice Strike", ActionCost.QUICK),
        ),
        granted_reactions=(
            ReactionGrant(
                action_id="brace",
                name="Brace",
                source_id="striker_brace",
                max_uses_per_round=1,
                trigger_timing=TriggerTiming.BEFORE_ACTION,
            ),
        ),
    )

    gorgon = make_entity(
        "gorgon",
        name="Gorgon",
        team=1,
        position=(0, 4),
        base_stats=make_stats(speed=4),
        granted_actions=(
            ActionGrant("puppet_move", "Puppet Move", ActionCost.QUICK),
            ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),
        ),
        granted_reactions=(
            ReactionGrant(
                action_id="turret_attack",
                name="Turret Drone 1",
                source_id="turret_1",
                max_uses_per_round=1,
                trigger_timing=TriggerTiming.AFTER_ACTION,
            ),
            ReactionGrant(
                action_id="turret_attack",
                name="Turret Drone 2",
                source_id="turret_2",
                max_uses_per_round=1,
                trigger_timing=TriggerTiming.AFTER_ACTION,
            ),
            ReactionGrant(
                action_id="mimic_mesh",
                name="Mimic Mesh",
                source_id="gorgon_mimic",
                max_uses_per_round=None,
                uses_remaining=None,
                trigger_timing=TriggerTiming.AFTER_MOVE,
            ),
            ReactionGrant(
                action_id="atlas_counter",
                name="Atlas Counter",
                source_id="gorgon_atlas",
                max_uses_per_round=None,
                uses_remaining=2,
                trigger_timing=TriggerTiming.BEFORE_ACTION,
            ),
        ),
    )

    turret_drone_1 = make_entity(
        "turret_drone_1",
        name="Turret Drone 1",
        team=1,
        kind=EntityKind.CHARACTER,
        subtype=EntitySubtype.DRONE,
        owner_id="gorgon",
        position=(1, 4),
    )

    turret_drone_2 = make_entity(
        "turret_drone_2",
        name="Turret Drone 2",
        team=1,
        kind=EntityKind.CHARACTER,
        subtype=EntitySubtype.DRONE,
        owner_id="gorgon",
        position=(1, 5),
    )

    ultra = make_entity(
        "ultra",
        name="Ultra",
        team=2,
        activations_per_round=2,
        position=(5, 0),
        base_stats=make_stats(speed=4),
        granted_actions=(
            ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),
        ),
        granted_reactions=(
            ReactionGrant(
                action_id="overwatch",
                name="Overwatch",
                source_id="ultra_ow",
                max_uses_per_round=1,
            ),
            ReactionGrant(
                action_id="stun_strike",
                name="Ultra Snap Counter",
                source_id="ultra_stun_rx",
                max_uses_per_round=1,
                trigger_timing=TriggerTiming.BEFORE_ACTION,
            ),
        ),
    )

    sniper = make_entity(
        "sniper",
        name="Sniper",
        team=2,
        position=(6, 0),
        base_stats=make_stats(speed=4),
        granted_actions=(ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),),
        granted_reactions=(
            ReactionGrant(
                action_id="overwatch",
                name="Overwatch",
                source_id="sniper_ow",
                max_uses_per_round=1,
            ),
        ),
    )

    controller = make_entity(
        "controller",
        name="Controller",
        team=2,
        position=(8, 0),
        base_stats=make_stats(speed=4),
        granted_actions=(ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),),
    )

    cover_wall = make_entity(
        "cover_wall",
        name="Cover Wall",
        team=None,
        kind=EntityKind.OBJECT,
        subtype=EntitySubtype.OBJECT,
        position=(4, 0),
    )

    entities = frozendict(
        {
            ent.id: ent
            for ent in (
                amber,
                goblin,
                striker,
                gorgon,
                turret_drone_1,
                turret_drone_2,
                ultra,
                sniper,
                controller,
                cover_wall,
            )
        }
    )

    initial_state = CombatState(combat_id="six_round_sitrep", entities=entities)
    timeline = CombatTimeline.create(initial_state, timestamp="2026-01-01T00:00:00+00:00")
    ctx = EngineContext(actions=actions, hooks=hooks)
    return timeline, ctx, trace


def _tuple_of_str(value: object) -> tuple[str, ...]:
    if isinstance(value, tuple):
        return tuple(item for item in value if isinstance(item, str))
    return ()


def _find_option(
    state: CombatState,
    *,
    actor_id: EntityId | None = None,
    action_id: str | None = None,
    grant_id: str | None = None,
    choice_id: str | None = None,
) -> PromptOption:
    prompt = state.pending_prompt
    assert prompt is not None, "Expected a pending prompt"
    for opt in prompt.options:
        if choice_id is not None and opt.choice_id != choice_id:
            continue
        if actor_id is not None and opt.actor_id != actor_id:
            continue
        if action_id is not None and opt.action_id != action_id:
            continue
        if grant_id is not None and opt.payload.get("grant_id") != grant_id:
            continue
        return opt
    raise AssertionError(
        f"No option matching actor={actor_id}, action={action_id}, "
        f"grant_id={grant_id}, choice_id={choice_id} in {prompt.options}"
    )


def test_six_round_lancer_combat_scenario() -> None:
    timeline, ctx, trace = _build_scenario()
    tick = 0

    def dispatch(intent: Intent) -> LogEntry:
        nonlocal tick
        tick += 1
        ts = f"2026-01-01T00:{tick // 60:02d}:{tick % 60:02d}+00:00"
        return timeline.dispatch(intent, ctx, timestamp=ts)

    # ==================================================================
    # START COMBAT -> ROUND 1
    # ==================================================================
    start_entry = timeline.dispatch(
        StartCombatIntent(), ctx, timestamp="2026-01-01T00:00:01+00:00"
    )
    tick = 1
    assert any(isinstance(e, CombatStartedEvent) for e in start_entry.events)
    assert RoundStartedEvent(round_number=1, starting_team=1) in start_entry.events

    s = timeline.current_state
    assert s.phase == CombatPhase.AWAITING_TURN
    assert s.round_number == 1
    assert s.next_team == 1

    # Drones and neutral objects receive 0 independent activations and are
    # rejected even with bypass_schedule=True.
    for non_turn_id in ("turret_drone_1", "turret_drone_2", "cover_wall"):
        assert not has_independent_turn(s.entities[non_turn_id])
        assert s.activations_remaining.get(non_turn_id, 0) == 0
        with pytest.raises(EngineError):
            timeline.dispatch(SelectTurnIntent(non_turn_id), ctx)
        with pytest.raises(EngineError):
            timeline.dispatch(
                SelectTurnIntent(non_turn_id, bypass_schedule=True), ctx
            )

    assert s.activations_remaining["ultra"] == 2
    assert set(eligible_next_actors(s, ctx)) == {"amber", "goblin", "striker", "gorgon"}

    # ------------------------------------------------------------------
    # ROUND 1, TURN 1 (Team 1): goblin activates symbiosis on striker
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("goblin"))
    dispatch(UseActionIntent("goblin", "symbiosis", payload={"host_id": "striker"}))
    s = timeline.current_state
    assert _symbiosis_host(s, "goblin") == "striker"
    assert s.entities["goblin"].activations_per_round == 0
    assert s.entities["goblin"].position == s.entities["striker"].position == (4, 1)
    dispatch(EndTurnIntent("goblin"))
    assert timeline.current_state.next_team == 2

    # ------------------------------------------------------------------
    # ROUND 1, TURN 2 (Team 2): controller quiet turn
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("controller"))
    dispatch(UseActionIntent("controller", "skirmish"))
    dispatch(EndTurnIntent("controller"))
    assert timeline.current_state.next_team == 1

    # ------------------------------------------------------------------
    # ROUND 1, TURN 3 (Team 1): gorgon puppet_move on turret_drone_1
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("gorgon"))
    puppet_entry = timeline.dispatch(
        UseActionIntent(
            "gorgon",
            "puppet_move",
            payload={"drone_id": "turret_drone_1", "path": ((2, 4), (3, 4))},
        ),
        ctx,
        timestamp="2026-01-01T00:00:10+00:00",
    )
    tick = 10
    assert MoveStepEvent("turret_drone_1", (1, 4), (2, 4), 0) in puppet_entry.events
    assert MoveStepEvent("turret_drone_1", (2, 4), (3, 4), 1) in puppet_entry.events
    assert MoveCompletedEvent("turret_drone_1", 2, cancelled=False) in puppet_entry.events
    assert timeline.current_state.entities["turret_drone_1"].position == (3, 4)
    dispatch(EndTurnIntent("gorgon"))
    assert timeline.current_state.next_team == 2

    # ------------------------------------------------------------------
    # ROUND 1, TURN 4 (Team 2 - Turn A): ultra #1
    # Proves Gorgon reactions_per_turn=2 AND Turret Drone deck-of-cards
    # (turret_1 used on Turn A, turret_2 kept available for Turn B).
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    assert timeline.current_state.activations_remaining["ultra"] == 1
    dispatch(UseActionIntent("ultra", "skirmish"))

    # AFTER_ACTION offers both turret_1 and turret_2 distinctly by grant_id
    s = timeline.current_state
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.REACTION
    t1_opt = _find_option(
        s, actor_id="gorgon", action_id="turret_attack", grant_id="turret_attack:turret_1"
    )
    _find_option(
        s, actor_id="gorgon", action_id="turret_attack", grant_id="turret_attack:turret_2"
    )
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, t1_opt.choice_id, actor_id="gorgon"))

    # Return to same AFTER_ACTION window: turret_2 still offered; decline so it
    # remains fresh for Turn B.
    s = timeline.current_state
    assert s.pending_prompt is not None
    _find_option(
        s, actor_id="gorgon", action_id="turret_attack", grant_id="turret_attack:turret_2"
    )
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, "pass", actor_id="gorgon"))
    assert timeline.current_state.pending_prompt is None

    # Ultra moves 1 step: goblin (currently attached to striker at (4, 1)) is
    # within threat=2 and declines Overwatch on BEFORE_MOVE_START; ultra finishes
    # moving -> triggers Gorgon's 2nd reaction this turn (mimic_mesh on AFTER_MOVE).
    dispatch(MoveIntent("ultra", ((5, 1),)))
    s = timeline.current_state
    assert s.pending_prompt is not None
    _find_option(s, actor_id="goblin", action_id="overwatch")
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, "pass", actor_id="goblin"))

    s = timeline.current_state
    assert s.pending_prompt is not None
    mimic_opt = _find_option(
        s, actor_id="gorgon", action_id="mimic_mesh", grant_id="mimic_mesh:gorgon_mimic"
    )
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, mimic_opt.choice_id, actor_id="gorgon"))

    s = timeline.current_state
    assert s.pending_prompt is None
    assert s.active_turn is not None
    assert s.active_turn.reactions_used_by_actor.get("gorgon") == 2
    assert s.entities["gorgon"].granted_reactions[0].uses_since_last_turn == 1
    assert s.entities["gorgon"].granted_reactions[1].uses_since_last_turn == 0
    dispatch(EndTurnIntent("ultra"))
    assert timeline.current_state.next_team == 1

    # ------------------------------------------------------------------
    # ROUND 1, TURN 5 (Team 1): striker moves -> multi-reactor + nested reaction
    # ultra Overwatch -> striker Brace -> sniper Overwatch -> move finishes
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("striker"))
    # Note: goblin is already attached via symbiosis so co-actor resolution is active.
    assert timeline.current_state.active_turn is not None
    assert timeline.current_state.active_turn.actor_ids == ("striker", "goblin")

    dispatch(MoveIntent("striker", ((3, 1), (2, 1))))
    s = timeline.current_state
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.REACTION
    ultra_ow = _find_option(s, actor_id="ultra", action_id="overwatch")
    sniper_ow = _find_option(s, actor_id="sniper", action_id="overwatch")

    # Cross-reactor auth check: sniper cannot claim ultra's reaction option!
    with pytest.raises(EngineError):
        timeline.dispatch(
            RespondPromptIntent(
                s.pending_prompt.prompt_id, ultra_ow.choice_id, actor_id="sniper"
            ),
            ctx,
        )

    # Ultra takes Overwatch -> pauses BEFORE_ACTION for striker's nested Brace!
    r1_ow_entry = timeline.dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, ultra_ow.choice_id, actor_id="ultra"
        ),
        ctx,
        timestamp="2026-01-01T00:00:25+00:00",
    )
    tick = 25
    assert ReactionTakenEvent("ultra", "overwatch", TriggerTiming.BEFORE_MOVE_START) in r1_ow_entry.events
    assert ActionStartedEvent("ultra", "overwatch", ActionCost.REACTION) in r1_ow_entry.events

    s = timeline.current_state
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.REACTION
    brace_opt = _find_option(s, actor_id="striker", action_id="brace")

    # Striker takes nested Brace -> Brace resolves -> ultra Overwatch completes ->
    # returns to BEFORE_MOVE_START where sniper is STILL offered Overwatch!
    brace_entry = timeline.dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, brace_opt.choice_id, actor_id="striker"
        ),
        ctx,
        timestamp="2026-01-01T00:00:26+00:00",
    )
    tick = 26
    assert ActionCompletedEvent("striker", "brace", cancelled=False) in brace_entry.events
    assert ActionCompletedEvent("ultra", "overwatch", cancelled=False) in brace_entry.events

    s = timeline.current_state
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.REACTION
    sniper_ow_again = _find_option(s, actor_id="sniper", action_id="overwatch")
    assert sniper_ow_again.choice_id == sniper_ow.choice_id
    # Ultra must no longer be offered on this window
    assert all(opt.actor_id != "ultra" for opt in s.pending_prompt.options)

    # Sniper takes Overwatch -> striker's 2-step move completes step-by-step!
    sniper_ow_entry = timeline.dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, sniper_ow_again.choice_id, actor_id="sniper"
        ),
        ctx,
        timestamp="2026-01-01T00:00:27+00:00",
    )
    tick = 27
    assert ActionCompletedEvent("sniper", "overwatch", cancelled=False) in sniper_ow_entry.events
    assert MoveStepEvent("striker", (4, 1), (3, 1), 0) in sniper_ow_entry.events
    assert MoveStepEvent("striker", (3, 1), (2, 1), 1) in sniper_ow_entry.events
    assert MoveCompletedEvent("striker", 2, cancelled=False) in sniper_ow_entry.events
    assert timeline.current_state.entities["striker"].position == (2, 1)
    assert timeline.current_state.entities["goblin"].position == (2, 1)
    dispatch(EndTurnIntent("striker"))
    assert timeline.current_state.next_team == 2

    # ------------------------------------------------------------------
    # ROUND 1, TURN 6 (Team 2 - Turn B): sniper skirmish -> ONLY turret_2 offered
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("sniper"))
    dispatch(UseActionIntent("sniper", "skirmish"))
    s = timeline.current_state
    assert s.pending_prompt is not None
    assert all(
        opt.payload.get("grant_id") != "turret_attack:turret_1"
        for opt in s.pending_prompt.options
    )
    t2_opt = _find_option(
        s, actor_id="gorgon", action_id="turret_attack", grant_id="turret_attack:turret_2"
    )
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, t2_opt.choice_id, actor_id="gorgon"))
    assert timeline.current_state.entities["gorgon"].granted_reactions[1].uses_since_last_turn == 1
    dispatch(EndTurnIntent("sniper"))
    assert timeline.current_state.next_team == 1

    # ------------------------------------------------------------------
    # ROUND 1, TURN 7 (Team 1): amber
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("amber"))
    dispatch(UseActionIntent("amber", "skirmish"))
    dispatch(EndTurnIntent("amber"))
    assert timeline.current_state.next_team == 2

    # ------------------------------------------------------------------
    # ROUND 1, TURN 8 (Team 2): ultra #2 -> ends Round 1 -> rolls into Round 2
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    # Both turret_1 and turret_2 are spent since Gorgon's last turn -> no reaction prompt!
    dispatch(UseActionIntent("ultra", "skirmish"))
    assert timeline.current_state.pending_prompt is None
    r1_end_entry = timeline.dispatch(
        EndTurnIntent("ultra"), ctx, timestamp="2026-01-01T00:00:40+00:00"
    )
    tick = 40
    assert RoundEndedEvent(round_number=1) in r1_end_entry.events
    assert (
        TriggerFiredEvent(
            hook_id="ctrl_round_end_pulse",
            timing=TriggerTiming.ON_ROUND_END,
            source_entity_id="controller",
        )
        in r1_end_entry.events
    )
    assert RoundStartedEvent(round_number=2, starting_team=1) in r1_end_entry.events

    # ==================================================================
    # ROUND 2: Goblin Symbiosis + Lancer RAW Simultaneous Ordering + Auth
    # ==================================================================
    s = timeline.current_state
    assert s.round_number == 2
    assert s.phase == CombatPhase.AWAITING_TURN
    assert s.next_team == 1

    # Goblin has 0 independent activations and cannot be selected independently
    assert s.activations_remaining.get("goblin", 0) == 0
    assert "goblin" not in eligible_next_actors(s, ctx)
    with pytest.raises(EngineError):
        timeline.dispatch(SelectTurnIntent("goblin"), ctx)
    with pytest.raises(EngineError):
        timeline.dispatch(SelectTurnIntent("goblin", bypass_schedule=True), ctx)

    # ------------------------------------------------------------------
    # ROUND 2, TURN 1 (Team 1): striker (+ goblin co-actor)
    # ------------------------------------------------------------------
    r2_t1_entry = timeline.dispatch(
        SelectTurnIntent("striker"), ctx, timestamp="2026-01-01T00:00:45+00:00"
    )
    tick = 45
    # Start-of-turn effects expired for BOTH striker and goblin!
    expired_start = {
        (e.entity_id, e.effect_id)
        for e in r2_t1_entry.events
        if isinstance(e, EffectExpiredEvent)
    }
    assert ("striker", "r1_pulse_tag_host") in expired_start
    assert ("goblin", "r1_pulse_tag_goblin") in expired_start
    assert timeline.current_state.active_turn is not None
    assert (
        TurnStartedEvent(
            turn_id=timeline.current_state.active_turn.turn_id,
            round_number=2,
            actor_ids=("striker", "goblin"),
        )
        in r2_t1_entry.events
    )
    assert (
        TriggerFiredEvent(
            hook_id="ctrl_turn_start_hazard",
            timing=TriggerTiming.ON_TURN_START,
            source_entity_id="controller",
        )
        in r2_t1_entry.events
    )

    s = timeline.current_state
    assert s.active_turn is not None
    assert s.active_turn.actor_ids == ("striker", "goblin")

    # Goblin cannot move or overcharge while attached
    goblin_budget = derive_turn_budget(s, "goblin", ctx)
    assert goblin_budget.can_move is False
    assert goblin_budget.overcharges_per_turn == 0
    with pytest.raises(EngineError):
        timeline.dispatch(MoveIntent("goblin", ((2, 2),)), ctx)
    with pytest.raises(EngineError):
        timeline.dispatch(UseActionIntent("goblin", "overcharge_stub"), ctx)

    # Interleave goblin and striker actions with separate TurnSpent pools
    dispatch(UseActionIntent("goblin", "invade", payload={"apply_eot_marker": True}))
    s = timeline.current_state
    assert s.active_turn is not None
    assert s.active_turn.spent_by_actor["goblin"].quick_actions == 1
    assert s.active_turn.spent_by_actor["striker"].quick_actions == 0

    dispatch(UseActionIntent("striker", "skirmish", payload={"apply_eot_marker": True}))
    s = timeline.current_state
    assert s.active_turn is not None
    assert s.active_turn.spent_by_actor["striker"].quick_actions == 1
    assert s.active_turn.spent_by_actor["goblin"].quick_actions == 1

    # Striker moves -> goblin moves in lockstep BEFORE ON_STEP_ENTER mine fires!
    lockstep_entry = timeline.dispatch(
        MoveIntent("striker", ((2, 2), (2, 3))),
        ctx,
        timestamp="2026-01-01T00:00:50+00:00",
    )
    tick = 50
    assert (
        TriggerFiredEvent(
            hook_id="ctrl_step_mine",
            timing=TriggerTiming.ON_STEP_ENTER,
            source_entity_id="controller",
        )
        in lockstep_entry.events
    )
    assert timeline.current_state.entities["striker"].position == (2, 3)
    assert timeline.current_state.entities["goblin"].position == (2, 3)

    # End shared turn -> end-of-turn effects expire for BOTH striker and goblin!
    r2_t1_end = timeline.dispatch(
        EndTurnIntent("striker"), ctx, timestamp="2026-01-01T00:00:51+00:00"
    )
    tick = 51
    expired_end = {
        (e.entity_id, e.effect_id)
        for e in r2_t1_end.events
        if isinstance(e, EffectExpiredEvent)
    }
    assert ("striker", "striker_eot") in expired_end
    assert ("goblin", "goblin_eot") in expired_end
    assert timeline.current_state.next_team == 2

    # ------------------------------------------------------------------
    # ROUND 2, TURN 2 (Team 2): controller
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("controller"))
    dispatch(UseActionIntent("controller", "skirmish"))
    dispatch(EndTurnIntent("controller"))

    # ------------------------------------------------------------------
    # ROUND 2, TURN 3 (Team 1): amber
    # Simultaneous ordering: enemy trigger + enemy reaction resolve STRICTLY
    # before active character's own trigger, + wrong actor_id rejected.
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("amber"))
    dispatch(UseActionIntent("amber", "skirmish"))

    s = timeline.current_state
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.REACTION
    option_ids = {opt.choice_id for opt in s.pending_prompt.options}
    assert "ctrl_r2_jammer" in option_ids
    assert "amber_r2_self_trigger" not in option_ids  # Active bucket held back!
    ultra_rx_opt = _find_option(s, actor_id="ultra", action_id="stun_strike")

    # Wrong actor_id rejected with EngineError
    with pytest.raises(EngineError):
        timeline.dispatch(
            RespondPromptIntent(
                s.pending_prompt.prompt_id, ultra_rx_opt.choice_id, actor_id="amber"
            ),
            ctx,
        )
    with pytest.raises(EngineError):
        timeline.dispatch(
            RespondPromptIntent(
                s.pending_prompt.prompt_id, ultra_rx_opt.choice_id, actor_id="sniper"
            ),
            ctx,
        )

    # Resolve enemy trigger first (still in other-character bucket)
    dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, "ctrl_r2_jammer", as_gm=True
        )
    )
    # Other-character bucket STILL holds ultra's reaction (amber's self trigger
    # still must NOT have fired yet!)
    assert "r2:trigger:amber_r2_self_trigger" not in trace
    s = timeline.current_state
    assert s.pending_prompt is not None
    ultra_rx_opt_2 = _find_option(s, actor_id="ultra", action_id="stun_strike")

    # Resolve enemy reaction -> now other bucket is empty -> amber's self trigger
    # auto-fires -> amber's skirmish executes!
    dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, ultra_rx_opt_2.choice_id, actor_id="ultra"
        )
    )
    assert timeline.current_state.pending_prompt is None
    idx_enemy_trig = trace.index("r2:trigger:ctrl_r2_jammer")
    idx_enemy_rx = trace.index("r2:stun_strike_rx:ultra->amber")
    idx_self_trig = trace.index("r2:trigger:amber_r2_self_trigger")
    idx_action = trace.index("r2:skirmish:amber")
    assert idx_enemy_trig < idx_enemy_rx < idx_self_trig < idx_action
    dispatch(EndTurnIntent("amber"))

    # ------------------------------------------------------------------
    # ROUND 2, TURN 4 (Team 2): sniper
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("sniper"))
    dispatch(UseActionIntent("sniper", "skirmish"))
    dispatch(EndTurnIntent("sniper"))

    # ------------------------------------------------------------------
    # ROUND 2, TURN 5 (Team 1): gorgon (refreshes turret grants)
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("gorgon"))
    assert all(
        g.uses_since_last_turn == 0
        for g in timeline.current_state.entities["gorgon"].granted_reactions
    )
    dispatch(UseActionIntent("gorgon", "skirmish"))
    dispatch(EndTurnIntent("gorgon"))

    # ------------------------------------------------------------------
    # ROUND 2, TURN 6 (Team 2): ultra #1 -> Gorgon spends turret_1 so Round 3's
    # InterruptTurnOp("gorgon") verifies ReactionGrant.uses_since_last_turn reset!
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    dispatch(UseActionIntent("ultra", "skirmish"))
    s = timeline.current_state
    assert s.pending_prompt is not None
    r2_t1_opt = _find_option(
        s, actor_id="gorgon", action_id="turret_attack", grant_id="turret_attack:turret_1"
    )
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, r2_t1_opt.choice_id, actor_id="gorgon"))
    s = timeline.current_state
    assert s.pending_prompt is not None
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, "pass", actor_id="gorgon"))
    assert timeline.current_state.entities["gorgon"].granted_reactions[0].uses_since_last_turn == 1
    dispatch(EndTurnIntent("ultra"))

    # ------------------------------------------------------------------
    # ROUND 2, TURN 7 (Team 2): ultra #2 -> ends Round 2 -> rolls into Round 3
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    dispatch(UseActionIntent("ultra", "skirmish"))
    # Decline turret_2 on ultra #2
    s = timeline.current_state
    assert s.pending_prompt is not None
    dispatch(RespondPromptIntent(s.pending_prompt.prompt_id, "pass", actor_id="gorgon"))
    r2_end = timeline.dispatch(
        EndTurnIntent("ultra"), ctx, timestamp="2026-01-01T00:01:20+00:00"
    )
    tick = 80
    assert RoundEndedEvent(round_number=2) in r2_end.events
    assert RoundStartedEvent(round_number=3, starting_team=1) in r2_end.events

    # ==================================================================
    # ROUND 3: Convergence Point (pause_now) + Prepared Reaction (AFTER_MOVE)
    # ==================================================================
    assert timeline.current_state.round_number == 3
    assert timeline.current_state.entities["gorgon"].granted_reactions[0].uses_since_last_turn == 1

    # ------------------------------------------------------------------
    # ROUND 3, TURN 1 (Team 1): amber pauses turn via Convergence Point -> gorgon
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("amber"))
    dispatch(
        UseActionIntent(
            "amber",
            "convergence_point",
            payload={"mode": "pause_now", "target": "gorgon"},
        )
    )
    s = timeline.current_state
    assert len(s.paused_turns) == 1
    assert s.paused_turns[0].turn.actor_ids == ("amber",)
    assert s.active_turn is not None
    assert s.active_turn.actor_ids == ("gorgon",)
    assert s.activations_remaining["gorgon"] == 0
    # Gorgon's reaction uses_since_last_turn refreshed on interrupted turn start!
    assert all(
        g.uses_since_last_turn == 0 for g in s.entities["gorgon"].granted_reactions
    )

    # Gorgon completes its full turn -> amber's turn automatically resumes!
    dispatch(UseActionIntent("gorgon", "skirmish"))
    resume_entry = timeline.dispatch(
        EndTurnIntent("gorgon"), ctx, timestamp="2026-01-01T00:01:30+00:00"
    )
    tick = 90
    assert (
        ActionCompletedEvent("amber", "convergence_point", cancelled=False)
        in resume_entry.events
    )

    s = timeline.current_state
    assert s.paused_turns == ()
    assert s.active_turn is not None
    assert s.active_turn.actor_ids == ("amber",)
    amber_spent = s.active_turn.spent_by_actor["amber"]
    assert amber_spent.protocols_used == ("convergence_point",)
    assert amber_spent.has_acted_or_moved is False
    assert amber_spent.quick_actions == 0

    # Amber still has full action budget to act!
    dispatch(UseActionIntent("amber", "skirmish"))
    dispatch(EndTurnIntent("amber"))
    assert timeline.current_state.next_team == 2

    # ------------------------------------------------------------------
    # ROUND 3, TURN 2 (Team 2): controller
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("controller"))
    dispatch(UseActionIntent("controller", "skirmish"))
    dispatch(EndTurnIntent("controller"))

    # ------------------------------------------------------------------
    # ROUND 3, TURN 3 (Team 1): striker prepares deferred AFTER_MOVE reaction
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("striker"))
    dispatch(UseActionIntent("striker", "prepare"))
    assert any(
        g.action_id == "prepared_shot" and g.trigger_timing == TriggerTiming.AFTER_MOVE
        for g in timeline.current_state.entities["striker"].granted_reactions
    )
    dispatch(EndTurnIntent("striker"))

    # ------------------------------------------------------------------
    # ROUND 3, TURN 4 (Team 2): ultra #1 moves -> completes ALL steps BEFORE
    # striker's prepared_shot fires in AFTER_MOVE (non-interrupting).
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    r3_move_entry = timeline.dispatch(
        MoveIntent("ultra", ((5, 2), (5, 3))),
        ctx,
        timestamp="2026-01-01T00:01:40+00:00",
    )
    tick = 100
    assert MoveStepEvent("ultra", (5, 1), (5, 2), 0) in r3_move_entry.events
    assert MoveStepEvent("ultra", (5, 2), (5, 3), 1) in r3_move_entry.events
    assert MoveCompletedEvent("ultra", 2, cancelled=False) in r3_move_entry.events
    assert timeline.current_state.entities["ultra"].position == (5, 3)

    s = timeline.current_state
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.REACTION
    prep_opt = _find_option(s, actor_id="striker", action_id="prepared_shot")
    prep_entry = timeline.dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, prep_opt.choice_id, actor_id="striker"
        ),
        ctx,
        timestamp="2026-01-01T00:01:41+00:00",
    )
    tick = 101
    assert ReactionTakenEvent("striker", "prepared_shot", TriggerTiming.AFTER_MOVE) in prep_entry.events
    prep_grant = next(
        g
        for g in timeline.current_state.entities["striker"].granted_reactions
        if g.action_id == "prepared_shot"
    )
    assert prep_grant.uses_remaining == 0
    dispatch(EndTurnIntent("ultra"))

    # ------------------------------------------------------------------
    # ROUND 3, TURNS 5-6 (Team 2): sniper, ultra #2 -> rolls into Round 4
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("sniper"))
    dispatch(UseActionIntent("sniper", "skirmish"))
    dispatch(EndTurnIntent("sniper"))

    dispatch(SelectTurnIntent("ultra"))
    dispatch(UseActionIntent("ultra", "skirmish"))
    r3_end = timeline.dispatch(
        EndTurnIntent("ultra"), ctx, timestamp="2026-01-01T00:01:50+00:00"
    )
    tick = 110
    assert RoundEndedEvent(round_number=3) in r3_end.events
    assert RoundStartedEvent(round_number=4, starting_team=1) in r3_end.events

    # ==================================================================
    # ROUND 4: Convergence Point (after_turn) + Stun EndTurnOp +
    # Unlimited (mimic_mesh) & Charge-Limited (atlas_counter) Reactions
    # ==================================================================
    assert timeline.current_state.round_number == 4

    # ------------------------------------------------------------------
    # ROUND 4, TURN 1 (Team 1): amber schedules striker immediately after turn
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("amber"))
    dispatch(
        UseActionIntent(
            "amber",
            "convergence_point",
            payload={"mode": "after_turn", "target": "striker"},
        )
    )
    dispatch(UseActionIntent("amber", "skirmish"))
    dispatch(EndTurnIntent("amber"))

    s = timeline.current_state
    assert eligible_next_actors(s, ctx) == ("striker",)
    # Normal Team 2 actor is blocked by select_next_turn override
    with pytest.raises(EngineError):
        timeline.dispatch(SelectTurnIntent("ultra"), ctx)

    # ------------------------------------------------------------------
    # ROUND 4, TURN 2 (Team 1 back-to-back!): striker
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("striker"))
    dispatch(UseActionIntent("striker", "skirmish"))
    dispatch(EndTurnIntent("striker"))
    # Normal alternation resumes -> Team 2 next
    assert timeline.current_state.next_team == 2
    assert set(eligible_next_actors(timeline.current_state, ctx)) == {
        "ultra",
        "sniper",
        "controller",
    }

    # ------------------------------------------------------------------
    # ROUND 4, TURN 3 (Team 2): sniper stunned mid-action via atlas_counter (#1/2)
    # + EndTurnOp -> in-flight action cancelled=True, ON_TURN_END still fires!
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("sniper"))
    dispatch(UseActionIntent("sniper", "skirmish"))
    s = timeline.current_state
    assert s.pending_prompt is not None
    atlas_opt_1 = _find_option(
        s, actor_id="gorgon", action_id="atlas_counter", grant_id="atlas_counter:gorgon_atlas"
    )
    stun_entry = timeline.dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, atlas_opt_1.choice_id, actor_id="gorgon"
        ),
        ctx,
        timestamp="2026-01-01T00:02:10+00:00",
    )
    tick = 130
    assert ActionCompletedEvent("sniper", "skirmish", cancelled=True) in stun_entry.events
    assert (
        TriggerFiredEvent(
            hook_id="r4_sniper_turn_end_check",
            timing=TriggerTiming.ON_TURN_END,
            source_entity_id="controller",
        )
        in stun_entry.events
    )
    assert any(
        isinstance(e, TurnEndedEvent) and e.actor_ids == ("sniper",)
        for e in stun_entry.events
    )
    assert "r4:skirmish:sniper" not in trace
    s = timeline.current_state
    assert s.phase == CombatPhase.AWAITING_TURN
    assert s.active_turn is None
    assert _has_effect(s, "sniper", "stunned")
    assert derive_turn_budget(s, "sniper", ctx).can_move is False
    assert s.entities["gorgon"].granted_reactions[3].uses_remaining == 1

    # ------------------------------------------------------------------
    # ROUND 4, TURN 4 (Team 1): gorgon (atlas_counter remains at 1 charge!)
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("gorgon"))
    assert timeline.current_state.entities["gorgon"].granted_reactions[3].uses_remaining == 1
    dispatch(UseActionIntent("gorgon", "skirmish"))
    dispatch(EndTurnIntent("gorgon"))

    # ------------------------------------------------------------------
    # ROUND 4, TURN 5 (Team 2): ultra #1
    # Gorgon fires atlas_counter (#2/2 -> depleted to 0) AND mimic_mesh (#1 in R4)
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    dispatch(UseActionIntent("ultra", "skirmish"))
    s = timeline.current_state
    assert s.pending_prompt is not None
    atlas_opt_2 = _find_option(
        s, actor_id="gorgon", action_id="atlas_counter", grant_id="atlas_counter:gorgon_atlas"
    )
    dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, atlas_opt_2.choice_id, actor_id="gorgon"
        )
    )
    assert timeline.current_state.entities["gorgon"].granted_reactions[3].uses_remaining == 0

    dispatch(MoveIntent("ultra", ((5, 4),)))
    s = timeline.current_state
    assert s.pending_prompt is not None
    r4_mimic_1 = _find_option(
        s, actor_id="gorgon", action_id="mimic_mesh", grant_id="mimic_mesh:gorgon_mimic"
    )
    dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, r4_mimic_1.choice_id, actor_id="gorgon"
        )
    )
    assert timeline.current_state.entities["gorgon"].granted_reactions[2].uses_since_last_turn == 1
    dispatch(EndTurnIntent("ultra"))

    # ------------------------------------------------------------------
    # ROUND 4, TURN 6 (Team 2): controller
    # atlas_counter is depleted (NOT offered!), mimic_mesh fires a 2nd time in R4
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("controller"))
    dispatch(UseActionIntent("controller", "skirmish"))
    assert timeline.current_state.pending_prompt is None  # atlas_counter depleted!

    dispatch(MoveIntent("controller", ((8, 1),)))
    s = timeline.current_state
    assert s.pending_prompt is not None
    r4_mimic_2 = _find_option(
        s, actor_id="gorgon", action_id="mimic_mesh", grant_id="mimic_mesh:gorgon_mimic"
    )
    dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, r4_mimic_2.choice_id, actor_id="gorgon"
        )
    )
    assert timeline.current_state.entities["gorgon"].granted_reactions[2].uses_since_last_turn == 2
    dispatch(EndTurnIntent("controller"))

    # ------------------------------------------------------------------
    # ROUND 4, TURN 7 (Team 2): ultra #2
    # mimic_mesh fires a 3rd time in R4 -> ends Round 4 -> rolls into Round 5
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    dispatch(MoveIntent("ultra", ((5, 5),)))
    s = timeline.current_state
    assert s.pending_prompt is not None
    r4_mimic_3 = _find_option(
        s, actor_id="gorgon", action_id="mimic_mesh", grant_id="mimic_mesh:gorgon_mimic"
    )
    dispatch(
        RespondPromptIntent(
            s.pending_prompt.prompt_id, r4_mimic_3.choice_id, actor_id="gorgon"
        )
    )
    assert timeline.current_state.entities["gorgon"].granted_reactions[2].uses_since_last_turn == 3
    r4_end = timeline.dispatch(
        EndTurnIntent("ultra"), ctx, timestamp="2026-01-01T00:02:40+00:00"
    )
    tick = 160
    assert RoundEndedEvent(round_number=4) in r4_end.events
    assert RoundStartedEvent(round_number=5, starting_team=1) in r4_end.events

    # ==================================================================
    # ROUND 5: ChoiceFrame + CancelParentFrameOp + GMRewindIntent +
    # GMOverrideOp.FORCE_END_TURN from ON_ROUND_END tie prompt
    # ==================================================================
    assert timeline.current_state.round_number == 5

    # ------------------------------------------------------------------
    # ROUND 5, TURN 1 (Team 1): striker choice_strike decline + GMRewindIntent
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("striker"))
    dispatch(UseActionIntent("striker", "choice_strike"))
    s = timeline.current_state
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.CHOICE

    # Wrong actor rejected for ChoiceFrame prompt
    with pytest.raises(EngineError):
        timeline.dispatch(
            RespondPromptIntent(
                s.pending_prompt.prompt_id, "decline", actor_id="amber"
            ),
            ctx,
        )

    decline_entry = timeline.dispatch(
        RespondPromptIntent(s.pending_prompt.prompt_id, "decline", actor_id="striker"),
        ctx,
        timestamp="2026-01-01T00:02:50+00:00",
    )
    tick = 170
    assert ActionCompletedEvent("striker", "choice_strike", cancelled=True) in decline_entry.events
    s = timeline.current_state
    assert s.active_turn is not None
    assert s.active_turn.spent_by_actor["striker"].quick_actions == 0
    assert s.active_turn.spent_by_actor["striker"].has_acted_or_moved is False
    assert "choice_strike" not in s.active_turn.spent_by_actor["striker"].actions_used

    # Record seq before skirmish, execute skirmish, rewind 1 step, replay cleanly
    rewind_target_seq = len(timeline.entries) - 1
    dispatch(UseActionIntent("striker", "skirmish"))
    assert timeline.current_state.active_turn is not None
    assert timeline.current_state.active_turn.spent_by_actor["striker"].quick_actions == 1

    rewind_entry = timeline.dispatch(
        GMRewindIntent(target_seq=rewind_target_seq, reason="undo_misclick"),
        ctx,
        timestamp="2026-01-01T00:02:55+00:00",
    )
    tick = 175
    assert rewind_entry.reverted_to_seq == rewind_target_seq
    assert (
        CombatRewoundEvent(target_seq=rewind_target_seq, reason="undo_misclick")
        in rewind_entry.events
    )
    assert timeline.current_state.active_turn is not None
    assert timeline.current_state.active_turn.spent_by_actor["striker"].quick_actions == 0

    # Replay cleanly after rewind
    dispatch(UseActionIntent("striker", "skirmish"))
    assert timeline.current_state.active_turn is not None
    assert timeline.current_state.active_turn.spent_by_actor["striker"].quick_actions == 1
    dispatch(EndTurnIntent("striker"))

    # ------------------------------------------------------------------
    # ROUND 5, TURN 2 (Team 2): sniper is still Stunned until end of this turn
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("sniper"))
    assert derive_legal_actions(timeline.current_state, "sniper", ctx) == ()
    with pytest.raises(EngineError):
        timeline.dispatch(UseActionIntent("sniper", "skirmish"), ctx)
    with pytest.raises(EngineError):
        timeline.dispatch(MoveIntent("sniper", ((6, 1),)), ctx)
    sniper_r5_end = timeline.dispatch(
        EndTurnIntent("sniper"), ctx, timestamp="2026-01-01T00:03:05+00:00"
    )
    tick = 185
    assert any(
        isinstance(e, EffectExpiredEvent)
        and e.entity_id == "sniper"
        and e.effect_id == "stunned"
        and e.reason == "end_of_next_turn"
        for e in sniper_r5_end.events
    )
    assert not _has_effect(timeline.current_state, "sniper", "stunned")

    # ------------------------------------------------------------------
    # ROUND 5, TURNS 3-7: amber, controller, gorgon, ultra #1, ultra #2
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("amber"))
    dispatch(UseActionIntent("amber", "skirmish"))
    dispatch(EndTurnIntent("amber"))

    dispatch(SelectTurnIntent("controller"))
    dispatch(UseActionIntent("controller", "skirmish"))
    dispatch(EndTurnIntent("controller"))

    dispatch(SelectTurnIntent("gorgon"))
    dispatch(UseActionIntent("gorgon", "skirmish"))
    dispatch(EndTurnIntent("gorgon"))

    dispatch(SelectTurnIntent("ultra"))
    dispatch(UseActionIntent("ultra", "skirmish"))
    dispatch(EndTurnIntent("ultra"))

    dispatch(SelectTurnIntent("ultra"))
    dispatch(UseActionIntent("ultra", "skirmish"))
    r5_end_pending = timeline.dispatch(
        EndTurnIntent("ultra"), ctx, timestamp="2026-01-01T00:03:20+00:00"
    )
    tick = 200
    assert RoundEndedEvent(round_number=5) in r5_end_pending.events

    # ON_ROUND_END tie prompt (ctrl_round_end_pulse vs r5_round_end_surge) is pending!
    s = timeline.current_state
    assert s.phase == CombatPhase.ROUND_END
    assert s.round_number == 5
    assert s.pending_prompt is not None
    assert s.pending_prompt.kind == PromptKind.ORDER
    assert s.pending_prompt.gm_only is True
    assert {opt.choice_id for opt in s.pending_prompt.options} == {
        "ctrl_round_end_pulse",
        "r5_round_end_surge",
    }

    # GMOverrideOp.FORCE_END_TURN clears the pending ON_ROUND_END prompt and
    # cleanly advances into Round 6 (never stuck in ROUND_END).
    force_entry = timeline.dispatch(
        GMOverrideIntent(
            operation=GMOverrideOp.FORCE_END_TURN,
            note="advance_from_r5_round_end",
        ),
        ctx,
        timestamp="2026-01-01T00:03:21+00:00",
    )
    tick = 201
    assert RoundStartedEvent(round_number=6, starting_team=1) in force_entry.events
    assert (
        GMOverrideEvent(
            operation=GMOverrideOp.FORCE_END_TURN,
            note="advance_from_r5_round_end",
        )
        in force_entry.events
    )
    s = timeline.current_state
    assert s.phase == CombatPhase.AWAITING_TURN
    assert s.round_number == 6
    assert s.next_team == 1
    assert s.pending_prompt is None
    assert s.resolution_stack == ()

    # ==================================================================
    # ROUND 6: Goblin Detaches + Remaining Turns + Clean Combat End
    # ==================================================================

    # ------------------------------------------------------------------
    # ROUND 6, TURN 1 (Team 1): striker (+ goblin detaches & moves freely)
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("striker"))
    assert timeline.current_state.active_turn is not None
    assert timeline.current_state.active_turn.actor_ids == ("striker", "goblin")

    detach_entry = timeline.dispatch(
        UseActionIntent("goblin", "detach"),
        ctx,
        timestamp="2026-01-01T00:03:25+00:00",
    )
    tick = 205
    assert any(
        isinstance(e, EffectExpiredEvent)
        and e.entity_id == "goblin"
        and e.effect_id == "symbiosis"
        for e in detach_entry.events
    )
    s = timeline.current_state
    assert not _has_effect(s, "goblin", "symbiosis")
    assert has_independent_turn(s.entities["goblin"])
    assert derive_turn_budget(s, "goblin", ctx).can_move is True

    # Goblin can now move independently, and striker's move no longer drags goblin
    dispatch(MoveIntent("goblin", ((2, 4),)))
    assert timeline.current_state.entities["goblin"].position == (2, 4)
    assert timeline.current_state.entities["striker"].position == (2, 3)

    dispatch(MoveIntent("striker", ((3, 3),)))
    assert timeline.current_state.entities["striker"].position == (3, 3)
    assert timeline.current_state.entities["goblin"].position == (2, 4)
    dispatch(EndTurnIntent("striker"))

    # ------------------------------------------------------------------
    # ROUND 6, TURNS 2-7: ultra #1, amber, sniper (unstunned), gorgon,
    # controller, ultra #2 -> should_end_combat ends combat at Round 6!
    # ------------------------------------------------------------------
    dispatch(SelectTurnIntent("ultra"))
    dispatch(UseActionIntent("ultra", "skirmish"))
    dispatch(EndTurnIntent("ultra"))

    dispatch(SelectTurnIntent("amber"))
    dispatch(UseActionIntent("amber", "skirmish"))
    dispatch(EndTurnIntent("amber"))

    dispatch(SelectTurnIntent("sniper"))
    dispatch(UseActionIntent("sniper", "skirmish"))
    dispatch(EndTurnIntent("sniper"))

    dispatch(SelectTurnIntent("gorgon"))
    dispatch(UseActionIntent("gorgon", "skirmish"))
    dispatch(EndTurnIntent("gorgon"))

    dispatch(SelectTurnIntent("controller"))
    dispatch(UseActionIntent("controller", "skirmish"))
    dispatch(EndTurnIntent("controller"))

    dispatch(SelectTurnIntent("ultra"))
    assert timeline.current_state.activations_remaining["ultra"] == 0
    dispatch(UseActionIntent("ultra", "skirmish"))
    r6_end_entry = timeline.dispatch(
        EndTurnIntent("ultra"), ctx, timestamp="2026-01-01T00:04:00+00:00"
    )

    assert RoundEndedEvent(round_number=6) in r6_end_entry.events
    assert (
        CombatEndedEvent(
            combat_id="six_round_sitrep", reason="sitrep_complete_round_6"
        )
        in r6_end_entry.events
    )

    final_state = timeline.current_state
    assert final_state.phase == CombatPhase.ENDED
    assert final_state.round_number == 6
    assert final_state.active_turn is None
    assert final_state.paused_turns == ()
    assert final_state.pending_prompt is None
    assert final_state.resolution_stack == ()

    # ==================================================================
    # FULL TIMELINE INTEGRITY & EXACT MILESTONE TRACE ASSERTIONS
    # ==================================================================
    entries = timeline.entries
    assert entries[0].seq == 0
    assert entries[0].intent is None
    assert entries[0].snapshot.phase == CombatPhase.INIT

    for idx, entry in enumerate(entries):
        assert entry.seq == idx
        if idx > 0:
            assert entry.timestamp >= entries[idx - 1].timestamp
            if entry.reverted_to_seq is None:
                assert (
                    entry.snapshot.round_number >= entries[idx - 1].snapshot.round_number
                )

    rewind_entries = [e for e in entries if e.reverted_to_seq is not None]
    assert len(rewind_entries) == 1
    assert rewind_entries[0].reverted_to_seq == rewind_target_seq

    expected_trace = [
        # Round 1
        "r1:symbiosis:goblin->striker",
        "r1:skirmish:controller",
        "r1:puppet_move:gorgon->turret_drone_1",
        "r1:skirmish:ultra",
        "r1:turret_attack:gorgon->ultra",
        "r1:mimic_mesh:gorgon->ultra",
        "r1:brace:striker<-ultra",
        "r1:overwatch:ultra->striker",
        "r1:overwatch:sniper->striker",
        "r1:skirmish:sniper",
        "r1:turret_attack:gorgon->sniper",
        "r1:skirmish:amber",
        "r1:skirmish:ultra",
        "r1:trigger:ctrl_round_end_pulse",
        # Round 2
        "r2:trigger:ctrl_turn_start_hazard",
        "r2:invade:goblin",
        "r2:skirmish:striker",
        "r2:trigger:ctrl_mine@(2, 2):goblin@(2, 2)",
        "r2:skirmish:controller",
        "r2:trigger:ctrl_r2_jammer",
        "r2:stun_strike_rx:ultra->amber",
        "r2:trigger:amber_r2_self_trigger",
        "r2:skirmish:amber",
        "r2:skirmish:sniper",
        "r2:skirmish:gorgon",
        "r2:skirmish:ultra",
        "r2:turret_attack:gorgon->ultra",
        "r2:skirmish:ultra",
        "r2:trigger:ctrl_round_end_pulse",
        # Round 3
        "r3:convergence_point:pause_now:gorgon",
        "r3:skirmish:gorgon",
        "r3:skirmish:amber",
        "r3:skirmish:controller",
        "r3:prepare:striker",
        "r3:prepared_shot:striker->ultra",
        "r3:skirmish:sniper",
        "r3:skirmish:ultra",
        "r3:trigger:ctrl_round_end_pulse",
        # Round 4
        "r4:convergence_point:after_turn:striker",
        "r4:skirmish:amber",
        "r4:skirmish:striker",
        "r4:atlas_counter:gorgon->sniper",
        "r4:trigger:r4_sniper_turn_end_check",
        "r4:skirmish:gorgon",
        "r4:atlas_counter:gorgon->ultra",
        "r4:skirmish:ultra",
        "r4:mimic_mesh:gorgon->ultra",
        "r4:skirmish:controller",
        "r4:mimic_mesh:gorgon->controller",
        "r4:mimic_mesh:gorgon->ultra",
        "r4:trigger:ctrl_round_end_pulse",
        # Round 5
        "r5:choice_strike_prompt:striker",
        "r5:choice_strike_cb:decline",
        "r5:skirmish:striker",
        "r5:skirmish:striker",
        "r5:skirmish:amber",
        "r5:skirmish:controller",
        "r5:skirmish:gorgon",
        "r5:skirmish:ultra",
        "r5:skirmish:ultra",
        # Round 6
        "r6:detach:goblin",
        "r6:skirmish:ultra",
        "r6:skirmish:amber",
        "r6:skirmish:sniper",
        "r6:skirmish:gorgon",
        "r6:skirmish:controller",
        "r6:skirmish:ultra",
        "r6:trigger:ctrl_round_end_pulse",
    ]
    assert trace == expected_trace
