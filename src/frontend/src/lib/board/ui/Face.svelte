<script lang="ts">
	// The board supplies the inbox body's decided face and its animation.
	import { board } from './board.svelte.ts';
	import { awake as isAwake } from '../parts.ts';

	let { onclick, back = false }: { onclick: () => void; back?: boolean } = $props();
	const b = board();
	const awake = $derived(isAwake(b.model?.presence));
	const frames = $derived(
		(b.model?.faces?.[awake ? 'running' : 'idle'] ?? []).filter((frame) =>
			/^b([^brnd\s])[^brnd\s]\1d$/u.test(frame)
		)
	);
	let at = $state(0);
	$effect(() => {
		const length = frames.length;
		void frames;
		at = 0;
		if (!awake || length < 2 || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
		const timer = setInterval(() => at++, 400);
		return () => clearInterval(timer);
	});
	const face = $derived(frames[at % Math.max(1, frames.length)] || (awake ? 'b°O°d' : 'b-_-d'));
</script>

<button
	type="button"
	class="face"
	class:awake
	data-face={awake ? 'awake' : 'quiet'}
	aria-label={back ? 'Back from chat' : `brnrd is ${awake ? 'working' : 'quiet'}. Open chat`}
	{onclick}>{face}</button
>
