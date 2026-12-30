from __future__ import annotations

from dataclasses import replace

from frozendict import frozendict

from backend.engine.intents import (
    EffectExpiredEvent,
    EngineError,
    GameEvent,
    RoundEndedEvent,
    RoundStartedEvent,
    TurnEndedEvent,
    TurnStartedEvent,
)
from backend.engine.models import (
    ActiveEffect,
    ActiveTurn,
    CombatEntity,
    CombatPhase,
    CombatState,
    DurationKind,
    EntityId,
    EntityKind,
    EntitySubtype,
    TeamId,
    TurnPhase,
    TurnSpent,
)
from backend.engine.registry import EngineContext


def has_independent_turn(entity: CombatEntity) -> bool:
    """Return True if an entity receives its own activations each round."""
    return (
        not entity.destroyed
        and entity.kind == EntityKind.CHARACTER
        and entity.subtype != EntitySubtype.DRONE
        and entity.team is not None
        and entity.activations_per_round > 0
    )


def next_team_in_order(
    current_team: TeamId | None, teams: tuple[TeamId, ...]
) -> TeamId | None:
    """Return the next team ID in ascending cyclic order after current_team."""
    if not teams:
        return None
    ordered = tuple(sorted(set(teams)))
    if current_team is None:
        return ordered[0]
    for team in ordered:
        if team > current_team:
            return team
    return ordered[0]


def eligible_next_actors(
    state: CombatState, ctx: EngineContext
) -> tuple[EntityId, ...]:
    if state.phase != CombatPhase.AWAITING_TURN:
        return ()

    if ctx.hooks.select_next_turn is not None:
        custom = ctx.hooks.select_next_turn(state, ctx)
        if custom is not None:
            return custom

    living_with_acts = [
        entity
        for entity in state.entities.values()
        if has_independent_turn(entity)
        and state.activations_remaining.get(entity.id, 0) > 0
    ]
    if not living_with_acts:
        return ()

    active_teams = tuple(
        sorted({entity.team for entity in living_with_acts if entity.team is not None})
    )
    if state.next_team in active_teams:
        target_team = state.next_team
    else:
        target_team = next_team_in_order(state.next_team, active_teams)

    return tuple(
        entity.id for entity in living_with_acts if entity.team == target_team
    )


def init_round(
    state: CombatState,
    round_number: int,
    starting_team: TeamId | None = None,
) -> CombatState:
    activations = {
        entity_id: entity.activations_per_round
        for entity_id, entity in state.entities.items()
        if has_independent_turn(entity)
    }
    if starting_team is None:
        active_teams = tuple(
            sorted(
                {
                    team
                    for entity_id in activations
                    if (team := state.entities[entity_id].team) is not None
                }
            )
        )
        starting_team = active_teams[0] if active_teams else None

    return replace(
        state,
        round_number=round_number,
        phase=CombatPhase.AWAITING_TURN,
        next_team=starting_team,
        activations_remaining=frozendict(activations),
        active_turn=None,
    )


def _tick_start_of_turn_effects(
    entity: CombatEntity, current_turn_id: str
) -> tuple[CombatEntity, tuple[GameEvent, ...]]:
    kept: list[ActiveEffect] = []
    events: list[GameEvent] = []
    for effect in entity.active_effects:
        dur = effect.duration
        if (
            dur.kind == DurationKind.START_OF_NEXT_TURN
            and dur.applied_on_turn_id != current_turn_id
        ):
            events.append(
                EffectExpiredEvent(
                    entity_id=entity.id,
                    effect_id=effect.effect_id,
                    name=effect.name,
                    reason="start_of_next_turn",
                )
            )
            continue
        if dur.kind == DurationKind.COUNTDOWN and dur.remaining is not None:
            new_rem = max(0, dur.remaining - 1)
            effect = replace(effect, duration=replace(dur, remaining=new_rem))
        kept.append(effect)
    return replace(entity, active_effects=tuple(kept)), tuple(events)


def _tick_end_of_turn_effects(
    entity: CombatEntity, current_turn_id: str
) -> tuple[CombatEntity, tuple[GameEvent, ...]]:
    kept: list[ActiveEffect] = []
    events: list[GameEvent] = []
    for effect in entity.active_effects:
        dur = effect.duration
        expired_reason: str | None = None
        if (
            dur.kind == DurationKind.END_OF_CURRENT_TURN
            and dur.applied_on_turn_id == current_turn_id
        ):
            expired_reason = "end_of_current_turn"
        elif (
            dur.kind == DurationKind.END_OF_NEXT_TURN
            and dur.applied_on_turn_id != current_turn_id
        ):
            expired_reason = "end_of_next_turn"
        elif (
            dur.kind == DurationKind.COUNTDOWN
            and dur.remaining is not None
            and dur.remaining <= 0
        ):
            expired_reason = "countdown"

        if expired_reason is not None:
            events.append(
                EffectExpiredEvent(
                    entity_id=entity.id,
                    effect_id=effect.effect_id,
                    name=effect.name,
                    reason=expired_reason,
                )
            )
            continue
        kept.append(effect)
    return replace(entity, active_effects=tuple(kept)), tuple(events)


def _resolve_co_actors(
    state: CombatState, primary_id: EntityId, ctx: EngineContext
) -> tuple[EntityId, ...]:
    co_actors: list[EntityId] = []
    seen: set[EntityId] = {primary_id}
    for hook in ctx.hooks.resolve_turn_co_actors:
        for co_id in hook(state, primary_id, ctx):
            if co_id in seen:
                continue
            co_entity = state.entities.get(co_id)
            if (
                co_entity is None
                or co_entity.destroyed
                or co_entity.kind != EntityKind.CHARACTER
                or co_entity.subtype == EntitySubtype.DRONE
            ):
                continue
            seen.add(co_id)
            co_actors.append(co_id)
    return tuple(co_actors)


