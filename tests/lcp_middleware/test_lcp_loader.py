from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from backend.engine import (
    ActionCost,
    ActionDefinition,
    AttackKind,
    CombatPhase,
    CombatState,
    CombatTimeline,
    DiceTerm,
    EndTurnIntent,
    EngineContext,
    MoveIntent,
    SelectTurnIntent,
    StartCombatIntent,
    UseActionIntent,
    WeaponType,
    derive_legal_actions,
    derive_stats,
)
from backend.lcp_middleware import (
    ContentCompendium,
    build_mech_entity,
    build_npc_entity,
    load_lcp,
    load_lcp_bytes,
    load_packs,
    load_pilot,
    map_weapon_profile,
    parse_damage_expr,
    parse_pilot_export,
)
from backend.lcp_middleware.parse import parse_reaction_limit


def _build_pack_dir(tmp_path: Path) -> Path:
    pack_dir = tmp_path / "core_pack"
    lib_dir = pack_dir / "lib"
    lib_dir.mkdir(parents=True)

    (lib_dir / "info.json").write_text(
        json.dumps({"name": "Test Core", "author": "Test", "version": "1.0.0"}),
        encoding="utf-8",
    )
    (lib_dir / "frames.json").write_text(
        json.dumps(
            [
                {
                    "id": "mf_tokugawa",
                    "name": "Tokugawa",
                    "source": "HA",
                    "mounts": ["Flex", "Main"],
                    "stats": {
                        "size": 1,
                        "structure": 4,
                        "stress": 4,
                        "armor": 1,
                        "hp": 8,
                        "evasion": 8,
                        "edef": 6,
                        "heatcap": 8,
                        "repcap": 4,
                        "sensor_range": 10,
                        "tech_attack": 0,
                        "save": 11,
                        "speed": 4,
                        "sp": 6,
                    },
                    "traits": [
                        {
                            "name": "Limit Break",
                            "actions": [
                                {
                                    "name": "Guard",
                                    "activation": "Reaction",
                                    "frequency": "1/round",
                                }
                            ],
                        }
                    ],
                },
                {
                    "id": "mf_blackbeard",
                    "name": "Blackbeard",
                    "source": "IPS-N",
                    "mounts": ["Flex", "Main", "Heavy"],
                    "stats": {
                        "size": 1,
                        "structure": 4,
                        "stress": 4,
                        "armor": 1,
                        "hp": 12,
                        "evasion": 8,
                        "edef": 6,
                        "heatcap": 4,
                        "repcap": 5,
                        "sensor_range": 5,
                        "tech_attack": -2,
                        "save": 10,
                        "speed": 5,
                        "sp": 5,
                    },
                    "traits": [],
                },
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "weapons.json").write_text(
        json.dumps(
            [
                {
                    "id": "mw_assault_rifle",
                    "name": "Assault Rifle",
                    "mount": "Main",
                    "type": "Rifle",
                    "damage": [{"type": "Kinetic", "val": "1d6"}],
                    "range": [{"type": "Range", "val": 10}],
                    "tags": [{"id": "tg_reliable", "val": 2}],
                },
                {
                    "id": "mw_fusion_rifle",
                    "name": "Fusion Rifle",
                    "mount": "Main",
                    "type": "Rifle",
                    "damage": [{"type": "Energy", "val": "1-6"}],
                    "range": [{"type": "Range", "val": 6}],
                },
                {
                    "id": "mw_terashima_blade",
                    "name": "Terashima Blade",
                    "mount": "Main",
                    "type": "Melee",
                    "profiles": [
                        {
                            "name": "Wind Stance",
                            "damage": [{"type": "Kinetic", "val": "1d6+2"}],
                            "range": [{"type": "Threat", "val": 2}],
                        }
                    ],
                },
                {
                    "id": "mw_mimic_gun",
                    "name": "Mimic Gun",
                    "mount": "Heavy",
                    "type": "???",
                    "damage": [{"override": True, "type": "Kinetic", "val": "???"}],
                    "range": [{"override": True, "type": "Range", "val": "???"}],
                },
                {
                    "id": "mw_prototype_1",
                    "name": "Prototype Weapon I",
                    "mount": "Main",
                    "type": "Special",
                    "profiles": [
                        {
                            "name": "Charge",
                            "damage": [{"override": True, "val": "N/A"}],
                        }
                    ],
                },
                {
                    "id": "mw_barbarossa_integrated",
                    "name": "Apocalypse Rail",
                    "mount": "Ship-class",
                    "type": "Spool Weapon",
                },
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "systems.json").write_text(
        json.dumps(
            [
                {
                    "id": "ms_personalizations",
                    "name": "Personalizations",
                    "sp": 1,
                    "bonuses": [{"id": "hp", "val": 2}],
                },
                {
                    "id": "ms_external_batteries",
                    "name": "External Batteries",
                    "sp": 2,
                },
                {
                    "id": "ms_pattern_a_smoke_charges",
                    "name": "Smoke Charges",
                    "sp": 2,
                    "tags": [{"id": "tg_limited", "val": 3}],
                    "actions": [{"name": "Smoke Grenade", "activation": "Quick"}],
                },
                {
                    "id": "ms_pattern_b_hex_charges",
                    "name": "Hex Charges",
                    "sp": 2,
                    "tags": [{"id": "tg_limited", "val": 3}],
                    "actions": [{"name": "Frag Grenade", "activation": "Quick"}],
                },
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "mods.json").write_text(
        json.dumps(
            [
                {
                    "id": "wm_shock_wreath",
                    "name": "Shock Wreath",
                    "sp": 2,
                    "actions": {
                        "activation": "Quick",
                        "damage": [{"type": "Burn", "val": "1d6"}],
                    },
                }
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "actions.json").write_text(
        json.dumps(
            [
                {"id": "act_skirmish", "name": "Skirmish", "activation": "Quick"},
                {"id": "act_stabilize", "name": "Stabilize", "activation": "Full"},
                {"id": "act_overcharge", "name": "Overcharge", "activation": "Free"},
                {"id": "act_brace", "name": "Brace", "activation": "Reaction"},
                {
                    "id": "act_overwatch",
                    "name": "Overwatch",
                    "activation": "Reaction",
                    "frequency": "1/round",
                    "pilot": True,
                },
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "core_bonuses.json").write_text(
        json.dumps(
            [
                {
                    "id": "cb_reinforced_frame",
                    "name": "Reinforced Frame",
                    "bonuses": [{"id": "hp", "val": 5}],
                },
                {
                    "id": "cb_integrated_ammo_feeds",
                    "name": "Integrated Ammo Feeds",
                    "bonuses": [{"id": "limited_bonus", "val": 2}],
                },
                {
                    "id": "cb_overpower_caliber",
                    "name": "Overpower Caliber",
                },
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "talents.json").write_text(
        json.dumps(
            [
                {
                    "id": "t_spotter",
                    "name": "Spotter",
                    "ranks": [{"name": "Particularize"}, {"name": "Panopticon"}],
                }
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "npc_features.json").write_text(
        json.dumps(
            [
                {
                    "id": "npcf_rock_drill_industrial_mech",
                    "name": "Siege Drill",
                    "type": "Weapon",
                    "weapon_type": "Superheavy Melee",
                    "damage": [{"type": "Kinetic", "val": [8, 10, 12]}],
                    "range": [{"type": "Threat", "val": 1}],
                },
                {
                    "id": "npcf_civilian_machine",
                    "name": "Civilian Machine",
                    "type": "Trait",
                },
            ]
        ),
        encoding="utf-8",
    )
    (lib_dir / "npc_templates.json").write_text(
        json.dumps(
            [
                {
                    "id": "npct_industrial_mech",
                    "name": "Industrial Mech",
                    "base_features": ["npcf_civilian_machine"],
                }
            ]
        ),
        encoding="utf-8",
    )
    return pack_dir


def _load_test_compendium(tmp_path: Path) -> ContentCompendium:
    return load_packs([_build_pack_dir(tmp_path)])


def _sample_pilot_payload(*, wrapped: bool = True) -> dict[str, object]:
    pilot = {
        "id": "pilot-1",
        "callsign": "CALLSIGN_ALPHA",
        "name": "Pilot Alpha",
        "level": 3,
        "mechSkills": [3, 0, 0, 2],
        "talents": [{"id": "t_spotter", "rank": 2}],
        "core_bonuses": [
            "cb_overpower_caliber",
            "cb_reinforced_frame",
            "cb_integrated_ammo_feeds",
        ],
        "active_index": 0,
        "mechs": [
            {
                "id": "mech-1",
                "name": "TEST_TOKU",
                "frame": "mf_tokugawa",
                "active_loadout_index": 0,
                "corePower": True,
                "loadouts": [
                    {
                        "id": "loadout-1",
                        "name": "Default",
                        "mounts": [
                            {
                                "mount_type": "Flex",
                                "slots": [
                                    {
                                        "size": "Flex",
                                        "weapon": {
                                            "id": "mw_fusion_rifle",
                                            "loaded": True,
                                        },
                                    }
                                ],
                                "extra": [],
                            },
                            {
                                "mount_type": "Main",
                                "slots": [
                                    {
                                        "size": "Main",
                                        "weapon": {
                                            "id": "mw_assault_rifle",
                                            "loaded": True,
                                        },
                                    }
                                ],
                                "extra": [],
                            },
                        ],
                        "integratedMounts": [],
                        "systems": [
                            {"id": "ms_personalizations"},
                            {"id": "ms_external_batteries"},
                            {
                                "id": "ms_pattern_a_smoke_charges",
                                "maxUses": 6,
                                "currentUses": 2,
                            },
                            {"id": "ms_pattern_b_hex_charges", "destroyed": True},
                        ],
                        "integratedSystems": [],
                    }
                ],
            }
        ],
    }
    if wrapped:
        return {"EXPORT_TYPE": "Save Pilot", "data": pilot}
    return pilot


def test_parse_damage_expr_variants() -> None:
    assert parse_damage_expr("1d6+2") == ((DiceTerm(1, 6),), 2)
    assert parse_damage_expr("1d6 + 1d3 + 1") == (
        (DiceTerm(1, 6), DiceTerm(1, 3)),
        1,
    )
    assert parse_damage_expr(4) == ((), 4)
    assert parse_damage_expr("1-6") == ((), 0)
    assert parse_damage_expr("???") == ((), 0)


def test_parse_reaction_limit() -> None:
    assert parse_reaction_limit(None) == 1
    assert parse_reaction_limit("1/round") == 1
    assert parse_reaction_limit("2/round") == 2
    assert parse_reaction_limit("1/turn") is None
    assert parse_reaction_limit("Unlimited") is None


def test_load_unpacked_lcp_and_special_weapons(tmp_path: Path) -> None:
    compendium = _load_test_compendium(tmp_path)
    assert "mf_tokugawa" in compendium.frames
    assert "wm_shock_wreath" in compendium.mods
    assert "act_skirmish" in compendium.actions

    for wpn in compendium.weapons.values():
        mapped = map_weapon_profile(wpn)
        if wpn.id == "mw_terashima_blade":
            assert mapped.weapon_type == WeaponType.MELEE
            assert mapped.attack_kind == AttackKind.MELEE
            assert mapped.range_val == 2


def test_build_mech_from_pilot_export_and_derive_stats(tmp_path: Path) -> None:
    compendium = _load_test_compendium(tmp_path)
    wrapped = _sample_pilot_payload(wrapped=True)
    pilot_file = tmp_path / "pilot.json"
    pilot_file.write_text(json.dumps(wrapped), encoding="utf-8")
    pilot = load_pilot(pilot_file)
    unwrapped = parse_pilot_export(_sample_pilot_payload(wrapped=False))
    assert pilot.callsign == unwrapped.callsign

    mech = build_mech_entity(pilot, compendium, entity_id="pc1", team=1, position=(0, 0))
    # Tokugawa base: hp=8, armor=1, heatcap=8, repcap=4, save=11
    # LL3 => grit=2; HASE=(3,0,0,2) => hp=16, heatcap=10, repcap=5, save=13
    assert mech.base_stats.grit == 2
    assert mech.base_stats.hp_max == 16
    assert mech.base_stats.heat_cap == 10
    assert mech.base_stats.repairs_max == 5
    assert mech.base_stats.save_target == 13
    assert mech.resources.hp == 16

    ctx = EngineContext()
    state = CombatState(combat_id="c1", entities={"pc1": mech})
    derived = derive_stats(state, "pc1", ctx)
    # Personalizations (+2 HP) + Reinforced Frame (+5 HP) => 16 + 7 = 23 HP
    assert derived.hp_max == 23

    # Engineering 2 (+1 limited) + Integrated Ammo Feeds (+2 limited) + Smoke Charges (3) = 6 max, 2 spent => 4
    smoke = next(s for s in mech.systems if s.system_id == "ms_pattern_a_smoke_charges")
    assert smoke.uses_remaining == 4
    assert "ms_pattern_a_smoke_charges:smoke_grenade" in {
        g.action_id for g in mech.granted_actions
    }
    assert "ms_pattern_b_hex_charges:frag_grenade" not in {
        g.action_id for g in mech.granted_actions
    }

    legal_ids = {g.action_id for g in derive_legal_actions(state, "pc1", ctx)}
    assert "act_skirmish" in legal_ids
    assert "act_stabilize" in legal_ids
    assert "act_overcharge" in legal_ids
    assert "act_overwatch" not in legal_ids
    assert any(r.action_id == "act_overwatch" for r in mech.granted_reactions)


def test_load_zipped_lcp_and_npc_entity(tmp_path: Path) -> None:
    core_dir = _build_pack_dir(tmp_path)
    lcp_path = tmp_path / "test_npcs.lcp"
    manifest = {"name": "Test NPC LCP", "author": "Test", "version": "1.0.0"}
    npc_classes = [
        {
            "id": "npc_assault",
            "name": "Assault",
            "role": "striker",
            "stats": {
                "size": [1, 1, 1],
                "hp": [15, 18, 22],
                "armor": [1, 1, 2],
                "evasion": [8, 10, 12],
                "edef": [8, 9, 10],
                "heatcap": [8, 8, 8],
                "speed": [4, 4, 5],
                "sensor": [10, 10, 10],
                "save": [10, 12, 14],
                "hull": [1, 2, 3],
                "agility": [1, 2, 2],
                "systems": [0, 0, 1],
                "engineering": [1, 1, 2],
                "structure": [1, 2, 3],
                "stress": [1, 2, 3],
                "activations": [1, 1, 2],
            },
            "base_features": ["npcf_assault_rifle", "npcf_reactive_armor"],
        }
    ]
    npc_features = [
        {
            "id": "npcf_assault_rifle",
            "name": "Heavy Assault Rifle",
            "type": "Weapon",
            "weapon_type": ["Heavy", "Rifle"],
            "damage": [[{"type": "Kinetic", "val": "6"}], [{"type": "Kinetic", "val": "8"}]],
            "range": [{"type": "Range", "val": 10}, {"type": "Threat", "val": 1}],
            "tags": [{"id": "tg_reliable", "val": 2}],
        },
        {
            "id": "npcf_reactive_armor",
            "name": "Reactive Armor",
            "type": "Reaction",
            "actions": [
                {
                    "name": "Brace Counter",
                    "activation": "Reaction",
                    "frequency": "1/round",
                }
            ],
        },
    ]

    with zipfile.ZipFile(lcp_path, "w") as zf:
        zf.writestr("lcp_manifest.json", json.dumps(manifest))
        zf.writestr("npc_classes.json", json.dumps(npc_classes))
        zf.writestr("npc_features.json", json.dumps(npc_features))
        zf.writestr("__MACOSX/._npc_classes.json", b"\x00\x05\x16\x07")

    pack = load_lcp(lcp_path)
    assert pack.manifest.name == "Test NPC LCP"
    assert load_lcp_bytes(lcp_path.read_bytes()).manifest == pack.manifest

    compendium = load_packs([core_dir, lcp_path])
    npc = build_npc_entity(
        "npc_assault",
        compendium,
        entity_id="npc1",
        team=2,
        tier=2,
        extra_feature_ids=("npcf_rock_drill_industrial_mech",),
        template_ids=("npct_industrial_mech",),
        position=(1, 0),
    )
    assert npc.base_stats.hp_max == 18
    assert npc.base_stats.armor == 1
    assert npc.activations_per_round == 1
    assert len(npc.weapons) == 2
    assert npc.weapons[0].damage[0].flat == 8
    drill = next(w for w in npc.weapons if w.weapon_id == "npcf_rock_drill_industrial_mech")
    assert drill.damage[0].flat == 10
    assert any(r.name == "Brace Counter" for r in npc.granted_reactions)

    with pytest.raises(ValueError, match="tier"):
        build_npc_entity("npc_assault", compendium, entity_id="bad_tier", tier=4)
    with pytest.raises(KeyError, match="template"):
        build_npc_entity(
            "npc_assault",
            compendium,
            entity_id="bad_tmpl",
            template_ids=("npct_missing",),
        )
    with pytest.raises(KeyError, match="feature"):
        build_npc_entity(
            "npc_assault",
            compendium,
            entity_id="bad_feat",
            extra_feature_ids=("npcf_missing",),
        )


def test_lcp_entity_steps_through_combat_timeline(tmp_path: Path) -> None:
    compendium = _load_test_compendium(tmp_path)
    pc = build_mech_entity(
        parse_pilot_export(_sample_pilot_payload()),
        compendium,
        entity_id="pc1",
        team=1,
        position=(0, 0),
    )
    opfor = build_mech_entity(
        parse_pilot_export(
            {
                "id": "pilot-2",
                "callsign": "OPFOR",
                "level": 1,
                "mechSkills": [1, 0, 0, 0],
                "mechs": [
                    {
                        "id": "bb-1",
                        "name": "OPFOR_BB",
                        "frame": "mf_blackbeard",
                        "loadouts": [],
                    }
                ],
            }
        ),
        compendium,
        entity_id="opfor1",
        team=2,
        position=(1, 0),
    )

    ctx = EngineContext()
    ctx.actions.register(
        ActionDefinition(
            action_id="act_skirmish",
            cost=ActionCost.QUICK,
            handler=lambda _s, _a, _p, _c: (),
        )
    )
    timeline = CombatTimeline.create(
        CombatState(combat_id="demo-1", entities={"pc1": pc, "opfor1": opfor})
    )

    e1 = timeline.dispatch(StartCombatIntent(), ctx)
    assert e1.snapshot.phase == CombatPhase.AWAITING_TURN

    e2 = timeline.dispatch(SelectTurnIntent(actor_id="pc1"), ctx)
    assert e2.snapshot.active_turn is not None

    e3 = timeline.dispatch(
        UseActionIntent(actor_id="pc1", action_id="act_skirmish", target_ids=("opfor1",)),
        ctx,
    )
    assert e3.snapshot.active_turn is not None
    assert e3.snapshot.active_turn.spent_by_actor["pc1"].quick_actions == 1

    e4 = timeline.dispatch(MoveIntent(actor_id="pc1", path=((0, 1),)), ctx)
    assert e4.snapshot.entities["pc1"].position == (0, 1)

    e5 = timeline.dispatch(EndTurnIntent(actor_id="pc1"), ctx)
    assert e5.snapshot.active_turn is None
    assert any(r.action_id == "act_brace" for r in pc.granted_reactions)
    assert any(g.cost == ActionCost.FULL for g in pc.granted_actions)
