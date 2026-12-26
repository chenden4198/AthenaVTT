from __future__ import annotations

import random
from collections.abc import Mapping
from dataclasses import replace

import pytest
from frozendict import frozendict

from backend.engine import (
    ActionCost,
    ActionDefinition,
    ActionFrame,
    ActionGrant,
    ActionRegistry,
    ActiveEffect,
    ApplyEffectOp,
    CancelParentFrameOp,
    ChoiceFrame,
    CombatEntity,
    CombatPhase,
    CombatState,
    CombatTimeline,
    DiceRoller,
    Duration,
    DurationKind,
    EndTurnIntent,
    EndTurnOp,
    EngineContext,
    EngineError,
    EngineOp,
    EntityId,
    EntityKind,
    EntitySubtype,
    GMOverrideIntent,
    GMOverrideOp,
    GMRewindIntent,
    HookRegistry,
    Intent,
    InterruptTurnOp,
    ModStage,
    MoveFrame,
    MoveIntent,
    PatchResourcesOp,
    PromptKind,
    PromptOption,
    PushFrameOp,
    ReactionGrant,
    ReactionTakenEvent,
    RemoveEffectOp,
    RespondPromptIntent,
    RoundStartedEvent,
    SelectTurnIntent,
    StartCombatIntent,
    StatModifier,
    TimingWindowFrame,
    TransformStateOp,
    TriggerEntry,
    TriggerHook,
    TriggerTiming,
    TurnBudget,
    TurnPhase,
    TurnSpent,
    UseActionIntent,
    derive_flags,
    derive_legal_actions,
    derive_turn_budget,
    eligible_next_actors,
    has_independent_turn,
)
from tests.engine.helpers import make_entity, make_stats

_NON_TURN_IDS: frozenset[EntityId] = frozenset({"drone_1", "drone_2", "wall"})
_MECH_IDS: tuple[EntityId, ...] = (
    "amber",
    "goblin",
    "striker",
    "gorgon",
    "ultra",
    "sniper",
    "controller",
)
_ALL_ENTITY_IDS: tuple[EntityId, ...] = (*_MECH_IDS, "drone_1", "drone_2", "wall")


def _active_turn_id(state: CombatState) -> str | None:
    return state.active_turn.turn_id if state.active_turn is not None else None


def _stunned_effect(turn_id: str | None) -> ActiveEffect:
    return ActiveEffect(
        effect_id="stunned_eff",
        name="Stunned",
        duration=Duration(DurationKind.END_OF_NEXT_TURN, applied_on_turn_id=turn_id),
        add_flags=frozenset({"stunned"}),
    )


def _slowed_effect(turn_id: str | None) -> ActiveEffect:
    return ActiveEffect(
        effect_id="slowed_eff",
        name="Slowed Speed",
        duration=Duration(DurationKind.END_OF_CURRENT_TURN, applied_on_turn_id=turn_id),
        stat_modifiers=(StatModifier(stat="speed", stage=ModStage.CAP, value=1),),
    )


def _eligible_allies(
    state: CombatState, actor_id: EntityId, *, exclude_active: bool = False
) -> tuple[EntityId, ...]:
    actor = state.entities[actor_id]
    active_ids = (
        frozenset(state.active_turn.actor_ids)
        if exclude_active and state.active_turn is not None
        else frozenset()
    )
    return tuple(
        e.id
        for e in state.entities.values()
        if e.id != actor_id
        and e.team == actor.team
        and has_independent_turn(e)
        and state.activations_remaining.get(e.id, 0) > 0
        and e.id not in active_ids
    )