def begin_turn(
    state: CombatState,
    actor_id: EntityId,
    consume_activation: bool,
    bypass_schedule: bool,
    ctx: EngineContext,
) -> tuple[CombatState, tuple[GameEvent, ...]]:
    if state.phase != CombatPhase.AWAITING_TURN:
        raise EngineError(
            f"Cannot select turn while combat phase is {state.phase}"
        )

    entity = state.entities.get(actor_id)
    if entity is None:
        raise EngineError(f"Unknown entity '{actor_id}'")
    if not has_independent_turn(entity):
        raise EngineError(
            f"Entity '{actor_id}' ({entity.subtype}) cannot take an independent turn"
        )

    if not bypass_schedule:
        eligible = eligible_next_actors(state, ctx)
        if actor_id not in eligible:
            raise EngineError(
                f"Entity '{actor_id}' is not eligible next actor ({eligible})"
            )

    activations = dict(state.activations_remaining)
    if consume_activation:
        rem = activations.get(actor_id, 0)
        if rem <= 0:
            raise EngineError(
                f"Entity '{actor_id}' has no activations remaining"
            )
        activations[actor_id] = rem - 1

    co_actors = _resolve_co_actors(state, actor_id, ctx)
    actor_ids = (actor_id, *co_actors)

    turn_counter = state.turn_counter + 1
    turn_id = f"r{state.round_number}_t{turn_counter}"

    events: list[GameEvent] = []
    new_entities = dict(state.entities)
    for entity_id in actor_ids:
        ent = new_entities.get(entity_id)
        if ent is None:
            continue
        reset_reactions = tuple(
            replace(grant, uses_since_last_turn=0)
            for grant in ent.granted_reactions
        )
        updated = replace(ent, granted_reactions=reset_reactions)
        updated, exp_events = _tick_start_of_turn_effects(updated, turn_id)
        events.extend(exp_events)
        new_entities[entity_id] = updated

    active_turn = ActiveTurn(
        turn_id=turn_id,
        round_number=state.round_number,
        actor_ids=actor_ids,
        phase=TurnPhase.START,
        spent_by_actor=frozendict({turn_actor_id: TurnSpent() for turn_actor_id in actor_ids}),
        turn_start_dispatched=False,
    )

    events.append(
        TurnStartedEvent(
            turn_id=turn_id,
            round_number=state.round_number,
            actor_ids=actor_ids,
        )
    )

    next_state = replace(
        state,
        phase=CombatPhase.IN_TURN,
        turn_counter=turn_counter,
        activations_remaining=frozendict(activations),
        active_turn=active_turn,
        entities=frozendict(new_entities),
    )
    return next_state, tuple(events)


def finish_turn(
    state: CombatState,
) -> tuple[CombatState, tuple[GameEvent, ...]]:
    turn = state.active_turn
    if turn is None:
        raise RuntimeError("No active turn to end")

    events: list[GameEvent] = []
    new_entities = dict(state.entities)
    for actor_id in turn.actor_ids:
        entity = new_entities.get(actor_id)
        if entity is None:
            continue
        updated, exp_events = _tick_end_of_turn_effects(entity, turn.turn_id)
        new_entities[actor_id] = updated
        events.extend(exp_events)

    events.append(
        TurnEndedEvent(
            turn_id=turn.turn_id,
            round_number=turn.round_number,
            actor_ids=turn.actor_ids,
        )
    )

    if state.paused_turns:
        resumed = state.paused_turns[-1]
        return (
            replace(
                state,
                entities=frozendict(new_entities),
                active_turn=resumed.turn,
                paused_turns=state.paused_turns[:-1],
                resolution_stack=resumed.saved_stack,
                phase=CombatPhase.IN_TURN,
            ),
            tuple(events),
        )

    primary_actor = new_entities[turn.actor_ids[0]]
    last_turn_team = primary_actor.team

    remaining_entities = [
        entity
        for entity_id, entity in new_entities.items()
        if has_independent_turn(entity)
        and state.activations_remaining.get(entity_id, 0) > 0
    ]

    base_next = replace(
        state,
        entities=frozendict(new_entities),
        last_turn_team=last_turn_team,
        active_turn=None,
    )

    if remaining_entities:
        remaining_teams = tuple(
            sorted(
                {e.team for e in remaining_entities if e.team is not None}
            )
        )
        next_team = next_team_in_order(last_turn_team, remaining_teams)
        return (
            replace(
                base_next,
                phase=CombatPhase.AWAITING_TURN,
                next_team=next_team,
            ),
            tuple(events),
        )

    events.append(RoundEndedEvent(round_number=state.round_number))
    return (
        replace(base_next, phase=CombatPhase.ROUND_END),
        tuple(events),
    )


def advance_to_next_round(
    state: CombatState,
) -> tuple[CombatState, tuple[GameEvent, ...]]:
    next_round_teams = tuple(
        sorted(
            {
                entity.team
                for entity in state.entities.values()
                if has_independent_turn(entity) and entity.team is not None
            }
        )
    )
    next_opener = next_team_in_order(state.last_turn_team, next_round_teams)
    next_round_num = state.round_number + 1
    rolled_state = init_round(state, next_round_num, next_opener)
    events: tuple[GameEvent, ...] = (
        RoundStartedEvent(
            round_number=next_round_num, starting_team=next_opener
        ),
    )
    return rolled_state, events
