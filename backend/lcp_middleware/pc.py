from __future__ import annotations

from collections.abc import Sequence

from backend.engine.dice import ceil_div
from backend.engine.models import (
    ActionGrant,
    AttackKind,
    CombatEntity,
    EntityKind,
    EntityResources,
    EntityStats,
    EntitySubtype,
    MountSlot,
    MountType,
    ReactionGrant,
    StatModifier,
    SystemProfile,
    Tag,
    TeamId,
    WeaponProfile,
    WeaponType,
)
from backend.lcp_middleware.compendium import ContentCompendium
from backend.lcp_middleware.parse import (
    collect_actions,
    dedupe_by,
    limited_uses,
    map_bonuses,
    map_damage_list,
    map_ranges,
    map_tags,
    parse_weapon_size,
    parse_weapon_type,
    slugify,
    standard_mech_grants,
)
from backend.lcp_middleware.schemas import (
    EquippedMountExport,
    EquippedWeaponExport,
    LcpAction,
    LcpCoreBonus,
    LcpFrame,
    LcpMod,
    LcpSystem,
    LcpWeapon,
    MechLoadoutExport,
    PilotExport,
    PilotMechExport,
)

_MOUNT_TYPE_MAP: dict[str, MountType] = {
    "aux": MountType.AUXILIARY,
    "auxiliary": MountType.AUXILIARY,
    "main": MountType.MAIN,
    "heavy": MountType.HEAVY,
    "aux/aux": MountType.AUX_AUX,
    "main/aux": MountType.MAIN_AUX,
    "flex": MountType.FLEXIBLE,
    "flexible": MountType.FLEXIBLE,
    "integrated": MountType.INTEGRATED,
    "superheavy": MountType.HEAVY,
}


def _resolve_remaining_uses(
    tags: Sequence[Tag],
    *,
    limited_bonus: int,
    uses_spent: int = 0,
) -> int | None:
    total = limited_uses(tags, limited_bonus)
    return None if total is None else total - uses_spent


def map_weapon_profile(
    lcp_weapon: LcpWeapon,
    *,
    weapon_id: str | None = None,
    selected_profile: int = 0,
    destroyed: bool = False,
    loaded: bool = True,
    uses_remaining: int | None = None,
    uses_spent: int = 0,
    mod: LcpMod | None = None,
    limited_bonus: int = 0,
) -> WeaponProfile:
    """Convert an `LcpWeapon` (and optional `LcpMod`) into an engine `WeaponProfile`."""
    prof = (
        lcp_weapon.profiles[selected_profile]
        if lcp_weapon.profiles and 0 <= selected_profile < len(lcp_weapon.profiles)
        else None
    )
    raw_type = prof.type if prof is not None and prof.type else lcp_weapon.type
    if not raw_type:
        raise ValueError(f"Weapon '{lcp_weapon.id}' is missing weapon type")
    raw_damage = prof.damage if prof is not None and prof.damage else lcp_weapon.damage
    raw_range = [*(prof.range if prof is not None and prof.range else lcp_weapon.range)]
    raw_tags = [
        *lcp_weapon.tags,
        *(prof.tags if prof is not None else ()),
    ]

    if mod is not None:
        raw_range.extend(mod.added_range)
        raw_tags.extend(mod.added_tags)

    mapped_tags = map_tags(raw_tags)
    range_val, threat, pattern = map_ranges(raw_range)
    weapon_type = parse_weapon_type(raw_type)
    if all(r.type.lower() != "range" for r in raw_range) and weapon_type == WeaponType.MELEE:
        range_val = threat

    attack_kind = (
        AttackKind.MELEE if weapon_type == WeaponType.MELEE else AttackKind.RANGED
    )
    effective_uses = (
        uses_remaining
        if uses_remaining is not None
        else _resolve_remaining_uses(
            mapped_tags,
            limited_bonus=limited_bonus,
            uses_spent=uses_spent,
        )
    )

    return WeaponProfile(
        weapon_id=weapon_id or lcp_weapon.id,
        name=lcp_weapon.name,
        size=parse_weapon_size(lcp_weapon.mount),
        weapon_type=weapon_type,
        attack_kind=attack_kind,
        damage=map_damage_list(raw_damage),
        range_val=range_val,
        threat=threat,
        pattern=pattern,
        tags=mapped_tags,
        sp_cost=lcp_weapon.sp + (mod.sp if mod is not None else 0),
        destroyed=destroyed,
        loaded=loaded,
        uses_remaining=effective_uses,
    )


