<script lang="ts">
	// Mock activation tracker for the right panel's Activations tab.
	// Used activations stay in activation order; remaining ones list
	// player mechs first, then NPCs.

	type Side = 'mech' | 'npc';
	type State = 'used' | 'active' | 'waiting';
	type DiamondState = 'used' | 'ready' | 'playing' | 'enemy';

	type Activation = {
		name: string;
		side: Side;
		state: State;
		activations?: number;
		spent?: number;
	};

	const used: Activation[] = [
		{ name: 'npc 2', side: 'npc', state: 'used' },
		{ name: 'mech 1', side: 'mech', state: 'used' }
	];

	const active: Activation = { name: 'mech 3', side: 'mech', state: 'active' };

	const unusedMechs: Activation[] = [{ name: 'mech 2', side: 'mech', state: 'waiting' }];

	const unusedNpcs: Activation[] = [
		{ name: 'npc 1', side: 'npc', state: 'waiting' },
		{ name: 'npc 3', side: 'npc', state: 'waiting', activations: 2, spent: 1 }
	];

	const unused: Activation[] = [...unusedMechs, ...unusedNpcs];

	// Green = friendly mech yet to activate, blue = currently playing,
	// red = enemy, muted = already used up.
	function diamonds(a: Activation): DiamondState[] {
		const total = a.activations ?? 1;
		if (a.state === 'used') return Array<DiamondState>(total).fill('used');
		const spentCount = a.spent ?? 0;
		const remainingState: DiamondState =
			a.side === 'npc' ? 'enemy' : a.state === 'active' ? 'playing' : 'ready';
		return Array.from({ length: total }, (_, i) => (i < spentCount ? 'used' : remainingState));
	}

	function diamondLabel(d: DiamondState): string {
		switch (d) {
			case 'used':
				return 'Activation used';
			case 'playing':
				return 'Currently playing';
			case 'enemy':
				return 'Enemy';
			default:
				return 'Yet to activate';
		}
	}
</script>

{#snippet activationRow(a: Activation)}
	<div class="row" class:used={a.state === 'used'}>
		<span class="actor-icon" class:npc={a.side === 'npc'} title="placeholder actor image"></span>
		<span class="actor-name">{a.name}</span>
		<span class="diamonds">
			{#each diamonds(a) as d, i (i)}
				<span class="diamond {d}" role="img" title={diamondLabel(d)} aria-label={diamondLabel(d)}
				></span>
			{/each}
		</span>
	</div>
{/snippet}

<div class="activations" role="tabpanel">
	{#each used as a (a.name)}
		{@render activationRow(a)}
	{/each}
	<div class="group-break"></div>
	{@render activationRow(active)}
	<div class="group-break"></div>
	{#each unused as a (a.name)}
		{@render activationRow(a)}
	{/each}
</div>

<style>
	.activations {
		flex: 1;
		min-height: 0;
		overflow-y: auto;
		padding: 4px 8px 8px;
		scrollbar-width: thin;
		scrollbar-color: var(--line) transparent;
	}

	.activations::-webkit-scrollbar {
		width: 8px;
	}

	.activations::-webkit-scrollbar-thumb {
		background: var(--line);
	}

	.group-break {
		height: 1px;
		margin: 8px 4px;
		background: var(--line);
	}

	.row {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 6px 8px;
		margin-bottom: 4px;
		background: var(--panel);
		border: 1px solid var(--line-soft);
	}

	.row.used {
		background: transparent;
	}

	.row.used .actor-name {
		color: var(--dim);
	}

	.row.used .actor-icon {
		opacity: 0.45;
	}

	.actor-icon {
		width: 28px;
		height: 28px;
		flex: none;
		border: 1px solid var(--line);
		background:
			repeating-linear-gradient(45deg, var(--accent-dim) 0 2px, transparent 2px 5px), var(--panel);
	}

	.actor-icon.npc {
		background:
			repeating-linear-gradient(
				45deg,
				color-mix(in srgb, var(--down) 30%, transparent) 0 2px,
				transparent 2px 5px
			),
			var(--panel);
	}

	.actor-name {
		flex: 1;
		font-size: 13px;
		color: var(--text);
	}

	.diamonds {
		display: flex;
		align-items: center;
		gap: 4px;
		flex: none;
	}

	.diamond {
		width: 12px;
		height: 12px;
		flex: none;
		clip-path: polygon(50% 0, 100% 50%, 50% 100%, 0 50%);
		background: var(--line);
	}

	.diamond.ready {
		background: var(--accent);
	}

	.diamond.playing {
		background: var(--heat);
	}

	.diamond.enemy {
		background: var(--down);
	}

	.diamond.used {
		background: var(--line);
	}
</style>
