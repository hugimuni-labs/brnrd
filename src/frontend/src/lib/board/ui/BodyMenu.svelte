<script lang="ts">
	import { type Snippet, tick } from 'svelte';
	import { awakeWords, switchChoices } from '../composerSwitch.ts';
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
	let shift = $state(0);
	let menu: HTMLDivElement | undefined = $state();
	let more = $state(false);
	const current = $derived(b.bodyChoices.find((x) => x.choice === awake.body));
	const choices = $derived(
		switchChoices(
			[...(b.model?.bodies?.choices ?? []), ...Object.keys(b.model?.bodies?.unavailable ?? {})],
			b.model?.fuel,
			b.model?.bodies?.models,
			b.model?.bodies?.unavailable
		).sort(
			(a, b) =>
				Number(b.runnable) - Number(a.runnable) ||
				Number(b.group === current?.group) - Number(a.group === current?.group) ||
				Number(a.group?.startsWith('API') ?? false) - Number(b.group?.startsWith('API') ?? false) ||
				(a.group ?? '').localeCompare(b.group ?? '') ||
				(a.why ?? '').localeCompare(b.why ?? '')
		)
	);
	function overflow() {
		more = !!menu && menu.scrollHeight > menu.clientHeight + menu.scrollTop + 2;
	}

	function fit() {
		const box = trigger?.getBoundingClientRect();
		if (!box) return;
		// A trigger near the right edge keeps the menu's full width: the menu moves left instead.
		width = Math.max(0, Math.min(300, window.innerWidth - 16));
		shift = Math.min(0, window.innerWidth - 8 - width - box.left);
		height = Math.max(0, window.innerHeight - box.bottom - 12);
	}
	async function toggle() {
		if (!pressed) fit();
		pressed = !pressed;
		await tick();
		overflow();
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
			{current?.label || awake.body || 'body'}
		{/if}
	</button>
	{#if pressed}
		<div
			class="body-menu"
			bind:this={menu}
			onscroll={overflow}
			role="menu"
			aria-label={`Switch the body on ${thread}`}
			style:width={width + 'px'}
			style:left={shift + 'px'}
			style:max-height={height + 'px'}
		>
			{#if more}<small class="scroll-hint">Scroll for more models</small>{/if}
			{#each choices as item, i (item.choice)}
				{#if i === 0 || item.group !== choices[i - 1].group || item.runnable !== choices[i - 1].runnable || item.why !== choices[i - 1].why}
					<div class="tank">
						<strong>{item.runnable ? item.group : 'Cannot run · ' + item.group}</strong><small
							>{item.runnable
								? item.fuel
								: item.why === 'unproven'
									? 'Availability unknown'
									: item.why === 'dry'
										? 'No fuel available'
										: item.why}</small
						>
					</div>
				{/if}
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
					<span
						>{item.label}{#if item.choice === awake.body}
							<strong class="current">current</strong>{/if}</span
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
		display: block;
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
		overflow-wrap: normal;
		word-break: normal;
		text-align: left;
		cursor: pointer;
	}
	.current {
		margin-left: 0.5em;
	}
	.body-choice:hover:not(:disabled) {
		background: #f3efe8;
	}
	.body-choice:disabled {
		color: #777;
		cursor: default;
	}
	.tank {
		padding: 8px;
		border-top: 1px solid #ddd;
		display: grid;
		gap: 3px;
		font-size: 12px;
	}
	.scroll-hint {
		position: sticky;
		top: 0;
		background: white;
		padding: 5px 8px;
	}
	small {
		color: #666;
		font-size: 10px;
	}
</style>
