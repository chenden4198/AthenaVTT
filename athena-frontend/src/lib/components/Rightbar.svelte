<script lang="ts">
	import ActivationsView from './ActivationsView.svelte';

	// Example combat-log feed: turn markers, actions with roll/damage
	// lines, and system flavour text. Newest entry sits at the bottom.

	type Tab = 'log' | 'activations';

	const tabs: { id: Tab; label: string }[] = [
		{ id: 'log', label: 'LOG' },
		{ id: 'activations', label: 'ACTIVATIONS' }
	];

	let activeTab = $state<Tab>('log');

	type Die = 'd20' | 'd6';

	type Token =
		| { t: 'die'; die: Die; n: number; neg?: boolean }
		| { t: 'mod'; n: number }
		| { t: 'armour'; n: number };

	type RollLine = {
		t: 'roll';
		who: string;
		tokens: Token[];
		total: number;
		compare?: { against: string; value: number; hit: boolean };
		outcome?: { text: string; good: boolean };
		dmg?: boolean;
	};

	type Line = RollLine | { t: 'divider' };

	type Entry =
		| { t: 'turn'; text: string }
		| { t: 'action'; header: string; lines: Line[] }
		| { t: 'system'; header: string; text: string };

	const log: Entry[] = [
		{ t: 'turn', text: 'Mech 2 Activates' },
		{
			t: 'system',
			header: 'Mech 2 uses Core Power',
			text: 'Core Power refills all of their charges.'
		},
		{ t: 'turn', text: 'Mech 2 ends Activation' },
		{ t: 'turn', text: 'NPC 3 Activates' },
		{
			t: 'system',
			header: 'NPC 3 deploys Aegis Shield',
			text: 'NPC 3 deploys an Aegis Shield around them, covering their tile and every adjacent tile (burst 1).'
		},
		{ t: 'turn', text: 'NPC 3 ends Activation' },
		{ t: 'turn', text: 'Mech1 Activates' },
		{
			t: 'action',
			header: 'Mech 1 fires Rifle at NPC 1',
			lines: [
				{
					t: 'roll',
					who: 'NPC1',
					tokens: [
						{ t: 'die', die: 'd20', n: 8 },
						{ t: 'mod', n: 2 }
					],
					total: 10,
					compare: { against: 'EVA', value: 8, hit: true },
					outcome: { text: 'hit!', good: true }
				},
				{ t: 'divider' },
				{
					t: 'roll',
					who: 'NPC1',
					tokens: [
						{ t: 'die', die: 'd6', n: 4 },
						{ t: 'armour', n: 1 }
					],
					total: 3,
					dmg: true
				}
			]
		},
		{
			t: 'system',
			header: 'Mech 1 uses armour boost',
			text: 'Armour Boost is a test system that just increases your armour by 1 until your next turn.'
		},
		{ t: 'turn', text: 'Mech1 ends Activation' },
		{ t: 'turn', text: 'NPC 2 Activates' },
		{
			t: 'action',
			header: 'NPC 2 fires explosive cannon at Mech 2 and Mech 3',
			lines: [
				{
					t: 'roll',
					who: 'Mech 2',
					tokens: [
						{ t: 'die', die: 'd20', n: 19 },
						{ t: 'mod', n: 1 }
					],
					total: 20,
					compare: { against: 'EVA', value: 12, hit: true },
					outcome: { text: 'crit!', good: true }
				},
				{
					t: 'roll',
					who: 'Mech 3',
					tokens: [
						{ t: 'die', die: 'd20', n: 2 },
						{ t: 'die', die: 'd6', n: 2, neg: true },
						{ t: 'mod', n: 1 }
					],
					total: 1,
					compare: { against: 'EVA', value: 16, hit: false },
					outcome: { text: 'miss', good: false }
				},
				{ t: 'divider' },
				{
					t: 'roll',
					who: 'Mech 2',
					tokens: [
						// Flat damage, not a die roll — intentionally no d6 chip.
						{ t: 'mod', n: 8 },
						{ t: 'armour', n: 1 }
					],
					total: 7,
					dmg: true
				}
			]
		},
		{ t: 'turn', text: 'NPC 2 Ends Activation' }
	];

	let logEl = $state<HTMLDivElement>();

	$effect(() => {
		// Start scrolled to the newest entry, like a chat.
		if (activeTab === 'log' && logEl) {
			logEl.scrollTop = logEl.scrollHeight;
		}
	});

	function opSign(tk: Token): string {
		if (tk.t === 'mod') return tk.n < 0 ? '−' : '+';
		if (tk.t === 'die') return tk.neg ? '−' : '+';
		return '−'; // armour always subtracts
	}
</script>

