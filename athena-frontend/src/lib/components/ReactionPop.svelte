<script lang="ts">
	// `use` reports whether the reaction was confirmed or ignored.
	let { onAnswer }: { onAnswer: (use: boolean) => void } = $props();
</script>

<!-- Reaction prompt, attached to the rightbar and the top of the screen. -->
<div class="reaction-pop">
	<p class="pop-text">
		Do you want to use <span class="pop-key">REACTION</span> on <span class="pop-key">MECH</span>?
	</p>
	<div class="pop-actions">
		<button class="pop-btn primary" onclick={() => onAnswer(true)}>USE</button>
		<button class="pop-btn" onclick={() => onAnswer(false)}>IGNORE</button>
	</div>
</div>

<style>
	.reaction-pop {
		position: absolute;
		top: 0;
		right: var(--rightbar-w);
		width: 280px;
		padding: 12px;
		background: var(--panel);
		border-left: 1px solid var(--line);
		border-bottom: 1px solid var(--line);
	}

	.pop-text {
		margin: 0 0 10px;
		font-size: 13px;
		line-height: 1.5;
		color: var(--text);
	}

	.pop-key {
		color: var(--accent);
	}

	.pop-actions {
		display: flex;
		gap: 8px;
	}

	.pop-btn {
		flex: 1;
		height: 32px;
		font-size: 13px;
		letter-spacing: 0.08em;
		color: var(--dim);
		background: var(--panel-hi);
		border: 1px solid var(--line);
	}

	.pop-btn:hover {
		color: var(--text);
		border-color: var(--dim);
		cursor: pointer;
	}

	.pop-btn.primary {
		color: #ffffff;
		background: var(--accent);
		border-color: var(--accent);
	}

	.pop-btn.primary:hover {
		color: #ffffff;
		filter: brightness(1.12);
	}
</style>
