<script lang="ts">
	import MechModal from './MechModal.svelte';
	import popoutIcon from '#lib/assets/popout.svg';
	import type { MechStats, StatPair } from './stats';

	/** Blockout stat block for the bottom-left panel. Units marked hidden
	    (NPCs) render grey bars with ??? values and get no pop-out button. */

	let {
		name,
		stats,
		hidden = false
	}: { name: string; stats?: MechStats; hidden?: boolean } = $props();

	let modalOpen = $state(false);

	function fill({ value, max }: StatPair): string {
		return `${Math.round((value / max) * 100)}%`;
	}

	// Display model: strings for values, widths for bar fills, and a grey
	// flag for hidden units.
	const view = $derived.by(() => {
		if (hidden || !stats) {
			return {
				grey: true,
				hp: '???',
				heat: '???',
				structure: '???',
				stress: '???',
				speed: '???',
				sens: '???',
				eva: '???',
				edef: '???',
				hpW: '100%',
				heatW: '100%',
				structW: '100%',
				stressW: '100%'
			};
		}
		return {
			grey: false,
			hp: `${stats.hp.value}/${stats.hp.max}`,
			heat: `${stats.heat.value}/${stats.heat.max}`,
			structure: `${stats.structure.value}/${stats.structure.max}`,
			stress: `${stats.stress.value}/${stats.stress.max}`,
			speed: `${stats.speed}`,
			sens: `${stats.sens}`,
			eva: `${stats.eva}`,
			edef: `${stats.edef}`,
			hpW: fill(stats.hp),
			heatW: fill(stats.heat),
			structW: fill(stats.structure),
			stressW: fill(stats.stress)
		};
	});
</script>

<div class="stats">
	<div class="head">
		<span class="mech-img" title="placeholder mech image"></span>
		<span class="head-name">{name}</span>
		{#if !hidden}
			<button class="popout" title="Pop out mech sheet" onclick={() => (modalOpen = true)}>
				<img src={popoutIcon} alt="" />
			</button>
		{/if}
	</div>

	<div class="row bar-row">
		<span class="key">HP</span>
		<div class="bar"><div class="fill hp" class:unknown={view.grey} style="width: {view.hpW}"></div></div>
		<span class="num" class:unknown={view.grey}>{view.hp}</span>
	</div>

	<div class="row bar-row">
		<span class="key">HEAT</span>
		<div class="bar"><div class="fill heat" class:unknown={view.grey} style="width: {view.heatW}"></div></div>
		<span class="num" class:unknown={view.grey}>{view.heat}</span>
	</div>

	<div class="row pair-row">
		<div class="gauge">
			<div class="gauge-head">
				<span class="key">STRUCTURE</span>
				<span class="num" class:unknown={view.grey}>{view.structure}</span>
			</div>
			<div class="bar"><div class="fill" class:unknown={view.grey} style="width: {view.structW}"></div></div>
		</div>
		<div class="gauge">
			<div class="gauge-head">
				<span class="key">STRESS</span>
				<span class="num" class:unknown={view.grey}>{view.stress}</span>
			</div>
			<div class="bar"><div class="fill" class:unknown={view.grey} style="width: {view.stressW}"></div></div>
		</div>
	</div>

	<div class="row pair-row">
		<div class="plain"><span class="key">SPEED</span><span class="num" class:unknown={view.grey}>{view.speed}</span></div>
		<div class="plain"><span class="key">SENS</span><span class="num" class:unknown={view.grey}>{view.sens}</span></div>
	</div>

	<div class="row pair-row">
		<div class="plain"><span class="key">EVA</span><span class="num" class:unknown={view.grey}>{view.eva}</span></div>
		<div class="plain"><span class="key">EDEF</span><span class="num" class:unknown={view.grey}>{view.edef}</span></div>
	</div>
</div>

{#if modalOpen && stats}
	<MechModal {name} {stats} onClose={() => (modalOpen = false)} />
{/if}

<style>
	.stats {
		position: absolute;
		left: 0;
		bottom: 0;
		width: var(--stats-w);
		height: var(--stats-h);
		background: var(--panel);
		border-top: 1px solid var(--line);
		border-right: 1px solid var(--line);
	}

	.head {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 8px 12px;
		border-bottom: 1px solid var(--line-soft);
	}

	.head-name {
		flex: 1;
		font-size: 13px;
		color: var(--text);
	}

	.mech-img {
		width: 28px;
		height: 28px;
		flex: none;
		border: 1px solid var(--line);
		background:
			repeating-linear-gradient(45deg, var(--accent-dim) 0 2px, transparent 2px 5px),
			var(--panel);
	}

	/* Pop-out toggle in the panel's top-right corner. */
	.popout {
		display: grid;
		place-items: center;
		width: 24px;
		height: 24px;
		padding: 0;
		color: var(--dim);
		background: none;
		border: 1px solid transparent;
	}

	.popout:hover {
		color: var(--text);
		background: var(--panel-hi);
		border-color: var(--line);
		cursor: pointer;
	}

	.popout img {
		display: block;
		width: 12px;
		height: 12px;
	}

	.row {
		padding: 10px 12px;
		border-bottom: 1px solid var(--line-soft);
	}

	.row:last-child {
		border-bottom: none;
	}

	.bar-row {
		display: grid;
		grid-template-columns: 44px 1fr auto;
		gap: 10px;
		align-items: center;
	}

	.pair-row {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 12px;
		align-items: center;
	}

	.gauge {
		display: grid;
		gap: 4px;
	}

	.gauge-head,
	.plain {
		display: flex;
		justify-content: space-between;
		gap: 6px;
	}

	.key {
		font-size: 12px;
		letter-spacing: 0.06em;
		color: var(--dim);
	}

	.num {
		font-size: 13px;
		color: var(--text);
	}

	.num.unknown {
		color: var(--dim);
	}

	.bar {
		height: 10px;
		background: var(--line-soft);
	}

	.fill {
		height: 100%;
		background: var(--accent);
	}

	.fill.hp {
		background: var(--down);
	}

	.fill.heat {
		background: var(--heat);
	}

	.fill.unknown {
		background: var(--dim);
	}
</style>
