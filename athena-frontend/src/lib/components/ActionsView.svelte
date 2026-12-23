<script lang="ts">
	// Gameplay-adjacent macros for the left rail. The strip wraps at
	// MACROS_PER_COLUMN and grows 1-3 icon columns wide. Keep this in sync
	// with the :nth-child hairline rules below.
	const MACROS_PER_COLUMN = 3;
	const macros = [
		{ id: 'measure', tag: 'MS', name: 'Measure distance' },
		{ id: 'path', tag: 'MP', name: 'Movement path' },
		{ id: 'los', tag: 'LS', name: 'Line of sight' },
		{ id: 'ping', tag: 'PN', name: 'Ping' }
	];

	const macroCols = Math.min(Math.ceil(macros.length / MACROS_PER_COLUMN), 3);
</script>

<!-- Thin strip of macro icons, attached to the top of the stats view and
     growing upward. Never reaches the top of the screen. -->
<aside class="actions-view" style="grid-template-columns: repeat({macroCols}, 40px)">
	{#each macros as m (m.id)}
		<button class="macro" title={m.name}>{m.tag}</button>
	{/each}
</aside>

<style>
	.actions-view {
		position: absolute;
		left: 0;
		bottom: var(--stats-h);
		display: grid;
		grid-auto-flow: column;
		grid-template-rows: repeat(3, 40px);
		background: var(--panel);
		border-top: 1px solid var(--line);
		border-right: 1px solid var(--line);
		border-left: 1px solid var(--line);
	}

	.macro {
		display: grid;
		place-items: center;
		padding: 0;
		font-size: 13px;
		letter-spacing: 0.05em;
		color: var(--dim);
		background: none;
		border: none;
	}

	.macro:hover {
		background: var(--panel-hi);
		color: var(--text);
		cursor: pointer;
	}

	/* Internal hairlines (3 = MACROS_PER_COLUMN). */
	.macro:nth-child(3n + 2),
	.macro:nth-child(3n + 3) {
		border-top: 1px solid var(--line-soft);
	}

	.macro:nth-child(3n + 1):not(:first-child) {
		border-left: 1px solid var(--line-soft);
	}
</style>
