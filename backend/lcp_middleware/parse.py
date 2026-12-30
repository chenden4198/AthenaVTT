from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence

from backend.engine.models import (
    ActionCost,
    ActionGrant,
    DamageSpec,
    DamageType,
    DiceTerm,
    ModStage,
    PatternKind,
    PatternSpec,
    ReactionGrant,
    StatModifier,
    Tag,
    WeaponSize,
    WeaponType,
)
from backend.lcp_middleware.compendium import ContentCompendium
from backend.lcp_middleware.schemas import (
    LcpAction,
    LcpBonus,
    LcpDamage,
    LcpRange,
    LcpTag,
)

_DICE_TERM_RE = re.compile(r"([+-]?)\s*(?:(\d+)d(\d+)|(\d+))", re.IGNORECASE)

WEAPON_SIZE_MAP: dict[str, WeaponSize] = {
    "aux": WeaponSize.AUXILIARY,
    "auxiliary": WeaponSize.AUXILIARY,
    "main": WeaponSize.MAIN,
    "heavy": WeaponSize.HEAVY,
    "superheavy": WeaponSize.SUPERHEAVY,
    "ship-class": WeaponSize.SUPERHEAVY,
}

WEAPON_TYPE_MAP: dict[str, WeaponType] = {
    "melee": WeaponType.MELEE,
    "rifle": WeaponType.RIFLE,
    "cannon": WeaponType.CANNON,
    "launcher": WeaponType.LAUNCHER,
    "cqb": WeaponType.CQB,
    "nexus": WeaponType.NEXUS,
    # Phase 1 WeaponType has no SPECIAL variant; map special LCP weapon types explicitly.
    "special": WeaponType.CANNON,
    "???": WeaponType.CANNON,
    "spool weapon": WeaponType.CANNON,
}


def parse_weapon_size(raw: str) -> WeaponSize:
    size = WEAPON_SIZE_MAP.get(raw.lower())
    if size is None:
        raise ValueError(f"Unknown weapon size '{raw}'")
    return size


def parse_weapon_type(raw: str) -> WeaponType:
    w_type = WEAPON_TYPE_MAP.get(raw.lower())
    if w_type is None:
        raise ValueError(f"Unknown weapon type '{raw}'")
    return w_type

DAMAGE_TYPE_MAP: dict[str, DamageType] = {
    "kinetic": DamageType.KINETIC,
    "explosive": DamageType.EXPLOSIVE,
    "energy": DamageType.ENERGY,
    "burn": DamageType.BURN,
    "heat": DamageType.HEAT,
    "variable": DamageType.VARIABLE,
}

PATTERN_KIND_MAP: dict[str, PatternKind] = {
    "line": PatternKind.LINE,
    "cone": PatternKind.CONE,
    "blast": PatternKind.BLAST,
    "burst": PatternKind.BURST,
}

ACTION_COST_MAP: dict[str, ActionCost] = {
    "quick": ActionCost.QUICK,
    "quick tech": ActionCost.QUICK,
    "invade": ActionCost.QUICK,
    "full": ActionCost.FULL,
    "full tech": ActionCost.FULL,
    "protocol": ActionCost.PROTOCOL,
    "free": ActionCost.FREE,
    "reaction": ActionCost.REACTION,
}

BONUS_STAT_MAP: dict[str, str] = {
    "hp": "hp_max",
    "armor": "armor",
    "evasion": "evasion",
    "edef": "edef",
    "speed": "speed",
    "sensor_range": "sensor_range",
    "tech_attack": "tech_attack",
    "save": "save_target",
    "heatcap": "heat_cap",
    "size": "size",
    "hull": "hull",
    "agility": "agility",
    "systems": "systems",
    "engineering": "engineering",
}


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")
    return slug or "action"


def parse_damage_expr(expr: int | str) -> tuple[tuple[DiceTerm, ...], int]:
    """Parse expressions like `'1d6+2'`, `'1d6+1d3'`, or `4` into `(dice_terms, flat)`."""
    if isinstance(expr, int):
        return (), expr
    cleaned = expr.strip()
    if not cleaned or cleaned in ("???", "N/A"):
        return (), 0
    if re.fullmatch(r"\d+\s*-\s*\d+", cleaned):
        return (), 0

    dice: list[DiceTerm] = []
    flat = 0
    pos = 0
    compact = re.sub(r"\s+", "", cleaned)
    for match in _DICE_TERM_RE.finditer(compact):
        if match.start() != pos:
            return (), 0
        pos = match.end()
        sign = -1 if match.group(1) == "-" else 1
        if match.group(2) is not None and match.group(3) is not None:
            dice.append(DiceTerm(count=int(match.group(2)), sides=int(match.group(3))))
        elif match.group(4) is not None:
            flat += sign * int(match.group(4))
    if pos != len(compact):
        return (), 0
    return tuple(dice), flat


