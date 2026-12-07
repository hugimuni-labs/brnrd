<script lang="ts">
	import { onMount } from 'svelte';

	let canvas: HTMLCanvasElement;
	let grain: HTMLDivElement;
	let panel: HTMLDivElement;
	let dialog: HTMLDialogElement;
	let settingsText: HTMLTextAreaElement;
	let copy = $state(true);
	let unavailable = $state(false);

	onMount(() => {
		let active = true;
		let stop: (() => void) | undefined;
		const options: WebGLContextAttributes = {
			antialias: true,
			powerPreference: 'high-performance'
		};
		const context = canvas.getContext('webgl2', options) ?? canvas.getContext('webgl', options);
		if (!context) {
			unavailable = true;
			return;
		}
		const lost = () => {
			unavailable = true;
			stop?.();
		};
		canvas.addEventListener('webglcontextlost', lost);
		void import('./playground')
			.then(({ mountPlayground }) => {
				if (active)
					stop = mountPlayground(
						canvas,
						context,
						grain,
						panel,
						dialog,
						settingsText,
						(value) => (copy = value)
					);
			})
			.catch((error) => {
				if (active) lost();
				console.warn('The landing playground could not start', error);
			});
		return () => {
			active = false;
			canvas.removeEventListener('webglcontextlost', lost);
			stop?.();
			context.getExtension('WEBGL_lose_context')?.loseContext();
		};
	});
</script>

<svelte:head>
	<title>Landing playground · brnrd</title>
</svelte:head>

<div class="stage">
	<canvas bind:this={canvas} aria-label="Landing scene"></canvas>
	<div class="grain" bind:this={grain} aria-hidden="true"></div>
	{#if copy}<h1>Keep Claude Code or Codex working while you are away.</h1>{/if}
	{#if unavailable}<p role="status">WebGL is unavailable. The scene could not start.</p>{/if}
	<div class="panel" bind:this={panel}></div>
</div>

<dialog bind:this={dialog} aria-label="Scene settings">
	<label for="scene-settings">Scene settings JSON</label>
	<textarea id="scene-settings" bind:this={settingsText} spellcheck="false"></textarea>
	<form method="dialog">
		<button value="load">Load settings</button>
		<button value="close">Close</button>
	</form>
</dialog>

<style>
	.stage {
		position: fixed;
		inset: 0;
		background: #070808;
		color: #ecece8;
	}
	canvas,
	.grain {
		position: absolute;
		inset: 0;
		width: 100%;
		height: 100%;
	}
	canvas {
		touch-action: none;
	}
	.grain {
		pointer-events: none;
		mix-blend-mode: overlay;
	}
	h1,
	p {
		position: absolute;
		top: 43%;
		left: 8%;
		max-width: min(450px, 70vw);
		pointer-events: none;
	}
	h1 {
		font-size: clamp(2rem, 3.2vw, 3.5rem);
		line-height: 1.05;
	}
	p {
		top: 65%;
	}
	.panel {
		position: absolute;
		top: 0;
		right: 0;
		max-height: 100%;
		overflow: auto;
	}
	dialog {
		width: min(36rem, 90vw);
		color: #ecece8;
		background: #181a1a;
		padding: 1rem;
		border: 1px solid #6d7170;
	}
	dialog::backdrop {
		background: rgb(0 0 0 / 55%);
	}
	textarea {
		display: block;
		width: 100%;
		height: 14rem;
		margin-block: 0.6rem;
		padding: 0.5rem;
		border: 1px solid #6d7170;
	}
	button {
		border: 1px solid #6d7170;
		padding: 0.35rem 0.6rem;
	}
</style>
