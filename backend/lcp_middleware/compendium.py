from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from frozendict import frozendict
from pydantic import BaseModel

from backend.lcp_middleware.schemas import (
    LcpAction,
    LcpCoreBonus,
    LcpFrame,
    LcpManifest,
    LcpMod,
    LcpNpcClass,
    LcpNpcFeature,
    LcpNpcTemplate,
    LcpPilotGear,
    LcpStatus,
    LcpSystem,
    LcpTagDef,
    LcpTalent,
    LcpWeapon,
    PilotExport,
    parse_pilot_export,
)


@dataclass(frozen=True, slots=True)
class LoadedPack:
    manifest: LcpManifest
    frames: tuple[LcpFrame, ...] = ()
    weapons: tuple[LcpWeapon, ...] = ()
    systems: tuple[LcpSystem, ...] = ()
    mods: tuple[LcpMod, ...] = ()
    talents: tuple[LcpTalent, ...] = ()
    core_bonuses: tuple[LcpCoreBonus, ...] = ()
    actions: tuple[LcpAction, ...] = ()
    pilot_gear: tuple[LcpPilotGear, ...] = ()
    statuses: tuple[LcpStatus, ...] = ()
    tags: tuple[LcpTagDef, ...] = ()
    npc_classes: tuple[LcpNpcClass, ...] = ()
    npc_features: tuple[LcpNpcFeature, ...] = ()
    npc_templates: tuple[LcpNpcTemplate, ...] = ()


@dataclass(frozen=True, slots=True)
class ContentCompendium:
    """Immutable merged lookup index across one or more loaded `.lcp` packs."""

    manifests: tuple[LcpManifest, ...] = ()
    frames: Mapping[str, LcpFrame] = field(default_factory=frozendict[str, LcpFrame])
    weapons: Mapping[str, LcpWeapon] = field(default_factory=frozendict[str, LcpWeapon])
    systems: Mapping[str, LcpSystem] = field(default_factory=frozendict[str, LcpSystem])
    mods: Mapping[str, LcpMod] = field(default_factory=frozendict[str, LcpMod])
    talents: Mapping[str, LcpTalent] = field(default_factory=frozendict[str, LcpTalent])
    core_bonuses: Mapping[str, LcpCoreBonus] = field(
        default_factory=frozendict[str, LcpCoreBonus]
    )
    actions: Mapping[str, LcpAction] = field(default_factory=frozendict[str, LcpAction])
    pilot_gear: Mapping[str, LcpPilotGear] = field(
        default_factory=frozendict[str, LcpPilotGear]
    )
    statuses: Mapping[str, LcpStatus] = field(default_factory=frozendict[str, LcpStatus])
    tags: Mapping[str, LcpTagDef] = field(default_factory=frozendict[str, LcpTagDef])
    npc_classes: Mapping[str, LcpNpcClass] = field(
        default_factory=frozendict[str, LcpNpcClass]
    )
    npc_features: Mapping[str, LcpNpcFeature] = field(
        default_factory=frozendict[str, LcpNpcFeature]
    )
    npc_templates: Mapping[str, LcpNpcTemplate] = field(
        default_factory=frozendict[str, LcpNpcTemplate]
    )

    @classmethod
    def from_packs(cls, packs: Iterable[LoadedPack]) -> ContentCompendium:
        manifests: list[LcpManifest] = []
        frames: dict[str, LcpFrame] = {}
        weapons: dict[str, LcpWeapon] = {}
        systems: dict[str, LcpSystem] = {}
        mods: dict[str, LcpMod] = {}
        talents: dict[str, LcpTalent] = {}
        core_bonuses: dict[str, LcpCoreBonus] = {}
        actions: dict[str, LcpAction] = {}
        pilot_gear: dict[str, LcpPilotGear] = {}
        statuses: dict[str, LcpStatus] = {}
        tags: dict[str, LcpTagDef] = {}
        npc_classes: dict[str, LcpNpcClass] = {}
        npc_features: dict[str, LcpNpcFeature] = {}
        npc_templates: dict[str, LcpNpcTemplate] = {}

        for pack in packs:
            manifests.append(pack.manifest)
            for frame in pack.frames:
                frames[frame.id] = frame
            for weapon in pack.weapons:
                weapons[weapon.id] = weapon
            for system in pack.systems:
                systems[system.id] = system
            for mod in pack.mods:
                mods[mod.id] = mod
            for talent in pack.talents:
                talents[talent.id] = talent
            for cb in pack.core_bonuses:
                core_bonuses[cb.id] = cb
            for act in pack.actions:
                if act.id is not None:
                    actions[act.id] = act
            for gear in pack.pilot_gear:
                pilot_gear[gear.id] = gear
            for status in pack.statuses:
                statuses[status.id] = status
            for tag in pack.tags:
                tags[tag.id] = tag
            for npc_cls in pack.npc_classes:
                npc_classes[npc_cls.id] = npc_cls
            for npc_feat in pack.npc_features:
                npc_features[npc_feat.id] = npc_feat
            for npc_tmpl in pack.npc_templates:
                npc_templates[npc_tmpl.id] = npc_tmpl

        return cls(
            manifests=tuple(manifests),
            frames=frozendict(frames),
            weapons=frozendict(weapons),
            systems=frozendict(systems),
            mods=frozendict(mods),
            talents=frozendict(talents),
            core_bonuses=frozendict(core_bonuses),
            actions=frozendict(actions),
            pilot_gear=frozendict(pilot_gear),
            statuses=frozendict(statuses),
            tags=frozendict(tags),
            npc_classes=frozendict(npc_classes),
            npc_features=frozendict(npc_features),
            npc_templates=frozendict(npc_templates),
        )


