<script lang="ts">
	import HexMap from '#lib/components/HexMap.svelte';
	import ActionsView from '#lib/components/ActionsView.svelte';
	import StatsView from '#lib/components/StatsView.svelte';
	import Dock from '#lib/components/Dock.svelte';
	import ReactionPop from '#lib/components/ReactionPop.svelte';
	import Rightbar from '#lib/components/Rightbar.svelte';
	import type { MechStats } from '../lib/components/stats';

	// Roster of every unit on the map; the stats view shows the selected
	// one. Hidden units (NPCs) render grey/??? and get no pop-out button.
	// Mech hp/heat mirror the values the map draws per token.
	const roster: { name: string; hidden?: boolean; stats?: MechStats }[] = [
		{
			name: 'mech 1',
			stats: {
				hp: { value: 10, max: 12 },
				heat: { value: 0, max: 8 },
				structure: { value: 4, max: 4 },
				stress: { value: 4, max: 4 },
				speed: 5,
				sens: 3,
				eva: 12,
				edef: 10
			}
		},
		{
			name: 'mech 2',
			stats: {
				hp: { value: 9, max: 12 },
				heat: { value: 2, max: 8 },
				structure: { value: 2, max: 4 },
				stress: { value: 3, max: 4 },
				speed: 5,
				sens: 3,
				eva: 12,
				edef: 10
			}
		},
		{
			name: 'mech 3',
			stats: {
				hp: { value: 11, max: 12 },
				heat: { value: 1, max: 8 },
				structure: { value: 3, max: 4 },
				stress: { value: 2, max: 4 },
				speed: 4,
				sens: 2,
				eva: 10,
				edef: 9
			}
		},
		{ name: 'npc 1', hidden: true },
		{ name: 'npc 2', hidden: true },
		{ name: 'npc 3', hidden: true }
	];

	let selectedName = $state('mech 3');
	const selected = $derived(roster.find((u) => u.name === selectedName) ?? roster[0]);

	let reactionOpen = $state(false);
</script>

<div class="shell">
	<div class="map">
		<HexMap {selectedName} onUnitClick={(name: string) => (selectedName = name)} />
	</div>

	<ActionsView />
	<StatsView name={selected.name} stats={selected.stats} hidden={selected.hidden} />

	<Dock onReact={() => (reactionOpen = true)} />

	{#if reactionOpen}
		<ReactionPop onAnswer={() => (reactionOpen = false)} />
	{/if}

	<Rightbar />
</div>

<style>
	/* Layout shell: owns only the shared geometry every block positions
	   itself against. */
	.shell {
		--stats-h: 248px;
		--stats-w: 280px;
		--rightbar-w: 400px;
		position: relative;
		height: 100vh;
		overflow: hidden;
	}

	/* Full-bleed map surface; everything else floats above it. */
	.map {
		position: absolute;
		inset: 0;
	}
</style>