def _resolve_frame(
    mech: PilotMechExport, compendium: ContentCompendium
) -> LcpFrame:
    frame = compendium.frames.get(mech.frame)
    if frame is not None:
        return frame
    if mech.frameData is not None:
        return mech.frameData
    raise KeyError(f"Unknown frame '{mech.frame}' and no embedded frameData in export")


def _resolve_weapon(
    equipped: EquippedWeaponExport, compendium: ContentCompendium
) -> LcpWeapon:
    wpn = compendium.weapons.get(equipped.id)
    if wpn is not None:
        return wpn
    if equipped.data is not None:
        return equipped.data
    raise KeyError(f"Unknown weapon '{equipped.id}' and no embedded weapon data")


def _resolve_system(
    system_id: str,
    embedded: LcpSystem | None,
    compendium: ContentCompendium,
) -> LcpSystem:
    sys_def = compendium.systems.get(system_id)
    if sys_def is not None:
        return sys_def
    if embedded is not None:
        return embedded
    raise KeyError(f"Unknown system '{system_id}' and no embedded system data")


def _compute_base_stats(pilot: PilotExport, frame: LcpFrame) -> EntityStats:
    hull, agility, systems_stat, engineering = pilot.mechSkills
    grit = ceil_div(pilot.level, 2) if pilot.level > 0 else 0
    return EntityStats(
        size=frame.stats.size,
        hp_max=frame.stats.hp + grit + 2 * hull,
        armor=frame.stats.armor,
        evasion=frame.stats.evasion + agility,
        edef=frame.stats.edef + systems_stat,
        speed=frame.stats.speed + (agility // 2),
        sensor_range=frame.stats.sensor_range,
        tech_attack=frame.stats.tech_attack + systems_stat,
        save_target=frame.stats.save + grit,
        heat_cap=frame.stats.heatcap + engineering,
        structure_max=frame.stats.structure,
        stress_max=frame.stats.stress,
        repairs_max=frame.stats.repcap + (hull // 2),
        hull=hull,
        agility=agility,
        systems=systems_stat,
        engineering=engineering,
        grit=grit,
    )


def _resolve_core_bonuses(
    pilot: PilotExport, compendium: ContentCompendium, engineering: int
) -> tuple[list[LcpCoreBonus], int]:
    core_bonuses: list[LcpCoreBonus] = []
    limited_bonus = engineering // 2
    for cb_ref in pilot.core_bonuses:
        if isinstance(cb_ref, str):
            cb = compendium.core_bonuses.get(cb_ref)
            if cb is not None:
                core_bonuses.append(cb)
        else:
            cb = compendium.core_bonuses.get(cb_ref.id)
            core_bonuses.append(
                cb
                if cb is not None
                else LcpCoreBonus(
                    id=cb_ref.id,
                    name=cb_ref.name or cb_ref.id,
                    actions=cb_ref.actions,
                    bonuses=cb_ref.bonuses,
                )
            )
    for cb in core_bonuses:
        for b in cb.bonuses:
            if b.id == "limited_bonus" and isinstance(b.val, int):
                limited_bonus += b.val
    return core_bonuses, limited_bonus


def _collect_frame_and_talent_grants(
    pilot: PilotExport,
    frame: LcpFrame,
    compendium: ContentCompendium,
    proactive_grants: list[ActionGrant],
    reaction_grants: list[ReactionGrant],
) -> tuple[StatModifier, ...]:
    frame_modifiers: list[StatModifier] = []
    for trait in frame.traits:
        collect_actions(
            trait.actions,
            source_id=f"{frame.id}:{slugify(trait.name)}",
            proactive_out=proactive_grants,
            reactions_out=reaction_grants,
        )
        frame_modifiers.extend(map_bonuses(trait.bonuses, frame.id))

    if frame.core_system is not None:
        cs = frame.core_system
        cs_source = f"{frame.id}:core_system"
        if cs.activation:
            core_act = LcpAction(
                id=cs_source,
                name=cs.active_name or cs.name,
                activation=cs.activation,
            )
            collect_actions(
                (core_act,),
                source_id=cs_source,
                proactive_out=proactive_grants,
                reactions_out=reaction_grants,
            )
        collect_actions(
            cs.passive_actions,
            source_id=cs_source,
            proactive_out=proactive_grants,
            reactions_out=reaction_grants,
        )
        frame_modifiers.extend(map_bonuses(cs.passive_bonuses, cs_source))

    for talent_entry in pilot.talents:
        talent_def = compendium.talents.get(talent_entry.id) or talent_entry.data
        if talent_def is None:
            continue
        for rank_idx, rank in enumerate(talent_def.ranks[: talent_entry.rank], start=1):
            collect_actions(
                rank.actions,
                source_id=f"{talent_def.id}_r{rank_idx}",
                proactive_out=proactive_grants,
                reactions_out=reaction_grants,
            )

    return tuple(frame_modifiers)


def _build_mounts_and_weapons(
    loadout: MechLoadoutExport,
    compendium: ContentCompendium,
    *,
    limited_bonus: int,
    proactive_grants: list[ActionGrant],
    reaction_grants: list[ReactionGrant],
) -> tuple[tuple[MountSlot, ...], tuple[WeaponProfile, ...]]:
    mount_exports: list[EquippedMountExport] = [
        *loadout.mounts,
        *loadout.integratedMounts,
    ]
    for optional_mount in (
        loadout.improved_armament,
        loadout.integratedWeapon,
        loadout.superheavy_mounting,
    ):
        if optional_mount is not None and any(
            s.weapon is not None for s in (*optional_mount.slots, *optional_mount.extra)
        ):
            mount_exports.append(optional_mount)

    mounts: list[MountSlot] = []
    weapons: list[WeaponProfile] = []
    for m_idx, mount_exp in enumerate(mount_exports):
        mount_weapon_ids: list[str] = []
        for s_idx, slot in enumerate((*mount_exp.slots, *mount_exp.extra)):
            if slot.weapon is None:
                continue
            wpn_def = _resolve_weapon(slot.weapon, compendium)
            mod_exp = slot.weapon.mod or slot.mod
            mod_def = compendium.mods.get(mod_exp.id) if mod_exp is not None else None
            instance_wpn_id = f"{wpn_def.id}#m{m_idx}s{s_idx}"
            wpn_profile = map_weapon_profile(
                wpn_def,
                weapon_id=instance_wpn_id,
                selected_profile=slot.weapon.selectedProfile,
                destroyed=slot.weapon.destroyed,
                loaded=slot.weapon.loaded,
                uses_spent=slot.weapon.currentUses,
                mod=mod_def,
                limited_bonus=limited_bonus,
            )
            weapons.append(wpn_profile)
            mount_weapon_ids.append(instance_wpn_id)
            if not slot.weapon.destroyed:
                collect_actions(
                    wpn_def.actions,
                    source_id=instance_wpn_id,
                    proactive_out=proactive_grants,
                    reactions_out=reaction_grants,
                    uses_remaining=wpn_profile.uses_remaining,
                )
        mounts.append(
            MountSlot(
                mount_id=f"mount_{m_idx}",
                slot_type=_MOUNT_TYPE_MAP.get(mount_exp.mount_type.lower(), MountType.MAIN),
                weapon_ids=tuple(mount_weapon_ids),
            )
        )

    return tuple(mounts), tuple(weapons)


def _build_systems(
    loadout: MechLoadoutExport,
    frame: LcpFrame,
    frame_modifiers: tuple[StatModifier, ...],
    core_bonuses: Sequence[LcpCoreBonus],
    compendium: ContentCompendium,
    *,
    limited_bonus: int,
    proactive_grants: list[ActionGrant],
    reaction_grants: list[ReactionGrant],
) -> tuple[SystemProfile, ...]:
    systems: list[SystemProfile] = []
    if frame_modifiers:
        systems.append(
            SystemProfile(
                system_id=f"{frame.id}:chassis",
                name=f"{frame.name} Frame",
                stat_modifiers=frame_modifiers,
            )
        )

    for cb in core_bonuses:
        cb_mods = map_bonuses(cb.bonuses, cb.id)
        cb_actions: list[ActionGrant] = []
        collect_actions(
            cb.actions,
            source_id=cb.id,
            proactive_out=cb_actions,
            reactions_out=reaction_grants,
        )
        proactive_grants.extend(cb_actions)
        systems.append(
            SystemProfile(
                system_id=cb.id,
                name=cb.name,
                granted_actions=tuple(a.action_id for a in cb_actions),
                stat_modifiers=cb_mods,
            )
        )

    for sys_exp in (*loadout.systems, *loadout.integratedSystems):
        sys_def = _resolve_system(sys_exp.id, sys_exp.data, compendium)
        sys_tags = map_tags(sys_def.tags)
        uses_rem = _resolve_remaining_uses(
            sys_tags,
            limited_bonus=limited_bonus,
            uses_spent=sys_exp.currentUses,
        )
        sys_actions: list[ActionGrant] = []
        if not sys_exp.destroyed:
            collect_actions(
                sys_def.actions,
                source_id=sys_def.id,
                proactive_out=sys_actions,
                reactions_out=reaction_grants,
                tags=sys_tags,
                uses_remaining=uses_rem,
            )
            proactive_grants.extend(sys_actions)
        systems.append(
            SystemProfile(
                system_id=sys_def.id,
                name=sys_def.name,
                sp_cost=sys_def.sp,
                tags=sys_tags,
                destroyed=sys_exp.destroyed,
                uses_remaining=uses_rem,
                granted_actions=tuple(a.action_id for a in sys_actions),
                stat_modifiers=map_bonuses(sys_def.bonuses, sys_def.id),
            )
        )

    return tuple(systems)


def build_mech_entity(
    pilot: PilotExport,
    compendium: ContentCompendium,
    *,
    entity_id: str | None = None,
    team: TeamId | None = 1,
    mech_index: int | None = None,
    position: tuple[int, int] | None = None,
) -> CombatEntity:
    """Compile a COMP/CON pilot + mech loadout into an engine `CombatEntity`."""
    if not pilot.mechs:
        raise ValueError(f"Pilot '{pilot.callsign}' has no mechs")

    idx = pilot.active_index if mech_index is None else mech_index
    if idx < 0 or idx >= len(pilot.mechs):
        idx = 0
    mech = pilot.mechs[idx]
    frame = _resolve_frame(mech, compendium)

    base_stats = _compute_base_stats(pilot, frame)
    core_bonuses, limited_bonus = _resolve_core_bonuses(
        pilot, compendium, base_stats.engineering
    )
    proactive_grants, reaction_grants = standard_mech_grants(compendium)

    frame_modifiers = _collect_frame_and_talent_grants(
        pilot, frame, compendium, proactive_grants, reaction_grants
    )
    loadout = (
        mech.loadouts[mech.active_loadout_index]
        if mech.loadouts and 0 <= mech.active_loadout_index < len(mech.loadouts)
        else MechLoadoutExport()
    )
    mounts, weapons = _build_mounts_and_weapons(
        loadout,
        compendium,
        limited_bonus=limited_bonus,
        proactive_grants=proactive_grants,
        reaction_grants=reaction_grants,
    )
    systems = _build_systems(
        loadout,
        frame,
        frame_modifiers,
        core_bonuses,
        compendium,
        limited_bonus=limited_bonus,
        proactive_grants=proactive_grants,
        reaction_grants=reaction_grants,
    )
    resources = EntityResources.from_stats(
        base_stats, core_power=1 if mech.corePower else 0
    )

    return CombatEntity(
        id=entity_id or mech.id,
        name=f"{pilot.callsign} // {mech.name}",
        team=team,
        base_stats=base_stats,
        resources=resources,
        kind=EntityKind.CHARACTER,
        subtype=EntitySubtype.MECH,
        position=position,
        destroyed=mech.destroyed or mech.isDead or mech.reactorDestroyed,
        mounts=mounts,
        weapons=weapons,
        systems=systems,
        granted_actions=dedupe_by(proactive_grants, lambda g: g.action_id),
        granted_reactions=dedupe_by(reaction_grants, lambda g: g.grant_id),
    )