def _read_zip_files(zf: zipfile.ZipFile) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for member in zf.namelist():
        parts = Path(member).parts
        if (
            member.endswith("/")
            or not member.endswith(".json")
            or "__MACOSX" in parts
            or parts[-1].startswith("._")
        ):
            continue
        files[parts[-1]] = zf.read(member)
    return files


def _read_pack_files(path: Path) -> dict[str, bytes]:
    if not path.exists():
        raise FileNotFoundError(f"LCP source not found: {path}")

    if path.is_file():
        with zipfile.ZipFile(path, "r") as zf:
            return _read_zip_files(zf)

    base = path / "lib" if (path / "lib").is_dir() else path
    return {p.name: p.read_bytes() for p in base.glob("*.json") if p.is_file()}


def _parse_list[TModel: BaseModel](
    files: Mapping[str, bytes], filename: str, model: type[TModel]
) -> tuple[TModel, ...]:
    raw = files.get(filename)
    if raw is None:
        return ()
    data = json.loads(raw)
    if not isinstance(data, list):
        raise TypeError(f"Expected JSON array in {filename}")
    return tuple(model.model_validate(item) for item in data)


def _build_loaded_pack(
    files: Mapping[str, bytes], fallback_name: str
) -> LoadedPack:
    manifest_raw = files.get("lcp_manifest.json") or files.get("info.json")
    manifest = (
        LcpManifest.model_validate_json(manifest_raw)
        if manifest_raw is not None
        else LcpManifest(name=fallback_name)
    )

    return LoadedPack(
        manifest=manifest,
        frames=_parse_list(files, "frames.json", LcpFrame),
        weapons=_parse_list(files, "weapons.json", LcpWeapon),
        systems=_parse_list(files, "systems.json", LcpSystem),
        mods=_parse_list(files, "mods.json", LcpMod),
        talents=_parse_list(files, "talents.json", LcpTalent),
        core_bonuses=_parse_list(files, "core_bonuses.json", LcpCoreBonus),
        actions=_parse_list(files, "actions.json", LcpAction),
        pilot_gear=_parse_list(files, "pilot_gear.json", LcpPilotGear),
        statuses=_parse_list(files, "statuses.json", LcpStatus),
        tags=_parse_list(files, "tags.json", LcpTagDef),
        npc_classes=_parse_list(files, "npc_classes.json", LcpNpcClass),
        npc_features=_parse_list(files, "npc_features.json", LcpNpcFeature),
        npc_templates=_parse_list(files, "npc_templates.json", LcpNpcTemplate),
    )


def load_lcp(path: str | Path) -> LoadedPack:
    """Load and validate an `.lcp` archive or unpacked directory (root or `lib/`)."""
    source = Path(path)
    return _build_loaded_pack(_read_pack_files(source), source.stem)


def load_lcp_bytes(raw: bytes, *, name: str = "upload") -> LoadedPack:
    """Load and validate raw `.lcp` archive bytes directly from memory."""
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
        return _build_loaded_pack(_read_zip_files(zf), name)


def load_packs(paths: Sequence[str | Path]) -> ContentCompendium:
    """Load multiple `.lcp` packs in order into a merged `ContentCompendium`."""
    return ContentCompendium.from_packs(load_lcp(p) for p in paths)


def load_pilot(path: str | Path) -> PilotExport:
    """Load and validate a COMP/CON pilot JSON file from disk."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, Mapping):
        raise TypeError("Expected JSON object in pilot export")
    return parse_pilot_export(data)
