<script lang="ts">
	import type { MechStats, StatPair } from './stats';

	/** Full-sheet modal: every stat of a single mech. */

	let { name, stats, onClose }: { name: string; stats: MechStats; onClose: () => void } = $props();

	function fill({ value, max }: StatPair): string {
		return `${Math.round((value / max) * 100)}%`;
	}
</script>

<svelte:window onkeydown={(e) => e.key === 'Escape' && onClose()} />

<div class="backdrop">
	<div class="modal">
		<div class="modal-head">
			<span class="mech-img" title="placeholder mech image"></span>
			<span class="modal-name">{name}</span>
			<button class="close" title="Close" onclick={onClose}>✕</button>
		</div>

		<div class="row bar-row">
			<span class="key">HP</span>
			<div class="bar"><div class="fill hp" style="width: {fill(stats.hp)}"></div></div>
			<span class="num">{stats.hp.value}/{stats.hp.max}</span>
		</div>

		<div class="row bar-row">
			<span class="key">HEAT</span>
			<div class="bar"><div class="fill heat" style="width: {fill(stats.heat)}"></div></div>
			<span class="num">{stats.heat.value}/{stats.heat.max}</span>
		</div>

		<div class="row pair-row">
			<div class="gauge">
				<div class="gauge-head">
					<span class="key">STRUCTURE</span>
					<span class="num">{stats.structure.value}/{stats.structure.max}</span>
				</div>
				<div class="bar"><div class="fill" style="width: {fill(stats.structure)}"></div></div>
			</div>
			<div class="gauge">
				<div class="gauge-head">
					<span class="key">STRESS</span>
					<span class="num">{stats.stress.value}/{stats.stress.max}</span>
				</div>
				<div class="bar"><div class="fill" style="width: {fill(stats.stress)}"></div></div>
			</div>
		</div>

		<div class="row quad">
			<div class="plain"><span class="key">SPEED</span><span class="num">{stats.speed}</span></div>
			<div class="plain"><span class="key">SENS</span><span class="num">{stats.sens}</span></div>
			<div class="plain"><span class="key">EVA</span><span class="num">{stats.eva}</span></div>
			<div class="plain"><span class="key">EDEF</span><span class="num">{stats.edef}</span></div>
		</div>
	</div>
</div>

<style>
	.backdrop {
		position: fixed;
		inset: 0;
		z-index: 50;
		display: grid;
		place-items: center;
		background: rgba(27, 33, 29, 0.35);
	}

	.modal {
		width: 420px;
		background: var(--panel);
		border: 1px solid var(--line);
	}

	.modal-head {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 8px 12px;
		border-bottom: 1px solid var(--line-soft);
	}

	.modal-name {
		flex: 1;
		font-size: 13px;
		color: var(--text);
	}

	.close {
		display: grid;
		place-items: center;
		width: 24px;
		height: 24px;
		padding: 0;
		color: var(--dim);
		background: none;
		border: 1px solid transparent;
	}

	.close:hover {
		color: var(--text);
		background: var(--panel-hi);
		border-color: var(--line);
		cursor: pointer;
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

	.quad {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 6px 12px;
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
</style>