<aside class="rightbar">
	<div class="tabs" role="tablist" aria-label="Right panel">
		{#each tabs as t (t.id)}
			<button
				type="button"
				class="tab"
				class:active={activeTab === t.id}
				role="tab"
				aria-selected={activeTab === t.id}
				onclick={() => (activeTab = t.id)}
			>
				{t.label}
			</button>
		{/each}
	</div>

	{#if activeTab === 'log'}
		<div class="log" bind:this={logEl} role="tabpanel">
			{#each log as entry, i (i)}
				{#if entry.t === 'turn'}
					<div class="turn">
						<span class="mech-img" title="placeholder mech image"></span>
						<span class="turn-text">{entry.text}</span>
					</div>
				{:else if entry.t === 'action'}
					<div class="card">
						<div class="card-head">{entry.header}</div>
						{#each entry.lines as line, j (j)}
							{#if line.t === 'divider'}
								<div class="divider"></div>
							{:else}
								<div class="roll-line">
									<span class="who">{line.who}</span>
									<span class="sep"></span>
									{#each line.tokens as tk, k (k)}
										{#if k > 0}<span class="op">{opSign(tk)}</span>{/if}
										{#if tk.t === 'die'}
											<span class="chip {tk.die}"><span class="num">{tk.n}</span></span>
										{:else if tk.t === 'armour'}
											<span class="chip shield"><span class="num">{tk.n}</span></span>
										{:else}
											<span class="num plain">{Math.abs(tk.n)}</span>
										{/if}
									{/each}
									<span class="op">=</span>
									<span class="num total" class:dmg={line.dmg}>{line.total}</span>
									{#if line.compare}
										<span class="cmp">
											{line.compare.hit ? '>' : '<'}
											{line.compare.against}
											{line.compare.value}
										</span>
									{/if}
									{#if line.outcome}
										<span class="sep"></span>
										<span
											class="outcome"
											class:good={line.outcome.good}
											class:bad={!line.outcome.good}
											class:crit={line.outcome.text === 'crit!'}
										>
											{line.outcome.text}
										</span>
									{/if}
									{#if line.dmg}<span class="dmg-unit">dmg</span>{/if}
								</div>
							{/if}
						{/each}
					</div>
				{:else}
					<div class="card">
						<div class="card-head">{entry.header}</div>
						<p class="sys-text">{entry.text}</p>
					</div>
				{/if}
			{/each}
		</div>
	{:else}
		<ActivationsView />
	{/if}
</aside>

<style>
	.rightbar {
		position: absolute;
		top: 0;
		right: 0;
		bottom: 0;
		width: var(--rightbar-w);
		display: flex;
		flex-direction: column;
		background: var(--panel-hi);
		border-left: 1px solid var(--line);
	}

	.tabs {
		display: flex;
		flex: none;
		border-bottom: 1px solid var(--line);
	}

	.tab {
		flex: 1;
		height: 34px;
		padding: 0 10px;
		font-size: 12px;
		letter-spacing: 0.08em;
		color: var(--dim);
		background: var(--panel-hi);
		border: none;
		border-bottom: 2px solid transparent;
		border-radius: 0;
	}

	.tab + .tab {
		border-left: 1px solid var(--line-soft);
	}

	.tab:hover {
		color: var(--text);
		background: var(--panel);
		cursor: pointer;
	}

	.tab.active {
		color: var(--text);
		background: var(--panel);
		border-bottom-color: var(--accent);
	}

	.log {
		flex: 1;
		overflow-y: auto;
		padding: 8px;
		scrollbar-width: thin;
		scrollbar-color: var(--line) transparent;
	}

	.log::-webkit-scrollbar {
		width: 8px;
	}

	.log::-webkit-scrollbar-thumb {
		background: var(--line);
	}

	/* Turn markers: mech image + one line, no body text. */
	.turn {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 2px 4px;
		margin: 2px 0 8px;
	}

	.turn-text {
		font-size: 13px;
		color: var(--text);
	}

	.mech-img {
		width: 28px;
		height: 28px;
		flex: none;
		border: 1px solid var(--line);
		background:
			repeating-linear-gradient(45deg, var(--accent-dim) 0 2px, transparent 2px 5px), var(--panel);
	}

	/* Chat-style cards for actions and systems. */
	.card {
		background: var(--panel);
		border: 1px solid var(--line-soft);
		padding: 10px 12px;
		margin-bottom: 8px;
	}

	.card-head {
		font-size: 13px;
		color: var(--text);
	}

	.sys-text {
		margin: 4px 0 0;
		font-size: 12px;
		line-height: 1.5;
		color: var(--dim);
	}

	.divider {
		height: 1px;
		background: var(--line-soft);
		margin: 6px 0;
	}

	/* Roll / damage lines. */
	.roll-line {
		margin-top: 6px;
		font-size: 13px;
		line-height: 26px;
		color: var(--text);
	}

	.who {
		color: var(--dim);
	}

	/* Vertical line used where a colon would sit. */
	.sep {
		display: inline-block;
		width: 1px;
		height: 14px;
		margin: 0 6px;
		vertical-align: middle;
		background: var(--line);
	}

	.op {
		margin: 0 4px;
		color: var(--dim);
	}

	.cmp {
		margin-left: 4px;
		color: var(--dim);
	}

	.num {
		font-size: 13px;
		color: var(--text);
	}

	.num.total.dmg {
		color: var(--down);
	}

	.dmg-unit {
		margin-left: 3px;
		color: var(--down);
	}

	.outcome.good {
		color: var(--up);
	}

	.outcome.bad {
		color: var(--down);
	}

	.outcome.crit {
		padding: 0 4px;
		background: var(--accent);
		color: #ffffff;
	}

	/* Dice / armour chips: the glyph sits behind the number. */
	.chip {
		display: inline-grid;
		place-items: center;
		position: relative;
		width: 26px;
		height: 24px;
		margin: 0 2px;
		vertical-align: middle;
		background: var(--line-soft);
	}

	.chip .num {
		position: relative;
		z-index: 1;
		font-size: 12px;
	}

	/* d20: regular pointy-top hexagon. */
	.chip.d20 {
		width: 22px;
		height: 26px;
		clip-path: polygon(50% 0, 100% 25%, 100% 75%, 50% 100%, 0 75%, 0 25%);
	}

	/* d6: square. */
	.chip.d6 {
		width: 20px;
		height: 20px;
		border: 1px solid var(--line);
	}

	/* Armour: shield. */
	.chip.shield {
		width: 22px;
		clip-path: polygon(0 15%, 50% 0, 100% 15%, 100% 60%, 50% 100%, 0 60%);
	}
</style>
