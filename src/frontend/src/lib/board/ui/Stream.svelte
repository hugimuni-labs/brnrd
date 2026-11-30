<script lang="ts">
	// The stream of everything (board-focus design, the desktop): with nothing waiting and nothing picked, the
	// middle is the recent past as one line of time, each thread a band. A name opens its thread; a mark opens its
	// letter or wish. stream.ts lays it out; this only draws it.
	import { board } from './board.svelte.ts';
	import { stream, STREAM_MARK } from '../stream.ts';
	import Mark from '../../Mark.svelte';
	let { order, now }: { order: string[]; now: number } = $props();
	const b = board();
	const s = $derived(stream(order, b.letters, b.model?.wishes ?? [], now));
	const pct = (x: number) => `${(x * 100).toFixed(3)}%`;
	const hhmm = (at: string) => at.slice(11, 16) + 'Z';
</script>

<section class="stream" aria-label="Everything, by time">
	<header class="st-head">
		nothing waits for you · {s.span === 24
			? 'the last day'
			: s.span === 1
				? 'the last hour'
				: `the last ${s.span} hours`}, each thread a band
	</header>
	<div class="st-axis" aria-hidden="true">
		{#each s.ticks as t, i (i)}<span style:left={pct(t.x)}>{t.label}</span>{/each}
	</div>
	{#if !s.bands.length}<div class="st-empty">nothing moved in the last day</div>{/if}
	<ol class="st-bands">
		{#each s.bands as band (band.id)}
			<li data-band={band.id} style:--lanes={band.lanes}>
				<button type="button" class="st-name" onclick={() => b.go(band.id)}
					>{band.id === 'inbox' ? 'conversation' : band.id}</button
				>
				<div class="st-line">
					{#each s.ticks as t, i (i)}<i class="st-tick" style:left={pct(t.x)}></i>{/each}
					{#each band.marks as m (m.kind + m.ref + m.at)}<button
							type="button"
							class="st-mark {m.kind}"
							data-ref={m.ref}
							style:left={pct(m.x)}
							style:--lane={m.lane}
							title="{hhmm(m.at)} {m.title}"
							onclick={() => b.openThing(m.ref)}
							><Mark m={STREAM_MARK[m.kind]} title={m.title} /></button
						>{/each}
				</div>
			</li>
		{/each}
	</ol>
</section>
