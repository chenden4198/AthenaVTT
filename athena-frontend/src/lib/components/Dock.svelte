<script lang="ts">
	let { onReact }: { onReact?: () => void } = $props();

	// Dock actions; the dock is only as wide as these require.
	const actions = [
		{ id: 'move', tag: 'MOVE', name: 'Move' },
		{ id: 'atk', tag: 'ATK', name: 'Attack' },
		{ id: 'ovw', tag: 'OVW', name: 'Overwatch' },
		{ id: 'stab', tag: 'STAB', name: 'Stabilize' },
		{ id: 'skl', tag: 'SKL', name: 'Skill check' },
		{ id: 'react', tag: 'REACT', name: 'Create Reaction' }
	];
</script>

<!-- Thin action strip, centred between the stats view and the rightbar,
     sized to its actions. -->
<section class="dock">
	{#each actions as a (a.id)}
		<button class="dock-btn" title={a.name} onclick={a.id === 'react' ? onReact : undefined}>
			{a.tag}
		</button>
	{/each}
</section>

<style>
	.dock {
		position: absolute;
		/* Horizontal centre of the band between the stats view and the
		   rightbar. */
		left: calc((var(--stats-w) + 100% - var(--rightbar-w)) / 2);
		transform: translateX(-50%);
		bottom: 0;
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 0 8px;
		height: 48px;
		width: max-content;
		background: var(--panel);
		border: 1px solid var(--line);
		border-bottom: none;
	}

	.dock-btn {
		height: 32px;
		padding: 0 14px;
		font-size: 13px;
		letter-spacing: 0.08em;
		color: var(--dim);
		background: var(--panel-hi);
		border: 1px solid var(--line);
	}

	.dock-btn:hover {
		color: var(--text);
		border-color: var(--dim);
		cursor: pointer;
	}
</style>
