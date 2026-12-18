<script lang="ts">
	// The fuel strip: one bar per shell, the 5h window or else the week, sticky at the top of
	// the cloud board. Quiet while every shell is healthy; promoted (warm border)
	// the moment a shell is low or dry. Promotion does not change the height: the
	// booth crop of a header must not jump. Tapping a shell opens its cores, and
	// picking a core sets the body the composer sends with.
	import {
		barGauge,
		fuelAge,
		fuelPromoted,
		keyFuelFill,
		keyFuelWords,
		resetsIn,
		shellLow,
		type LoomShell
	} from './loomSnapshot.ts';
	import { STATUS_BURNING, STATUS_SPENT } from './statusPalette.ts';
	import FuelMarks from './FuelMarks.svelte';

	let {
		fuel,
		body = $bindable(),
		now
	}: { fuel: LoomShell[]; body: string | null; now: number } = $props();

	let open = $state<string | null>(null);
	let promoted = $derived(fuelPromoted(fuel));
	let opened = $derived(fuel.find((s) => s.shell === open) ?? null);
</script>

<div
	class="sticky top-0 z-40 -mx-5 border-b border-stone-800/70 bg-[#0c0906]/88 px-5 py-2 backdrop-blur sm:-mx-6 sm:px-6"
	style="--fuel-ink:#e7e5e4;--fuel-dim:#a8a29e{promoted ? `;border-color:${STATUS_BURNING}` : ''}"
	data-testid="fuel-strip"
	data-promoted={promoted ? 'true' : 'false'}
>
	<div class="flex flex-nowrap items-stretch gap-2 overflow-x-auto pb-1" data-testid="fuel-scroll">
		{#each fuel as shell (shell.shell)}
			{@const low = shellLow(shell)}
			{@const binding = barGauge(shell.gauges)}
			{@const age = fuelAge(shell.read_at, now, shell.state === 'stale')}
			{@const key = shell.tank === 'key'}
			{@const keyFill = keyFuelFill(shell.spent_usd, shell.cap_usd)}
			<button
				type="button"
				class="min-w-max shrink-0 border border-stone-800 bg-stone-900/30 px-2.5 py-1.5 text-left font-mono"
				style:border-color={open === shell.shell ? STATUS_BURNING : low ? STATUS_SPENT : undefined}
				aria-expanded={open === shell.shell}
				aria-label={`${shell.shell} ${key ? 'spent' : (binding?.window ?? 'fuel')}`}
				title={shell.reason ?? (shell.state === 'error' ? shell.error : undefined)}
				data-shell={shell.shell}
				data-low={low ? 'true' : 'false'}
				data-bar={binding?.window ?? ''}
				onclick={() => (open = open === shell.shell ? null : shell.shell)}
			>
				<span class="flex items-baseline justify-between gap-2">
					<span class="truncate text-[11px] tracking-wide text-stone-200">{shell.shell}</span>
					{#if age}
						<span class="text-[10px] tracking-wider text-ink-mute" title="reading age">{age}</span>
					{/if}
					{#if shell.state === 'credits'}
						<span class="text-[10px] tracking-wider text-ink-mute">on credits</span>
					{:else if shell.state === 'dry'}
						<span class="text-[10px] tracking-wider uppercase" style:color={STATUS_BURNING}
							>dry</span
						>
					{:else if shell.state === 'stale'}
						<span
							class="text-[10px] tracking-wider text-ink-mute uppercase"
							title="read before its last reset or a failed probe">stale</span
						>
					{:else if shell.state === 'unmetered'}
						<span class="text-[10px] tracking-wider text-ink-mute">no usage readout</span>
					{:else if shell.state === 'error'}
						<span class="text-[10px] tracking-wider uppercase" style:color={STATUS_SPENT}
							>{shell.error && shell.error !== 'fails' ? shell.error : 'quota unavailable'}</span
						>
					{:else if low}
						<span class="text-[10px] tracking-wider uppercase" style:color={STATUS_BURNING}
							>low</span
						>
					{/if}
				</span>
				{#if key}
					<span class="fuel-marks flex items-center gap-1.5 font-mono text-[11px]">
						{#if keyFill !== null}
							<span
								class="fuel-track relative block h-1.5 w-16 bg-stone-700"
								role="img"
								aria-label={`key spend ${keyFuelWords(shell.spent_usd, shell.cap_usd)}`}
							>
								<span
									class="fuel-fill absolute top-0 bottom-0 left-0"
									style:width={`${keyFill}%`}
									style:background={shell.state === 'dry' ? STATUS_SPENT : STATUS_BURNING}
								></span>
							</span>
						{/if}
						<span class="text-ink-mute">{keyFuelWords(shell.spent_usd, shell.cap_usd)}</span>
						{#if shell.resets_at}
							<span class="text-ink-mute">resets {resetsIn(shell.resets_at, now)}</span>
						{/if}
					</span>
				{:else}
					<FuelMarks gauges={shell.gauges} {now} share={shell.initiative_share} />
				{/if}
			</button>
		{/each}
	</div>

	{#if opened}
		<div class="mt-2 flex flex-wrap items-center gap-1.5 font-mono text-[11px]" data-testid="cores">
			{#if opened.tank === 'key'}
				<span class="text-ink-mute"
					>key tank · {keyFuelWords(opened.spent_usd, opened.cap_usd)}</span
				>
				{#if opened.resets_at}
					<span class="text-ink-mute">· resets {resetsIn(opened.resets_at, now)}</span>
				{/if}
			{:else}
				<span class="text-ink-mute">{opened.shell} cores</span>
				{#each opened.cores ?? [] as core (core)}
					{@const choice = `${opened.shell}/${core}`}
					<button
						type="button"
						class="border border-stone-700 px-2 py-1 text-stone-300 transition-colors"
						style:border-color={body === choice ? STATUS_BURNING : undefined}
						style:color={body === choice ? STATUS_BURNING : undefined}
						aria-pressed={body === choice}
						onclick={() => {
							body = choice;
							open = null;
						}}
					>
						{core}
					</button>
				{:else}
					<span class="text-ink-mute">none reported</span>
				{/each}
				{#each (opened.gauges ?? []).filter((g) => g.resets_at) as gauge (gauge.window)}
					<span class="text-ink-mute">· {gauge.window} resets {resetsIn(gauge.resets_at, now)}</span
					>
				{/each}
			{/if}
		</div>
	{/if}
</div>
