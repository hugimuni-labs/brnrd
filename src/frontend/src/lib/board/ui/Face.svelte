<script lang="ts">
	// The resident's face (yours-agreed, "The conversation"): on top of the brnrd chat and at the left of the write box,
	// awake while a body works, quiet when none does. The frames are the board document's own (`faces`, from
	// brr.emotes.for_telemetry); none is drawn here. A tap opens the chat.
	import { board } from './board.svelte.ts';
	import { awake as isAwake } from '../parts.ts';

	let { onclick }: { onclick: () => void } = $props();
	const b = board();
	const awake = $derived(isAwake(b.model?.presence));
	const frames = $derived(b.model?.faces?.[awake ? 'running' : 'idle'] ?? []);
	let at = $state(0);
	// Awake plays its frames; quiet holds the one with its eyes shut (the idle frame that is not the plain name), so a
	// still screen tells the two apart. Reduced motion holds both still.
	const rest = $derived(
		awake
			? 0
			: Math.max(
					0,
					frames.findIndex((f) => f !== 'brnrd')
				)
	);
	$effect(() => {
		at = rest;
		if (!awake || frames.length < 2 || matchMedia('(prefers-reduced-motion: reduce)').matches)
			return;
		const timer = setInterval(() => at++, 400);
		return () => clearInterval(timer);
	});
	const face = $derived(frames[at % Math.max(1, frames.length)] || 'brnrd');
</script>

<button
	type="button"
	class="face"
	class:awake
	data-face={awake ? 'awake' : 'quiet'}
	aria-label={`brnrd is ${awake ? 'working' : 'quiet'}. Open chat`}
	{onclick}>{face}</button
>
