from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator


def _coerce_seq(v: Any) -> Any:
    if v is None:
        return ()
    if isinstance(v, Mapping):
        return (v,)
    return v


class _LcpModel(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class LcpManifest(_LcpModel):
    name: str
    author: str = ""
    version: str = ""
    description: str = ""
    website: str = ""


class LcpTag(_LcpModel):
    id: str
    val: int | float | str | None = None


class LcpDamage(_LcpModel):
    type: str = "Variable"
    val: int | str | tuple[int | str, ...] = ""


class LcpRange(_LcpModel):
    type: str
    val: int | float | str = 1


class LcpAction(_LcpModel):
    id: str | None = None
    name: str = ""
    activation: str = "None"
    frequency: str | None = None
    trigger: str | None = None
    detail: str | None = None
    terse: str | None = None
    pilot: bool = False
    hidden: bool = False
    mech: bool = True


class LcpBonus(_LcpModel):
    id: str
    val: int | float | str | bool | list[str] | None = None
    accuracy: int | None = None
    damage_types: tuple[str, ...] = ()
    weapon_types: tuple[str, ...] = ()
    range_types: tuple[str, ...] = ()


class LcpWeaponProfile(_LcpModel):
    name: str = ""
    type: str | None = None
    damage: tuple[LcpDamage, ...] = ()
    range: tuple[LcpRange, ...] = ()
    tags: tuple[LcpTag, ...] = ()
    actions: tuple[LcpAction, ...] = ()
    effect: str | None = None
    skirmish: bool | None = None
    barrage: bool | None = None
    no_attack: bool = False


class LcpWeapon(_LcpModel):
    id: str
    name: str
    mount: str = "Main"
    type: str | None = None
    damage: tuple[LcpDamage, ...] = ()
    range: tuple[LcpRange, ...] = ()
    profiles: tuple[LcpWeaponProfile, ...] = ()
    tags: tuple[LcpTag, ...] = ()
    actions: tuple[LcpAction, ...] = ()
    sp: int = 0
    effect: str | None = None
    skirmish: bool | None = None
    barrage: bool | None = None
    no_attack: bool = False
    no_mods: bool = False
    source: str | None = None

    @field_validator("damage", "range", "profiles", "tags", "actions", mode="before")
    @classmethod
    def _none_to_empty(cls, v: Any) -> Any:
        return () if v is None else v


class LcpSystem(_LcpModel):
    id: str
    name: str
    sp: int = 0
    type: str | None = None
    tags: tuple[LcpTag, ...] = ()
    actions: tuple[LcpAction, ...] = ()
    bonuses: tuple[LcpBonus, ...] = ()
    effect: str | None = None
    source: str | None = None

    @field_validator("sp", mode="before")
    @classmethod
    def _sp_default(cls, v: Any) -> int:
        return 0 if v is None else int(v)


class LcpMod(_LcpModel):
    id: str
    name: str
    sp: int = 0
    tags: tuple[LcpTag, ...] = ()
    added_tags: tuple[LcpTag, ...] = ()
    added_range: tuple[LcpRange, ...] = ()
    added_damage: tuple[LcpDamage, ...] = ()
    actions: tuple[LcpAction, ...] = ()
    bonuses: tuple[LcpBonus, ...] = ()
    allowed_types: tuple[str, ...] = ()
    restricted_sizes: tuple[str, ...] = ()

    @field_validator(
        "tags",
        "added_tags",
        "added_range",
        "added_damage",
        "actions",
        "bonuses",
        "allowed_types",
        "restricted_sizes",
        mode="before",
    )
    @classmethod
    def _normalize_seq(cls, v: Any) -> Any:
        return _coerce_seq(v)


class LcpFrameStats(_LcpModel):
    size: int | float = 1
    structure: int = 4
    stress: int = 4
    armor: int = 0
    hp: int = 10
    evasion: int = 8
    edef: int = 8
    heatcap: int = 6
    repcap: int = 4
    sensor_range: int = 10
    tech_attack: int = 0
    save: int = 10
    speed: int = 4
    sp: int = 6


class LcpFrameTrait(_LcpModel):
    name: str
    description: str = ""
    actions: tuple[LcpAction, ...] = ()
    bonuses: tuple[LcpBonus, ...] = ()


class LcpCoreSystem(_LcpModel):
    name: str = ""
    active_name: str = ""
    activation: str | None = None
    passive_actions: tuple[LcpAction, ...] = ()
    active_actions: tuple[LcpAction, ...] = ()
    passive_bonuses: tuple[LcpBonus, ...] = ()
    active_bonuses: tuple[LcpBonus, ...] = ()


class LcpFrame(_LcpModel):
    id: str
    name: str
    source: str = ""
    mounts: tuple[str, ...] = ()
    stats: LcpFrameStats
    traits: tuple[LcpFrameTrait, ...] = ()
    core_system: LcpCoreSystem | None = None


class LcpTalentRank(_LcpModel):
    name: str
    actions: tuple[LcpAction, ...] = ()
    bonuses: tuple[LcpBonus, ...] = ()
    integrated: tuple[str, ...] = ()
    exclusive: bool = False


class LcpTalent(_LcpModel):
    id: str
    name: str
    ranks: tuple[LcpTalentRank, ...] = ()


class LcpCoreBonus(_LcpModel):
    id: str
    name: str
    source: str = ""
    actions: tuple[LcpAction, ...] = ()
    bonuses: tuple[LcpBonus, ...] = ()


class LcpPilotGear(_LcpModel):
    id: str
    name: str
    type: str = "Gear"
    tags: tuple[LcpTag, ...] = ()
    actions: tuple[LcpAction, ...] = ()
    bonuses: tuple[LcpBonus, ...] = ()
    damage: tuple[LcpDamage, ...] = ()
    range: tuple[LcpRange, ...] = ()


class LcpStatus(_LcpModel):
    id: str
    name: str
    type: str = "Status"


class LcpTagDef(_LcpModel):
    id: str
    name: str


class LcpNpcClassStats(_LcpModel):
    size: tuple[tuple[int | float, ...] | int | float, ...] = (1,)
    hp: tuple[int, ...] = (10, 12, 14)
    armor: tuple[int, ...] = (0, 0, 0)
    evasion: tuple[int, ...] = (8, 9, 10)
    edef: tuple[int, ...] = (8, 9, 10)
    heatcap: tuple[int, ...] = (6, 7, 8)
    speed: tuple[int, ...] = (4, 4, 4)
    sensor: tuple[int, ...] = (10, 10, 10)
    save: tuple[int, ...] = (10, 12, 14)
    hull: tuple[int, ...] = (0, 1, 2)
    agility: tuple[int, ...] = (0, 1, 2)
    systems: tuple[int, ...] = (0, 1, 2)
    engineering: tuple[int, ...] = (0, 1, 2)
    structure: tuple[int, ...] = (1, 1, 1)
    stress: tuple[int, ...] = (1, 1, 1)
    activations: tuple[int, ...] = (1, 1, 1)


class LcpNpcClass(_LcpModel):
    id: str
    name: str
    role: str = ""
    stats: LcpNpcClassStats
    base_features: tuple[str, ...] = ()
    optional_features: tuple[str, ...] = ()


class LcpNpcFeature(_LcpModel):
    id: str
    name: str
    type: str = "Trait"
    weapon_type: tuple[str, ...] = ()
    damage: tuple[tuple[LcpDamage, ...] | LcpDamage, ...] = ()
    range: tuple[LcpRange, ...] = ()
    tags: tuple[LcpTag, ...] = ()
    actions: tuple[LcpAction, ...] = ()
    effect: str | None = None

    @field_validator("weapon_type", mode="before")
    @classmethod
    def _normalize_weapon_type(cls, v: Any) -> Any:
        if v is None:
            return ()
        if isinstance(v, str):
            return tuple(v.split())
        return v

    @field_validator("damage", "range", "tags", "actions", mode="before")
    @classmethod
    def _normalize_feature_seq(cls, v: Any) -> Any:
        return _coerce_seq(v)


class LcpNpcTemplate(_LcpModel):
    id: str
    name: str
    base_features: tuple[str, ...] = ()
    optional_features: tuple[str, ...] = ()


class EquippedModExport(_LcpModel):
    id: str
    destroyed: bool = False
    currentUses: int = 0


class EquippedWeaponExport(_LcpModel):
    id: str
    destroyed: bool = False
    loaded: bool = True
    selectedProfile: int = 0
    currentUses: int = 0
    maxUses: int = 0
    maxUseOverride: int = 0
    mod: EquippedModExport | None = None
    data: LcpWeapon | None = None


class MountSlotExport(_LcpModel):
    size: str = "Main"
    weapon: EquippedWeaponExport | None = None
    mod: EquippedModExport | None = None


class EquippedMountExport(_LcpModel):
    mount_type: str = "Main"
    lock: bool = False
    slots: tuple[MountSlotExport, ...] = ()
    extra: tuple[MountSlotExport, ...] = ()


class EquippedSystemExport(_LcpModel):
    id: str
    destroyed: bool = False
    currentUses: int = 0
    maxUses: int = 0
    data: LcpSystem | None = None


class MechLoadoutExport(_LcpModel):
    id: str = ""
    name: str = ""
    systems: tuple[EquippedSystemExport, ...] = ()
    integratedSystems: tuple[EquippedSystemExport, ...] = ()
    mounts: tuple[EquippedMountExport, ...] = ()
    integratedMounts: tuple[EquippedMountExport, ...] = ()
    improved_armament: EquippedMountExport | None = None
    integratedWeapon: EquippedMountExport | None = None
    superheavy_mounting: EquippedMountExport | None = None


class PilotMechExport(_LcpModel):
    id: str
    name: str
    frame: str
    frameData: LcpFrame | None = None
    loadouts: tuple[MechLoadoutExport, ...] = ()
    active_loadout_index: int = 0
    destroyed: bool = False
    isDead: bool = False
    reactorDestroyed: bool = False
    corePower: bool = True


class PilotTalentExport(_LcpModel):
    id: str
    rank: int = 1
    data: LcpTalent | None = None


class PilotCoreBonusExport(_LcpModel):
    id: str
    name: str = ""
    actions: tuple[LcpAction, ...] = ()
    bonuses: tuple[LcpBonus, ...] = ()


class PilotExport(_LcpModel):
    id: str
    callsign: str
    name: str = ""
    level: int = 0
    mechSkills: tuple[int, int, int, int] = (0, 0, 0, 0)
    talents: tuple[PilotTalentExport, ...] = ()
    core_bonuses: tuple[str | PilotCoreBonusExport, ...] = ()
    mechs: tuple[PilotMechExport, ...] = ()
    active_index: int = 0


class PilotExportEnvelope(_LcpModel):
    EXPORT_TYPE: str = ""
    data: PilotExport


def parse_pilot_export(raw: Mapping[str, object]) -> PilotExport:
    """Validate either a COMP/CON `Save Pilot` envelope or raw pilot export dict."""
    if "data" in raw and "EXPORT_TYPE" in raw:
        return PilotExportEnvelope.model_validate(raw).data
    return PilotExport.model_validate(raw)
