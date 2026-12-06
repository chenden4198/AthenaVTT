from __future__ import annotations

from dataclasses import replace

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
    freeze_map,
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
        if not entity.destroyed
        and entity.kind == EntityKind.CHARACTER
        and entity.team is not None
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
        eid: entity.activations_per_round
        for eid, entity in state.entities.items()
        if has_independent_turn(entity)
    }
    if starting_team is None:
        active_teams = tuple(
            sorted(
                {
                    state.entities[eid].team
                    for eid in activations
                    if state.entities[eid].team is not None
                }
            )
        )
        starting_team = active_teams[0] if active_teams else None

    return replace(
        state,
        round_number=round_number,
        phase=CombatPhase.AWAITING_TURN,
        next_team=starting_team,
        activations_remaining=freeze_map(activations),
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


def begin_turn(
    state: CombatState,
    actor_ids: tuple[EntityId, ...],
    consume_activation: bool,
    bypass_schedule: bool,
    ctx: EngineContext,
) -> tuple[CombatState, tuple[GameEvent, ...]]:
    if state.phase != CombatPhase.AWAITING_TURN:
        raise EngineError(
            f"Cannot select turn while combat phase is {state.phase}"
        )
    if not actor_ids:
        raise EngineError("SelectTurnIntent requires at least one actor_id")
    if len(set(actor_ids)) != len(actor_ids):
        raise EngineError(
            f"SelectTurnIntent contains duplicate actor_ids: {actor_ids}"
        )

    for aid in actor_ids:
        entity = state.entities.get(aid)
        if entity is None:
            raise EngineError(f"Unknown entity '{aid}'")
        if entity.destroyed:
            raise EngineError(f"Destroyed entity '{aid}' cannot take a turn")
        if entity.kind != EntityKind.CHARACTER:
            raise EngineError(
                f"Non-character entity '{aid}' ({entity.subtype}) cannot take a turn"
            )

    primary_id = actor_ids[0]
    if not bypass_schedule:
        eligible = eligible_next_actors(state, ctx)
        if primary_id not in eligible:
            raise EngineError(
                f"Entity '{primary_id}' is not eligible next actor ({eligible})"
            )

    activations = dict(state.activations_remaining)
    if consume_activation:
        if not bypass_schedule and activations.get(primary_id, 0) <= 0:
            raise EngineError(
                f"Entity '{primary_id}' has no activations remaining"
            )
        for aid in actor_ids:
            rem = activations.get(aid, 0)
            if rem > 0:
                activations[aid] = rem - 1

    turn_counter = state.turn_counter + 1
    turn_id = f"r{state.round_number}_t{turn_counter}"
    actor_set = set(actor_ids)

    events: list[GameEvent] = []
    new_entities: dict[EntityId, CombatEntity] = {}
    for eid, entity in state.entities.items():
        updated = replace(entity, reactions_used_this_turn=0)
        if eid in actor_set:
            updated = replace(updated, reaction_uses_since_last_turn=freeze_map())
            updated, exp_events = _tick_start_of_turn_effects(updated, turn_id)
            events.extend(exp_events)
        new_entities[eid] = updated

    active_turn = ActiveTurn(
        turn_id=turn_id,
        round_number=state.round_number,
        actor_ids=actor_ids,
        phase=TurnPhase.START,
        spent_by_actor=freeze_map({aid: TurnSpent() for aid in actor_ids}),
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
        activations_remaining=freeze_map(activations),
        active_turn=active_turn,
        entities=freeze_map(new_entities),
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
    for aid in turn.actor_ids:
        entity = new_entities.get(aid)
        if entity is None:
            continue
        updated, exp_events = _tick_end_of_turn_effects(entity, turn.turn_id)
        new_entities[aid] = updated
        events.extend(exp_events)

    primary_actor = new_entities[turn.actor_ids[0]]
    last_turn_team = primary_actor.team

    events.append(
        TurnEndedEvent(
            turn_id=turn.turn_id,
            round_number=turn.round_number,
            actor_ids=turn.actor_ids,
        )
    )

    remaining_entities = [
        entity
        for eid, entity in new_entities.items()
        if not entity.destroyed
        and entity.kind == EntityKind.CHARACTER
        and entity.team is not None
        and state.activations_remaining.get(eid, 0) > 0
    ]

    base_next = replace(
        state,
        entities=freeze_map(new_entities),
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


def finish_turn_and_advance(
    state: CombatState,
) -> tuple[CombatState, tuple[GameEvent, ...]]:
    next_state, events = finish_turn(state)
    if next_state.phase == CombatPhase.ROUND_END:
        rolled_state, round_events = advance_to_next_round(next_state)
        return rolled_state, (*events, *round_events)
    return next_state, events