def parse_int_or_default(val: float | str | None, default: int) -> int:
    if isinstance(val, bool) or val is None:
        return default
    try:
        return int(val)
    except ValueError:
        return default


def map_tags(tags: Iterable[LcpTag]) -> tuple[Tag, ...]:
    mapped: list[Tag] = []
    for tag in tags:
        val: int | str | None
        if isinstance(tag.val, float):
            val = int(tag.val)
        else:
            val = tag.val
        mapped.append(Tag(name=tag.id, value=val))
    return tuple(mapped)


def limited_uses(tags: Sequence[Tag], limited_bonus: int) -> int | None:
    for tag in tags:
        if tag.name == "tg_limited":
            base = parse_int_or_default(tag.value, 0)
            return max(0, base + limited_bonus)
    return None


def map_damage_list(
    damages: Sequence[LcpDamage], *, tier_idx: int = 0
) -> tuple[DamageSpec, ...]:
    specs: list[DamageSpec] = []
    for dmg in damages:
        dmg_type = DAMAGE_TYPE_MAP.get(dmg.type.lower(), DamageType.KINETIC)
        raw_val: int | str
        if isinstance(dmg.val, tuple):
            raw_val = dmg.val[min(tier_idx, len(dmg.val) - 1)] if dmg.val else ""
        else:
            raw_val = dmg.val
        dice, flat = parse_damage_expr(raw_val)
        specs.append(DamageSpec(damage_type=dmg_type, dice=dice, flat=flat))
    return tuple(specs)


def map_ranges(
    ranges: Sequence[LcpRange],
) -> tuple[int, int, PatternSpec | None]:
    range_val = 1
    threat = 1
    pattern: PatternSpec | None = None
    for rng in ranges:
        kind_key = rng.type.lower()
        val = parse_int_or_default(rng.val, 1)
        if kind_key == "range":
            range_val = val
        elif kind_key == "threat":
            threat = val
        elif kind_key in PATTERN_KIND_MAP and pattern is None:
            pattern = PatternSpec(kind=PATTERN_KIND_MAP[kind_key], size=max(1, val))
    return range_val, threat, pattern


def map_bonuses(bonuses: Sequence[LcpBonus], source_id: str) -> tuple[StatModifier, ...]:
    mods: list[StatModifier] = []
    for bonus in bonuses:
        stat_name = BONUS_STAT_MAP.get(bonus.id)
        if stat_name is None:
            continue
        if isinstance(bonus.val, (int, float)) and not isinstance(bonus.val, bool):
            mods.append(
                StatModifier(
                    stat=stat_name,
                    stage=ModStage.ADD,
                    value=bonus.val,
                    source_id=source_id,
                )
            )
    return tuple(mods)


def parse_reaction_limit(frequency: str | None) -> int | None:
    if not frequency:
        return 1
    lower = frequency.lower()
    if "unlimited" in lower or re.search(r"/\s*turn\b", lower):
        return None
    match = re.search(r"(\d+)\s*/\s*round", lower)
    if match:
        return int(match.group(1))
    return 1


def collect_actions(
    actions: Sequence[LcpAction],
    *,
    source_id: str,
    proactive_out: list[ActionGrant],
    reactions_out: list[ReactionGrant],
    tags: tuple[Tag, ...] = (),
    uses_remaining: int | None = None,
) -> None:
    for act in actions:
        cost = ACTION_COST_MAP.get(act.activation.lower())
        if cost is None:
            continue
        action_id = act.id or f"{source_id}:{slugify(act.name)}"
        name = act.name or action_id
        if cost == ActionCost.REACTION:
            reactions_out.append(
                ReactionGrant(
                    action_id=action_id,
                    name=name,
                    source_id=source_id,
                    tags=tags,
                    uses_remaining=uses_remaining,
                    max_uses_per_round=parse_reaction_limit(act.frequency),
                )
            )
        else:
            proactive_out.append(
                ActionGrant(
                    action_id=action_id,
                    name=name,
                    cost=cost,
                    source_id=source_id,
                    tags=tags,
                    uses_remaining=uses_remaining,
                )
            )


def standard_mech_grants(
    compendium: ContentCompendium,
) -> tuple[list[ActionGrant], list[ReactionGrant]]:
    proactive: list[ActionGrant] = []
    reactions: list[ReactionGrant] = []
    mech_actions = tuple(
        act
        for act in compendium.actions.values()
        if not act.hidden
        and act.id != "act_move"
        and act.activation.lower() not in ("move", "downtime", "jockey")
        and act.mech
    )
    collect_actions(
        mech_actions,
        source_id="core",
        proactive_out=proactive,
        reactions_out=reactions,
    )
    return proactive, reactions


def dedupe_by[T](items: Iterable[T], key: Callable[[T], str]) -> tuple[T, ...]:
    seen: set[str] = set()
    unique: list[T] = []
    for item in items:
        item_key = key(item)
        if item_key not in seen:
            seen.add(item_key)
            unique.append(item)
    return tuple(unique)
