from __future__ import annotations

from backend.engine import (
    ActionGrant,
    ActiveEffect,
    CombatEntity,
    EntityId,
    EntityKind,
    EntityResources,
    EntityStats,
    EntitySubtype,
    MountSlot,
    ReactionGrant,
    SystemProfile,
    Tag,
    TeamId,
    WeaponProfile,
)


def make_stats(
    *,
    size: float = 1,
    hp_max: int = 10,
    armor: int = 0,
    evasion: int = 8,
    edef: int = 8,
    speed: int = 4,
    sensor_range: int = 10,
    tech_attack: int = 0,
    save_target: int = 10,
    heat_cap: int = 6,
    structure_max: int = 4,
    stress_max: int = 4,
    repairs_max: int = 4,
    hull: int = 0,
    agility: int = 0,
    systems: int = 0,
    engineering: int = 0,
    grit: int = 0,
) -> EntityStats:
    return EntityStats(
        size=size,
        hp_max=hp_max,
        armor=armor,
        evasion=evasion,
        edef=edef,
        speed=speed,
        sensor_range=sensor_range,
        tech_attack=tech_attack,
        save_target=save_target,
        heat_cap=heat_cap,
        structure_max=structure_max,
        stress_max=stress_max,
        repairs_max=repairs_max,
        hull=hull,
        agility=agility,
        systems=systems,
        engineering=engineering,
        grit=grit,
    )


def make_entity(
    entity_id: EntityId,
    *,
    name: str | None = None,
    team: TeamId | None = 1,
    kind: EntityKind = EntityKind.CHARACTER,
    subtype: EntitySubtype = EntitySubtype.MECH,
    base_stats: EntityStats | None = None,
    resources: EntityResources | None = None,
    activations_per_round: int = 1,
    position: tuple[int, int] | None = None,
    destroyed: bool = False,
    flags: frozenset[str] = frozenset(),
    tags: tuple[Tag, ...] = (),
    mounts: tuple[MountSlot, ...] = (),
    weapons: tuple[WeaponProfile, ...] = (),
    systems: tuple[SystemProfile, ...] = (),
    granted_actions: tuple[ActionGrant, ...] = (),
    granted_reactions: tuple[ReactionGrant, ...] = (),
    active_effects: tuple[ActiveEffect, ...] = (),
    owner_id: EntityId | None = None,
) -> CombatEntity:
    stats = base_stats if base_stats is not None else make_stats()
    res = (
        resources
        if resources is not None
        else EntityResources.from_stats(stats, core_power=1)
    )
    return CombatEntity(
        id=entity_id,
        name=name if name is not None else entity_id,
        team=team,
        base_stats=stats,
        resources=res,
        kind=kind,
        subtype=subtype,
        activations_per_round=activations_per_round,
        position=position,
        destroyed=destroyed,
        flags=flags,
        tags=tags,
        mounts=mounts,
        weapons=weapons,
        systems=systems,
        granted_actions=granted_actions,
        granted_reactions=granted_reactions,
        active_effects=active_effects,
        owner_id=owner_id,
    )
