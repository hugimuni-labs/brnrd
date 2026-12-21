<script lang="ts">
	import type { Snippet } from 'svelte';
	import { awakeWords } from '../composerSwitch.ts';
	import { board } from './board.svelte.ts';

	let { thread, title, children }: { thread: string; title?: string; children?: Snippet } =
		$props();
	const b = board();
	const seat = $derived(b.model?.threads.find((item) => item.id === thread));
	const awake = $derived(
		awakeWords({ seat: seat?.seat, strands: seat?.strands, fuel: b.model?.fuel })
	);
	let anchor: HTMLSpanElement | undefined = $state();
	let trigger: HTMLButtonElement | undefined = $state();
	let pressed = $state(false);
	let width = $state(300);
	let height = $state(280);

	function fit() {
		const box = trigger?.getBoundingClientRect();
		if (!box) return;
		width = Math.max(0, Math.min(300, window.innerWidth - box.left - 8));
		height = Math.max(0, Math.min(280, window.innerHeight - box.bottom - 8));
	}
	function toggle() {
		if (!pressed) fit();
		pressed = !pressed;
	}
	function outside(event: PointerEvent) {
		if (pressed && event.target instanceof Node && !anchor?.contains(event.target)) pressed = false;
	}
	function escape(event: KeyboardEvent) {
		if (!pressed || event.key !== 'Escape') return;
		event.preventDefault();
		event.stopImmediatePropagation();
		pressed = false;
		trigger?.focus();
	}
</script>

<svelte:window onpointerdown={outside} onkeydowncapture={escape} onresize={fit} />

<span class="body-switch" bind:this={anchor}>
	<button
		type="button"
		class="body-trigger"
		bind:this={trigger}
		aria-label={`Change the body on ${thread}`}
		aria-haspopup="menu"
		aria-expanded={pressed}
		title={title || awake.words || `Change the body on ${thread}`}
		disabled={b.enqueuing}
		onclick={toggle}
	>
		{#if children}{@render children()}{:else}
			{awake.body || 'body'}
		{/if}
	</button>
	{#if pressed}
		<div
			class="body-menu"
			role="menu"
			aria-label={`Switch the body on ${thread}`}
			style:width={width + 'px'}
			style:max-height={height + 'px'}
		>
			{#each b.bodyChoices as item (item.choice)}
				<button
					type="button"
					role="menuitem"
					class="body-choice"
					data-choice={item.choice}
					disabled={!item.runnable || b.enqueuing}
					onclick={() => {
						pressed = false;
						void b.switchBody(thread, item.choice);
					}}
				>
					<span>{item.choice}</span><small
						>{item.runnable ? item.fuel : `cannot run: ${item.why ?? 'unproven'}`}</small
					>
				</button>
			{/each}
		</div>
	{/if}
</span>

<style>
	.body-switch {
		position: relative;
		display: inline-flex;
		max-width: 100%;
		min-width: 0;
		vertical-align: middle;
	}
	.body-switch:has(.body-menu) {
		z-index: 60;
	}
	.body-trigger {
		min-width: 0;
		padding: 2px 6px;
		border: 1px solid #bbb;
		background: #fff;
		color: #444;
		font: inherit;
		font-size: 11px;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		cursor: pointer;
	}
	.body-trigger[aria-expanded='true'] {
		background: #222;
		border-color: #222;
		color: #fff;
	}
	.body-trigger[aria-expanded='true'] :global(.seat-who) {
		color: inherit;
	}
	.body-menu {
		position: absolute;
		top: calc(100% + 4px);
		left: 0;
		display: flex;
		flex-direction: column;
		overflow: auto;
		border: 1px solid #bbb;
		background: #fff;
		box-shadow: 0 4px 16px rgb(0 0 0 / 0.18);
	}
	.body-choice {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: 8px;
		padding: 6px 8px;
		border: 0;
		background: transparent;
		color: #222;
		font: inherit;
		font-size: 12px;
		white-space: normal;
		overflow-wrap: anywhere;
		text-align: left;
		cursor: pointer;
	}
	.body-choice:hover:not(:disabled) {
		background: #f3efe8;
	}
	.body-choice:disabled {
		color: #777;
		cursor: default;
	}
	small {
		color: #666;
		font-size: 10px;
	}
</style>
