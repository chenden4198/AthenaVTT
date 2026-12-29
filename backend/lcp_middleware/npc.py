from __future__ import annotations

from collections.abc import Sequence

from backend.engine.models import (
    ActionGrant,
    AttackKind,
    CombatEntity,
    EntityKind,
    EntityResources,
    EntityStats,
    EntitySubtype,
    SystemProfile,
    TeamId,
    WeaponProfile,
    WeaponType,
)
from backend.lcp_middleware.compendium import ContentCompendium
from backend.lcp_middleware.parse import (
    collect_actions,
    dedupe_by,
    map_damage_list,
    map_ranges,
    map_tags,
    parse_weapon_size,
    parse_weapon_type,
    standard_mech_grants,
)
from backend.lcp_middleware.schemas import LcpDamage, LcpNpcFeature


def _tier_stat(values: Sequence[int | float], tier_idx: int, default: int) -> int:
    if not values:
        return default
    raw = values[min(tier_idx, len(values) - 1)]
    return int(raw) if isinstance(raw, (int, float)) else default


def _tier_size(
    values: Sequence[tuple[int | float, ...] | int | float], tier_idx: int
) -> int | float:
    if not values:
        return 1
    item = values[min(tier_idx, len(values) - 1)]
    if isinstance(item, tuple):
        return item[0] if item else 1
    return item


def _npc_weapon_profile(feat: LcpNpcFeature, tier_idx: int) -> WeaponProfile:
    raw_dmg: tuple[LcpDamage, ...] = ()
    if feat.damage:
        if isinstance(feat.damage[0], tuple):
            picked = feat.damage[min(tier_idx, len(feat.damage) - 1)]
            if isinstance(picked, tuple):
                raw_dmg = picked
        else:
            raw_dmg = tuple(d for d in feat.damage if isinstance(d, LcpDamage))

    if len(feat.weapon_type) < 2:
        raise ValueError(
            f"NPC weapon '{feat.id}' missing size/type in weapon_type={feat.weapon_type!r}"
        )
    w_size = parse_weapon_size(feat.weapon_type[0])
    w_type = parse_weapon_type(feat.weapon_type[1])
    range_val, threat, pattern = map_ranges(feat.range)

    return WeaponProfile(
        weapon_id=feat.id,
        name=feat.name,
        size=w_size,
        weapon_type=w_type,
        attack_kind=(
            AttackKind.MELEE if w_type == WeaponType.MELEE else AttackKind.RANGED
        ),
        damage=map_damage_list(raw_dmg, tier_idx=tier_idx),
        range_val=range_val,
        threat=threat,
        pattern=pattern,
        tags=map_tags(feat.tags),
    )


def build_npc_entity(
    class_id: str,
    compendium: ContentCompendium,
    *,
    entity_id: str,
    name: str | None = None,
    team: TeamId | None = 2,
    tier: int = 1,
    extra_feature_ids: Sequence[str] = (),
    template_ids: Sequence[str] = (),
    position: tuple[int, int] | None = None,
) -> CombatEntity:
    """Compile an LCP NPC class + tier + optional templates/features into `CombatEntity`."""
    if tier not in (1, 2, 3):
        raise ValueError(f"NPC tier must be 1, 2, or 3, got {tier}")
    npc_cls = compendium.npc_classes.get(class_id)
    if npc_cls is None:
        raise KeyError(f"Unknown NPC class '{class_id}'")

    tier_idx = tier - 1
    s = npc_cls.stats
    base_stats = EntityStats(
        size=_tier_size(s.size, tier_idx),
        hp_max=_tier_stat(s.hp, tier_idx, 10),
        armor=_tier_stat(s.armor, tier_idx, 0),
        evasion=_tier_stat(s.evasion, tier_idx, 8),
        edef=_tier_stat(s.edef, tier_idx, 8),
        speed=_tier_stat(s.speed, tier_idx, 4),
        sensor_range=_tier_stat(s.sensor, tier_idx, 10),
        tech_attack=_tier_stat(s.systems, tier_idx, 0),
        save_target=_tier_stat(s.save, tier_idx, 10),
        heat_cap=_tier_stat(s.heatcap, tier_idx, 6),
        structure_max=_tier_stat(s.structure, tier_idx, 1),
        stress_max=_tier_stat(s.stress, tier_idx, 1),
        repairs_max=0,
        hull=_tier_stat(s.hull, tier_idx, 0),
        agility=_tier_stat(s.agility, tier_idx, 0),
        systems=_tier_stat(s.systems, tier_idx, 0),
        engineering=_tier_stat(s.engineering, tier_idx, 0),
        grit=0,
    )

    feature_ids: list[str] = [*npc_cls.base_features]
    for tmpl_id in template_ids:
        tmpl = compendium.npc_templates.get(tmpl_id)
        if tmpl is None:
            raise KeyError(f"Unknown NPC template '{tmpl_id}'")
        feature_ids.extend(tmpl.base_features)
    for feat_id in extra_feature_ids:
        if feat_id not in compendium.npc_features:
            raise KeyError(f"Unknown NPC feature '{feat_id}'")
        feature_ids.append(feat_id)

    proactive_grants, reaction_grants = standard_mech_grants(compendium)
    systems: list[SystemProfile] = []
    weapons: list[WeaponProfile] = []

    for feat_id in feature_ids:
        feat = compendium.npc_features.get(feat_id)
        if feat is None:
            continue
        if feat.type.lower() == "weapon":
            weapons.append(_npc_weapon_profile(feat, tier_idx))
            continue

        tags = map_tags(feat.tags)
        feat_actions: list[ActionGrant] = []
        collect_actions(
            feat.actions,
            source_id=feat.id,
            proactive_out=feat_actions,
            reactions_out=reaction_grants,
            tags=tags,
        )
        proactive_grants.extend(feat_actions)
        systems.append(
            SystemProfile(
                system_id=feat.id,
                name=feat.name,
                tags=tags,
                granted_actions=tuple(a.action_id for a in feat_actions),
            )
        )

    return CombatEntity(
        id=entity_id,
        name=name or f"Tier {tier} {npc_cls.name}",
        team=team,
        base_stats=base_stats,
        resources=EntityResources.from_stats(base_stats, core_power=0),
        kind=EntityKind.CHARACTER,
        subtype=EntitySubtype.MECH,
        activations_per_round=_tier_stat(s.activations, tier_idx, 1),
        position=position,
        weapons=tuple(weapons),
        systems=tuple(systems),
        granted_actions=dedupe_by(proactive_grants, lambda g: g.action_id),
        granted_reactions=dedupe_by(reaction_grants, lambda g: g.grant_id),
    )