def _build_fuzz_context(seed: int) -> EngineContext:
    actions = ActionRegistry()
    hooks = HookRegistry()

    # -- Proactive action handlers -----------------------------------------

    def h_skirmish(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        targets = p.get("target_ids", ())
        if isinstance(targets, tuple) and targets:
            tid = targets[0]
            if isinstance(tid, str) and tid in st.entities:
                os_val = (st.entities[tid].resources.overshield + 1) % 5
                return (PatchResourcesOp(tid, frozendict({"overshield": os_val})),)
        return ()

    def h_barrage(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        heat = (st.entities[aid].resources.heat + 1) % 6
        return (PatchResourcesOp(aid, frozendict({"heat": heat})),)

    def h_overcharge(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        eff = ActiveEffect(
            effect_id=f"oc_bonus_{st.next_frame_seq}",
            name="Overcharge Bonus",
            duration=Duration(DurationKind.END_OF_CURRENT_TURN, applied_on_turn_id=_active_turn_id(st)),
            add_flags=frozenset({"overcharge_bonus"}),
        )
        oc = st.entities[aid].resources.overcharge_count + 1
        return (
            PatchResourcesOp(aid, frozendict({"overcharge_count": oc})),
            ApplyEffectOp(aid, eff),
        )

    def h_toggle_symbiosis(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        if "symbiosis_attached" in derive_flags(st, "goblin", ctx):
            return (RemoveEffectOp("goblin", "symbiosis_eff", reason="detach"),)
        eff = ActiveEffect(
            effect_id="symbiosis_eff",
            name="Symbiosis",
            source_entity_id="striker",
            duration=Duration(DurationKind.UNTIL_CLEARED),
            add_flags=frozenset({"symbiosis_attached"}),
        )
        return (ApplyEffectOp("goblin", eff),)

    def h_interrupt_ally(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        allies = _eligible_allies(st, aid, exclude_active=True)
        if not allies:
            return ()
        chosen = allies[(st.turn_counter + st.next_frame_seq) % len(allies)]
        return (InterruptTurnOp(actor_id=chosen, consume_activation=True),)

    def h_set_next_ally(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        allies = _eligible_allies(st, aid)
        if not allies:
            return ()
        chosen = allies[st.next_frame_seq % len(allies)]
        eff = ActiveEffect(
            effect_id="forced_next_eff",
            name="Set Next Ally",
            duration=Duration(DurationKind.UNTIL_CLEARED),
            data=frozendict({"target_id": chosen}),
        )
        return (RemoveEffectOp(aid, "forced_next_eff", reason="replace"), ApplyEffectOp(aid, eff))

    def h_self_end(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        return (EndTurnOp(reason="self_end_action"),)

    def h_choice_action(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        frame_actor: EntityId | None = None if st.next_frame_seq % 4 == 0 else aid
        opts = (
            PromptOption(choice_id="cancel_parent", label="Cancel Parent"),
            PromptOption(choice_id="push_followup", label="Followup Skirmish", actor_id=aid),
            PromptOption(choice_id="noop", label="Do Nothing"),
        )
        return (
            PushFrameOp(
                ChoiceFrame(
                    frame_seq=0,
                    actor_id=frame_actor,
                    title="Fuzz Action Choice",
                    options=opts,
                    callback_hook_id="fuzz_choice_cb",
                    payload=frozendict({"origin_actor": aid}),
                )
            ),
        )

    def h_prepare(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        def _add_prepared(cur: CombatState) -> CombatState:
            ent = cur.entities[aid]
            kept = tuple(g for g in ent.granted_reactions if g.action_id != "prepared_shot")
            grant = ReactionGrant(
                action_id="prepared_shot",
                name="Prepared Shot",
                source_id=f"prep_{cur.next_frame_seq}",
                uses_remaining=1,
                max_uses_per_round=1,
                trigger_timing=TriggerTiming.AFTER_MOVE,
            )
            return replace(
                cur,
                entities=frozendict({**cur.entities, aid: replace(ent, granted_reactions=(*kept, grant))}),
            )

        return (TransformStateOp(_add_prepared),)

    def h_puppet_drone(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        dx, dy = st.entities["drone_1"].position or (0, 1)
        return (
            PushFrameOp(
                MoveFrame(
                    frame_seq=0,
                    actor_id="drone_1",
                    path=(((dx + 1) % 6, dy), ((dx + 2) % 6, dy)),
                    involuntary=True,
                )
            ),
        )

    # -- Reaction handlers -------------------------------------------------

    def h_noop(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        return ()

    def h_prepared_dash(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        x, y = st.entities[aid].position or (0, 0)
        return (PushFrameOp(MoveFrame(frame_seq=0, actor_id=aid, path=(((x + 1) % 7, y),), involuntary=True)),)

    def h_mutate_grants(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        def _mutate(cur: CombatState) -> CombatState:
            gorgon, amber = cur.entities["gorgon"], cur.entities["amber"]
            if any(g.grant_id == "turret_fire:t2" for g in gorgon.granted_reactions):
                g_grants = tuple(g for g in gorgon.granted_reactions if g.grant_id != "turret_fire:t2")
            else:
                g_grants = (*gorgon.granted_reactions, ReactionGrant("turret_fire", "Turret 2", source_id="t2"))
            if any(g.grant_id == "temp_react:dyn" for g in amber.granted_reactions):
                a_grants = tuple(g for g in amber.granted_reactions if g.grant_id != "temp_react:dyn")
            else:
                a_grants = (
                    *amber.granted_reactions,
                    ReactionGrant(
                        "temp_react", "Dynamic Reaction", source_id="dyn",
                        uses_remaining=1, trigger_timing=TriggerTiming.AFTER_ACTION,
                    ),
                )
            return replace(
                cur,
                entities=frozendict({
                    **cur.entities,
                    "gorgon": replace(gorgon, granted_reactions=g_grants),
                    "amber": replace(amber, granted_reactions=a_grants),
                }),
            )

        return (TransformStateOp(_mutate),)

    def h_stun_pulse(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        target = p.get("actor_id")
        if not isinstance(target, str) or target not in st.entities or target == aid:
            return ()
        if "stunned" in derive_flags(st, target, ctx):
            return (RemoveEffectOp(target, "stunned_eff", reason="pulse_clear"),)
        return (ApplyEffectOp(target, _stunned_effect(_active_turn_id(st))),)

    def h_slow_field(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        target = p.get("actor_id")
        if not isinstance(target, str) or target not in st.entities:
            return ()
        return (ApplyEffectOp(target, _slowed_effect(_active_turn_id(st))),)

    def h_cancel_parent(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        return (CancelParentFrameOp(reason="cancel_react"),)

    def h_end_turn_react(
        st: CombatState, aid: EntityId, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        return (EndTurnOp(reason="end_turn_react"),)

    # Pure reaction predicates (deterministic functions of state & payload)
    def not_self(
        st: CombatState, aid: EntityId, p: Mapping[str, object], c: EngineContext
    ) -> bool:
        return p.get("actor_id") != aid

    for defn in (
        ActionDefinition("skirmish", ActionCost.QUICK, h_skirmish),
        ActionDefinition("barrage", ActionCost.FULL, h_barrage),
        ActionDefinition("overcharge", ActionCost.OVERCHARGE, h_overcharge),
        ActionDefinition("toggle_symbiosis", ActionCost.QUICK, h_toggle_symbiosis),
        ActionDefinition(
            "interrupt_ally", ActionCost.PROTOCOL, h_interrupt_ally,
            legality_predicate=lambda st, aid, c: bool(_eligible_allies(st, aid, exclude_active=True)),
        ),
        ActionDefinition(
            "set_next_ally", ActionCost.PROTOCOL, h_set_next_ally,
            legality_predicate=lambda st, aid, c: bool(_eligible_allies(st, aid)),
        ),
        ActionDefinition("self_end_action", ActionCost.QUICK, h_self_end),
        ActionDefinition("choice_action", ActionCost.QUICK, h_choice_action),
        ActionDefinition("prepare", ActionCost.QUICK, h_prepare),
        ActionDefinition("puppet_drone", ActionCost.QUICK, h_puppet_drone),
        ActionDefinition(
            "turret_fire", ActionCost.REACTION, h_noop,
            reaction_timing=TriggerTiming.AFTER_ACTION,
            reaction_predicate=lambda st, aid, p, c: p.get("actor_id") != aid and not bool(p.get("cancelled", False)),
        ),
        ActionDefinition(
            "overwatch_unlimited", ActionCost.REACTION, h_noop,
            reaction_timing=TriggerTiming.ON_STEP_ENTER, reaction_predicate=not_self,
        ),
        ActionDefinition(
            "brace_charges", ActionCost.REACTION, h_noop,
            reaction_timing=TriggerTiming.BEFORE_ACTION,
            reaction_predicate=lambda st, aid, p, c: (
                p.get("actor_id") != aid and p.get("action_id") in ("skirmish", "barrage", "interrupt_ally")
            ),
        ),
        ActionDefinition(
            "prepared_shot", ActionCost.REACTION, h_prepared_dash,
            reaction_timing=TriggerTiming.AFTER_MOVE, reaction_predicate=not_self,
        ),
        ActionDefinition(
            "mutate_grants_react", ActionCost.REACTION, h_mutate_grants,
            reaction_timing=TriggerTiming.BEFORE_ACTION,
            reaction_predicate=lambda st, aid, p, c: (
                p.get("actor_id") != aid and p.get("action_id") in ("skirmish", "choice_action", "interrupt_ally")
            ),
        ),
        ActionDefinition(
            "temp_react", ActionCost.REACTION, h_noop,
            reaction_timing=TriggerTiming.AFTER_ACTION, reaction_predicate=not_self,
        ),
        ActionDefinition(
            "stun_pulse_react", ActionCost.REACTION, h_stun_pulse,
            reaction_timing=TriggerTiming.ON_STEP_ENTER,
            reaction_predicate=lambda st, aid, p, c: p.get("actor_id") != aid and p.get("step_index") == 0,
        ),
        ActionDefinition(
            "slow_field_react", ActionCost.REACTION, h_slow_field,
            reaction_timing=TriggerTiming.BEFORE_MOVE_START, reaction_predicate=not_self,
        ),
        ActionDefinition(
            "cancel_react", ActionCost.REACTION, h_cancel_parent,
            reaction_timing=TriggerTiming.BEFORE_ACTION,
            reaction_predicate=lambda st, aid, p, c: (
                p.get("actor_id") != aid and p.get("action_id") in ("barrage", "puppet_drone")
            ),
        ),
        ActionDefinition(
            "end_turn_react", ActionCost.REACTION, h_end_turn_react,
            reaction_timing=TriggerTiming.AFTER_ACTION,
            reaction_predicate=lambda st, aid, p, c: (
                st.active_turn is not None
                and p.get("actor_id") != aid
                and p.get("action_id") in ("barrage", "overcharge")
            ),
        ),
    ):
        actions.register(defn)

    # -- Choice callback & state hooks -------------------------------------

    def fuzz_choice_cb(
        st: CombatState, opt: PromptOption, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        if opt.choice_id == "cancel_parent":
            return (CancelParentFrameOp(reason="choice_cancel"),)
        if opt.choice_id == "push_followup":
            actor = opt.actor_id or (st.active_turn.actor_ids[0] if st.active_turn else None)
            if actor is None:
                return ()
            return (PushFrameOp(ActionFrame(0, actor, "skirmish", ActionCost.FREE)),)
        return ()

    hooks.register_choice_callback("fuzz_choice_cb", fuzz_choice_cb)

    def budget_mod(
        st: CombatState, eid: EntityId, budget: TurnBudget, ctx: EngineContext
    ) -> TurnBudget:
        flags = derive_flags(st, eid, ctx)
        if "stunned" in flags:
            return replace(
                budget, quick_actions=0, full_actions=0, standard_moves=0, move_spaces=0,
                overcharges_per_turn=0, reactions_per_turn=0,
                blocked_costs=frozenset(ActionCost), can_move=False,
            )
        if eid == "gorgon":
            budget = replace(budget, reactions_per_turn=2)
        if eid == "goblin" and "symbiosis_attached" in flags:
            budget = replace(budget, can_move=False, standard_moves=0, move_spaces=0, quick_actions=1, full_actions=0)
        if "overcharge_bonus" in flags:
            budget = replace(budget, quick_actions=budget.quick_actions + 1)
        return budget

    hooks.register_budget_modifier(budget_mod)
    hooks.register_turn_co_actor_hook(
        lambda st, pid, c: ("goblin",) if pid == "striker" and "symbiosis_attached" in derive_flags(st, "goblin", c) else ()
    )
    hooks.register_linked_mover_hook(
        lambda st, mid, c: ("goblin",) if mid == "striker" and "symbiosis_attached" in derive_flags(st, "goblin", c) else ()
    )

    def select_next_turn(st: CombatState, ctx: EngineContext) -> tuple[EntityId, ...] | None:
        for ent in st.entities.values():
            for eff in ent.active_effects:
                if eff.effect_id == "forced_next_eff":
                    tid = eff.data.get("target_id")
                    if (
                        isinstance(tid, str)
                        and tid in st.entities
                        and has_independent_turn(st.entities[tid])
                        and st.activations_remaining.get(tid, 0) > 0
                    ):
                        return (tid,)
        return None

    hooks.select_next_turn = select_next_turn

    # -- Passive TriggerHooks across all 7 required timings ----------------

    def noop_trig(
        st: CombatState, entry: TriggerEntry, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        return ()

    def clear_forced_next(
        st: CombatState, entry: TriggerEntry, p: Mapping[str, object], ctx: EngineContext
    ) -> tuple[EngineOp, ...]:
        active_ids = p.get("actor_ids", ())
        return tuple(
            RemoveEffectOp(ent.id, "forced_next_eff", reason="consumed")
            for ent in st.entities.values()
            for eff in ent.active_effects
            if eff.effect_id == "forced_next_eff"
            and isinstance(active_ids, tuple)
            and eff.data.get("target_id") in active_ids
        )

    def is_even_x(p: Mapping[str, object]) -> bool:
        pos = p.get("to_pos")
        return isinstance(pos, tuple) and len(pos) == 2 and isinstance(pos[0], int) and pos[0] % 2 == 0

    for hook in (
        TriggerHook("rs_a", TriggerTiming.ON_ROUND_START, lambda st, p, c: st.round_number % 2 == 1, noop_trig, source_entity_id="amber"),
        TriggerHook("rs_b", TriggerTiming.ON_ROUND_START, lambda st, p, c: st.round_number % 2 == 1, noop_trig, source_entity_id="ultra"),
        TriggerHook("re_a", TriggerTiming.ON_ROUND_END, lambda st, p, c: True, noop_trig, source_entity_id="gorgon"),
        TriggerHook("re_b", TriggerTiming.ON_ROUND_END, lambda st, p, c: True, noop_trig, source_entity_id="controller"),
        TriggerHook(
            "ts_clear_next", TriggerTiming.ON_TURN_START,
            lambda st, p, c: any(eff.effect_id == "forced_next_eff" for e in st.entities.values() for eff in e.active_effects),
            clear_forced_next, priority=5, source_entity_id=None,
        ),
        TriggerHook("ts_amber", TriggerTiming.ON_TURN_START, lambda st, p, c: st.turn_counter % 3 == 0, noop_trig, source_entity_id="amber"),
        TriggerHook("ts_ctrl", TriggerTiming.ON_TURN_START, lambda st, p, c: st.turn_counter % 3 == 0, noop_trig, source_entity_id="controller"),
        TriggerHook("ts_striker", TriggerTiming.ON_TURN_START, lambda st, p, c: st.active_turn is not None and "striker" in st.active_turn.actor_ids, noop_trig, source_entity_id="striker"),
        TriggerHook("te_ultra", TriggerTiming.ON_TURN_END, lambda st, p, c: st.turn_counter % 4 == 0, noop_trig, source_entity_id="ultra"),
        TriggerHook("te_goblin", TriggerTiming.ON_TURN_END, lambda st, p, c: st.turn_counter % 4 == 0, noop_trig, source_entity_id="goblin"),
        TriggerHook("ba_amber", TriggerTiming.BEFORE_ACTION, lambda st, p, c: p.get("action_id") == "barrage", noop_trig, source_entity_id="amber"),
        TriggerHook("ba_ctrl", TriggerTiming.BEFORE_ACTION, lambda st, p, c: p.get("action_id") == "barrage", noop_trig, source_entity_id="controller"),
        TriggerHook("step_wall", TriggerTiming.ON_STEP_ENTER, lambda st, p, c: is_even_x(p), noop_trig, source_entity_id="wall"),
        TriggerHook("step_sniper", TriggerTiming.ON_STEP_ENTER, lambda st, p, c: is_even_x(p), noop_trig, source_entity_id="sniper"),
        TriggerHook("am_striker", TriggerTiming.AFTER_MOVE, lambda st, p, c: not bool(p.get("cancelled", False)), noop_trig, source_entity_id="striker"),
        TriggerHook("am_sniper", TriggerTiming.AFTER_MOVE, lambda st, p, c: not bool(p.get("cancelled", False)), noop_trig, source_entity_id="sniper"),
    ):
        hooks.register_trigger(hook)

    return EngineContext(rng=DiceRoller(seed=seed), actions=actions, hooks=hooks)


def _common_actions(*extra: ActionGrant) -> tuple[ActionGrant, ...]:
    return (
        ActionGrant("skirmish", "Skirmish", ActionCost.QUICK),
        ActionGrant("barrage", "Barrage", ActionCost.FULL),
        ActionGrant("overcharge", "Overcharge", ActionCost.OVERCHARGE),
        ActionGrant("choice_action", "Choice Action", ActionCost.QUICK),
        ActionGrant("prepare", "Prepare", ActionCost.QUICK),
        ActionGrant("self_end_action", "Self End", ActionCost.QUICK),
        *extra,
    )


def _build_initial_state(seed: int) -> CombatState:
    stats = make_stats(hp_max=40, speed=4)
    entities: tuple[CombatEntity, ...] = (
        make_entity(
            "amber", team=1, base_stats=stats, position=(0, 0),
            granted_actions=_common_actions(
                ActionGrant("interrupt_ally", "Interrupt Ally", ActionCost.PROTOCOL),
                ActionGrant("set_next_ally", "Set Next Ally", ActionCost.PROTOCOL),
            ),
            granted_reactions=(ReactionGrant("brace_charges", "Brace Charges", uses_remaining=2, max_uses_per_round=None),),
        ),
        make_entity(
            "goblin", team=1, base_stats=stats, position=(1, 0),
            granted_actions=_common_actions(ActionGrant("toggle_symbiosis", "Toggle Symbiosis", ActionCost.QUICK)),
            granted_reactions=(ReactionGrant("stun_pulse_react", "Stun Pulse"),),
        ),
        make_entity(
            "striker", team=1, base_stats=stats, position=(2, 0),
            granted_actions=_common_actions(
                ActionGrant("toggle_symbiosis", "Toggle Symbiosis", ActionCost.QUICK),
                ActionGrant("set_next_ally", "Set Next Ally", ActionCost.PROTOCOL),
            ),
        ),
        make_entity(
            "gorgon", team=1, base_stats=stats, position=(3, 0),
            granted_actions=_common_actions(
                ActionGrant("interrupt_ally", "Interrupt Ally", ActionCost.PROTOCOL),
                ActionGrant("puppet_drone", "Puppet Drone", ActionCost.QUICK),
            ),
            granted_reactions=(
                ReactionGrant("turret_fire", "Turret 1", source_id="t1"),
                ReactionGrant("turret_fire", "Turret 2", source_id="t2"),
                ReactionGrant("mutate_grants_react", "Mutate Grants"),
            ),
        ),
        make_entity("drone_1", team=1, subtype=EntitySubtype.DRONE, owner_id="gorgon", activations_per_round=1, base_stats=stats, position=(0, 1)),
        make_entity("drone_2", team=1, subtype=EntitySubtype.DRONE, owner_id="gorgon", activations_per_round=0, base_stats=stats, position=(1, 1)),
        make_entity(
            "ultra", team=2, activations_per_round=2, base_stats=stats, position=(4, 0),
            granted_actions=_common_actions(
                ActionGrant("interrupt_ally", "Interrupt Ally", ActionCost.PROTOCOL),
                ActionGrant("set_next_ally", "Set Next Ally", ActionCost.PROTOCOL),
            ),
            granted_reactions=(ReactionGrant("overwatch_unlimited", "Unlimited Overwatch", max_uses_per_round=None),),
        ),
        make_entity(
            "sniper", team=2, base_stats=stats, position=(5, 0),
            granted_actions=_common_actions(),
            granted_reactions=(
                ReactionGrant("cancel_react", "Cancel Shot"),
                ReactionGrant("brace_charges", "Sniper Brace", uses_remaining=2, max_uses_per_round=None),
            ),
        ),
        make_entity(
            "controller", team=2, base_stats=stats, position=(6, 0),
            granted_actions=_common_actions(ActionGrant("interrupt_ally", "Interrupt Ally", ActionCost.PROTOCOL)),
            granted_reactions=(
                ReactionGrant("slow_field_react", "Slow Field"),
                ReactionGrant("end_turn_react", "End Turn Jam"),
                ReactionGrant("mutate_grants_react", "Mutate Grants"),
            ),
        ),
        make_entity("wall", team=None, kind=EntityKind.OBJECT, subtype=EntitySubtype.OBJECT, activations_per_round=0, base_stats=stats, position=(3, 3)),
    )
    return CombatState(combat_id=f"fuzz_{seed}", entities=frozendict({e.id: e for e in entities}))


def _assert_invariants(
    timeline: CombatTimeline,
    pre_state: CombatState,
    pre_entries_len: int,
    ctx: EngineContext,
    events: tuple[object, ...],
    *,
    is_rewind: bool = False,
) -> None:
    entries = timeline.entries
    state = timeline.current_state

    # 6. Timeline integrity
    assert len(entries) == pre_entries_len + 1
    assert state is entries[-1].snapshot
    for idx, entry in enumerate(entries):
        assert entry.seq == idx

    # 3. Phase / stack consistency
    if state.pending_prompt is not None:
        assert len(state.resolution_stack) > 0
        top = state.resolution_stack[-1]
        assert isinstance(top, (TimingWindowFrame, ChoiceFrame))
        assert top.frame_seq == state.pending_prompt.frame_seq
    elif state.phase != CombatPhase.ENDED:
        assert state.resolution_stack == ()
        assert state.phase != CombatPhase.ROUND_END

    if state.phase == CombatPhase.IN_TURN:
        assert state.active_turn is not None
        if state.pending_prompt is None:
            assert state.active_turn.phase == TurnPhase.ACTIVE

    if state.phase == CombatPhase.AWAITING_TURN:
        assert state.active_turn is None
        assert state.paused_turns == ()

    # 4. Turn & entity invariants
    for non_turn_id in _NON_TURN_IDS:
        assert state.activations_remaining.get(non_turn_id, 0) == 0
    if state.active_turn is not None:
        assert state.active_turn.actor_ids[0] not in _NON_TURN_IDS
    for act_count in state.activations_remaining.values():
        assert act_count >= 0

    # 5. Reaction economy invariants
    for ent in state.entities.values():
        for grant in ent.granted_reactions:
            assert grant.uses_since_last_turn >= 0
            assert grant.uses_remaining is None or grant.uses_remaining >= 0
            if grant.max_uses_per_round is not None:
                assert grant.uses_since_last_turn <= grant.max_uses_per_round

    if state.active_turn is not None:
        for eid, count in state.active_turn.reactions_used_by_actor.items():
            assert count >= 0
            if (
                not is_rewind
                and pre_state.active_turn is not None
                and pre_state.active_turn.turn_id == state.active_turn.turn_id
            ):
                pre_count = pre_state.active_turn.reactions_used_by_actor.get(eid, 0)
                if count > pre_count:
                    pre_budget = derive_turn_budget(pre_state, eid, ctx)
                    assert pre_count < pre_budget.reactions_per_turn
                    assert count <= pre_budget.reactions_per_turn

    for ev in events:
        if isinstance(ev, ReactionTakenEvent):
            pre_used = (
                pre_state.active_turn.reactions_used_by_actor.get(ev.actor_id, 0)
                if pre_state.active_turn is not None
                else 0
            )
            assert pre_used < derive_turn_budget(pre_state, ev.actor_id, ctx).reactions_per_turn


def _probe_invalid(timeline: CombatTimeline, ctx: EngineContext, rng: random.Random) -> None:
    state = timeline.current_state
    candidates: list[Intent] = [
        GMRewindIntent(target_seq=-1, reason="oob_neg"),
        GMRewindIntent(target_seq=len(timeline.entries), reason="oob_hi"),
    ]

    if state.pending_prompt is not None:
        prompt = state.pending_prompt
        candidates.extend([
            EndTurnIntent(),
            MoveIntent(actor_id="amber", path=((1, 0),)),
            UseActionIntent(actor_id="amber", action_id="skirmish"),
            SelectTurnIntent(actor_id="amber"),
            RespondPromptIntent(prompt_id="wrong_id", choice_id="pass", as_gm=True),
            RespondPromptIntent(prompt_id=prompt.prompt_id, choice_id="bad_choice", as_gm=True),
        ])
        if prompt.gm_only and prompt.options:
            candidates.append(RespondPromptIntent(prompt.prompt_id, prompt.options[0].choice_id, actor_id="amber", as_gm=False))
        for opt in prompt.options:
            if opt.payload.get("entry_kind") == "trigger" and opt.payload.get("is_other_bucket") is True:
                candidates.append(RespondPromptIntent(prompt.prompt_id, opt.choice_id, actor_id="amber", as_gm=False))
            if prompt.kind == PromptKind.REACTION and opt.payload.get("entry_kind") == "reaction" and opt.actor_id is not None:
                wrong_actor = "sniper" if opt.actor_id != "sniper" else "amber"
                candidates.append(RespondPromptIntent(prompt.prompt_id, opt.choice_id, actor_id=wrong_actor, as_gm=False))
        if prompt.kind == PromptKind.REACTION:
            reactors = {o.actor_id for o in prompt.options if o.payload.get("entry_kind") == "reaction"}
            non_reactors = [eid for eid in _MECH_IDS if eid not in reactors]
            if non_reactors:
                candidates.append(RespondPromptIntent(prompt.prompt_id, "pass", actor_id=non_reactors[0], as_gm=False))
        else:
            candidates.append(RespondPromptIntent(prompt.prompt_id, "pass", as_gm=True))
    elif state.phase == CombatPhase.AWAITING_TURN:
        candidates.extend([
            SelectTurnIntent(actor_id="drone_1", bypass_schedule=False),
            SelectTurnIntent(actor_id="drone_2", bypass_schedule=True),
            SelectTurnIntent(actor_id="wall", bypass_schedule=True),
            EndTurnIntent(),
            MoveIntent(actor_id="amber", path=((1, 0),)),
        ])
        zero_act = [eid for eid in _MECH_IDS if state.activations_remaining.get(eid, 0) == 0]
        if zero_act:
            candidates.append(SelectTurnIntent(zero_act[0], consume_activation=True, bypass_schedule=True))
    elif state.phase == CombatPhase.IN_TURN and state.active_turn is not None:
        aid = state.active_turn.actor_ids[0]
        candidates.extend([
            MoveIntent(actor_id=aid, path=()),
            UseActionIntent(actor_id=aid, action_id="turret_fire"),
            UseActionIntent(actor_id=aid, action_id="overwatch_unlimited"),
            UseActionIntent(actor_id=aid, action_id="brace_charges"),
            SelectTurnIntent(actor_id="amber"),
        ])

    probe = rng.choice(candidates)
    pre_entries, pre_state = timeline.entries, timeline.current_state
    with pytest.raises(EngineError):
        timeline.dispatch(probe, ctx)
    assert timeline.entries == pre_entries
    assert timeline.current_state == pre_state


def _pick_prompt_response(state: CombatState, rng: random.Random) -> RespondPromptIntent:
    prompt = state.pending_prompt
    assert prompt is not None
    opt = rng.choice(prompt.options)

    if prompt.gm_only:
        return RespondPromptIntent(prompt.prompt_id, opt.choice_id, as_gm=True)

    if opt.choice_id == "pass":
        reactor_ids = tuple(
            dict.fromkeys(
                o.actor_id for o in prompt.options
                if o.payload.get("entry_kind") == "reaction" and o.actor_id is not None
            )
        )
        if reactor_ids and rng.random() < 0.65:
            return RespondPromptIntent(prompt.prompt_id, "pass", actor_id=rng.choice(reactor_ids), as_gm=False)
        return RespondPromptIntent(prompt.prompt_id, "pass", as_gm=True)

    kind = opt.payload.get("entry_kind")
    if kind == "trigger":
        if opt.payload.get("is_other_bucket") is True or not prompt.allowed_actor_ids:
            return RespondPromptIntent(prompt.prompt_id, opt.choice_id, as_gm=True)
        use_gm = rng.random() < 0.25
        return RespondPromptIntent(
            prompt.prompt_id, opt.choice_id,
            actor_id=None if use_gm else rng.choice(prompt.allowed_actor_ids), as_gm=use_gm,
        )
    if kind == "reaction":
        return RespondPromptIntent(prompt.prompt_id, opt.choice_id, actor_id=opt.actor_id, as_gm=rng.random() < 0.2)

    if prompt.allowed_actor_ids and rng.random() < 0.8:
        return RespondPromptIntent(prompt.prompt_id, opt.choice_id, actor_id=rng.choice(prompt.allowed_actor_ids), as_gm=False)
    return RespondPromptIntent(prompt.prompt_id, opt.choice_id, as_gm=True)


def _pick_turn_intent(state: CombatState, ctx: EngineContext, rng: random.Random) -> Intent:
    assert state.active_turn is not None
    actor_id = rng.choice(state.active_turn.actor_ids)
    legal = derive_legal_actions(state, actor_id, ctx)
    budget = derive_turn_budget(state, actor_id, ctx)
    spent = state.active_turn.spent_by_actor.get(actor_id, TurnSpent())
    rem_move = budget.move_spaces - spent.movement_spent

    choices = ["end_turn"]
    if legal:
        choices.extend(["action", "action", "action"])
    if budget.can_move and budget.standard_moves > 0 and rem_move > 0:
        choices.extend(["move", "move"])
    if rng.random() < 0.15:
        choices.append("involuntary_move")

    pick = rng.choice(choices)
    if pick == "action":
        return UseActionIntent(actor_id, rng.choice(legal).action_id, target_ids=(rng.choice(_ALL_ENTITY_IDS),))
    if pick == "move":
        x, y = state.entities[actor_id].position or (0, 0)
        steps = rng.randint(1, min(rem_move, 3))
        path: list[tuple[int, int]] = []
        for _ in range(steps):
            x, y = (x + rng.choice((-1, 0, 1))) % 7, (y + rng.choice((-1, 0, 1))) % 5
            path.append((x, y))
        return MoveIntent(actor_id, tuple(path))
    if pick == "involuntary_move":
        victim = rng.choice(_ALL_ENTITY_IDS)
        x, y = state.entities[victim].position or (0, 0)
        return MoveIntent(victim, (((x + 1) % 7, y),), involuntary=True)
    return EndTurnIntent(actor_id=actor_id)


def _gm_toggle_stun(state: CombatState, ctx: EngineContext, rng: random.Random) -> GMOverrideIntent:
    target = rng.choice(_MECH_IDS)
    if state.pending_prompt is not None and rng.random() < 0.5:
        prompt_actors = [opt.actor_id for opt in state.pending_prompt.options if opt.actor_id in _MECH_IDS]
        if prompt_actors:
            target = rng.choice(prompt_actors)
    if "stunned" in derive_flags(state, target, ctx):
        return GMOverrideIntent(GMOverrideOp.REMOVE_EFFECT, target, frozendict({"effect_id": "stunned_eff"}), "fuzz_unstun")
    return GMOverrideIntent(GMOverrideOp.ADD_EFFECT, target, frozendict({"effect": _stunned_effect(_active_turn_id(state))}), "fuzz_stun")


@pytest.mark.parametrize("seed", range(25))
def test_engine_randomized_state_machine_fuzz(seed: int) -> None:
    rng = random.Random(seed * 997 + 13)
    ctx = _build_fuzz_context(seed)
    timeline = CombatTimeline.create(_build_initial_state(seed))

    entry = timeline.dispatch(StartCombatIntent(), ctx)
    _assert_invariants(timeline, timeline.entries[0].snapshot, 1, ctx, entry.events)

    steps_budget = 140
    rewinds_left = 3
    consecutive_prompt_steps = 0
    last_prompt_sig: tuple[str, CombatState] | None = None
    stale_prompt_seqs: set[int] = set()
    gm_mutated_during_prompt = False
    rounds_seen = {timeline.current_state.round_number}

    for _ in range(steps_budget):
        state = timeline.current_state
        rounds_seen.add(state.round_number)

        if rng.random() < 0.16:
            _probe_invalid(timeline, ctx, rng)

        if rewinds_left > 0 and len(timeline.entries) > 8 and rng.random() < 0.03:
            lo = max(1, len(timeline.entries) - 25)
            target_seq = rng.randint(lo, len(timeline.entries) - 2)
            pre_state, pre_len = timeline.current_state, len(timeline.entries)
            entry = timeline.dispatch(GMRewindIntent(target_seq=target_seq, reason="fuzz_rewind"), ctx)
            assert entry.reverted_to_seq == target_seq
            assert entry.snapshot == timeline.entries[target_seq].snapshot
            _assert_invariants(timeline, pre_state, pre_len, ctx, entry.events, is_rewind=True)
            rewinds_left -= 1
            consecutive_prompt_steps = 0
            last_prompt_sig = None
            gm_mutated_during_prompt = target_seq in stale_prompt_seqs
            if gm_mutated_during_prompt:
                stale_prompt_seqs.add(entry.seq)
            continue

        pre_state, pre_len = state, len(timeline.entries)
        intent: Intent

        if state.phase == CombatPhase.INIT:
            intent = StartCombatIntent()
        elif state.pending_prompt is not None:
            consecutive_prompt_steps += 1
            assert consecutive_prompt_steps <= 40, f"Seed {seed}: prompt loop exceeded 40 steps"
            sig = (state.pending_prompt.prompt_id, state)
            assert sig != last_prompt_sig, f"Seed {seed}: identical consecutive (prompt_id, state) {sig[0]}"
            last_prompt_sig = sig

            roll = rng.random()
            force_end_thresh = 0.25 if state.phase == CombatPhase.ROUND_END else 0.09
            if roll < 0.05:
                intent = _gm_toggle_stun(state, ctx, rng)
                gm_mutated_during_prompt = True
            elif roll < force_end_thresh:
                intent = GMOverrideIntent(GMOverrideOp.FORCE_END_TURN, note="fuzz_force_end_prompt")
                gm_mutated_during_prompt = False
            else:
                intent = _pick_prompt_response(state, rng)
        else:
            consecutive_prompt_steps = 0
            last_prompt_sig = None
            gm_mutated_during_prompt = False

            if state.phase == CombatPhase.AWAITING_TURN:
                eligible = eligible_next_actors(state, ctx)
                assert eligible, f"Seed {seed}: no eligible actors in AWAITING_TURN"
                intent = SelectTurnIntent(actor_id=rng.choice(eligible))
            elif state.phase == CombatPhase.IN_TURN:
                roll = rng.random()
                if roll < 0.04:
                    intent = _gm_toggle_stun(state, ctx, rng)
                elif roll < 0.07:
                    intent = GMOverrideIntent(GMOverrideOp.FORCE_END_TURN, note="fuzz_force_end_turn")
                else:
                    intent = _pick_turn_intent(state, ctx, rng)
            else:
                raise AssertionError(f"Unexpected phase {state.phase}")

        if isinstance(intent, RespondPromptIntent) and gm_mutated_during_prompt and intent.choice_id != "pass":
            try:
                entry = timeline.dispatch(intent, ctx)
            except EngineError:
                assert timeline.current_state == pre_state
                assert len(timeline.entries) == pre_len
                entry = timeline.dispatch(RespondPromptIntent(intent.prompt_id, "pass", as_gm=True), ctx)
        else:
            entry = timeline.dispatch(intent, ctx)

        if timeline.current_state.pending_prompt is None or (
            pre_state.pending_prompt is not None
            and timeline.current_state.pending_prompt.prompt_id != pre_state.pending_prompt.prompt_id
        ):
            gm_mutated_during_prompt = False
        elif gm_mutated_during_prompt:
            stale_prompt_seqs.add(entry.seq)

        for ev in entry.events:
            if isinstance(ev, RoundStartedEvent):
                rounds_seen.add(ev.round_number)

        _assert_invariants(timeline, pre_state, pre_len, ctx, entry.events)

    assert len(rounds_seen) >= 2, f"Seed {seed}: failed to advance past round 1"
