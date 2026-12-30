<script lang="ts">
	// BoardHost replays target=_blank in its only WKWebView. An attachment response
	// can therefore replace the entire board with the native offline screen.
	import { onMount } from 'svelte';
	import { htmlPreview } from '../html-preview';
	import type { PDFDocumentProxy, PDFDocumentLoadingTask, RenderTask } from 'pdfjs-dist';
	let { url, name, close }: { url: string; name: string; close: () => void } = $props();
	let dialog: HTMLDialogElement;
	let canvas = $state<HTMLCanvasElement>();
	let enlarged = $state(false);
	let pdf = $state.raw<PDFDocumentProxy>();
	let file = $state.raw<File>();
	let page = $state(1);
	let attempt = $state(0);
	let error = $state('');
	let retryable = $state(false);
	let html = $state<string>();
	let ready = $state(false);
	let shareError = $state(false);
	const canShare = $derived(file && navigator.canShare?.({ files: [file] }));
	onMount(() => dialog.showModal());

	$effect(() => {
		const controller = new AbortController();
		const { signal } = controller;
		let task: PDFDocumentLoadingTask | undefined;
		let fetched = false;
		const source = url;
		const filename = name;
		async function load() {
			const response = await fetch(source, { signal });
			if (!response.ok) throw new Error('Attachment unavailable');
			const blob = await response.blob();
			// The cloud serves non-images as octet-stream.
			const isPDF = (await blob.slice(0, 5).text()) === '%PDF-';
			if (signal.aborted) return;
			fetched = true;
			const isHTML = !isPDF && (/\.html?$/i.test(filename) || blob.type === 'text/html');
			file = new File([blob], filename, {
				type: isPDF ? 'application/pdf' : blob.type
			});
			if (isHTML) {
				const text = await blob.text();
				if (!signal.aborted) html = htmlPreview(text);
				return;
			}
			if (!isPDF) {
				error = /\.pdf$/i.test(filename)
					? 'Could not open this PDF.'
					: 'No preview available for this file.';
				return;
			}
			const [reader, worker, data] = await Promise.all([
				import('pdfjs-dist/legacy/build/pdf.mjs'),
				import('pdfjs-dist/legacy/build/pdf.worker.min.mjs?url'),
				blob.arrayBuffer()
			]);
			if (signal.aborted) return;
			reader.GlobalWorkerOptions.workerSrc = worker.default;
			task = reader.getDocument({ data, maxImageSize: 16_000_000, useWasm: false });
			const doc = await task.promise;
			if (!signal.aborted) pdf = doc;
		}
		void attempt;
		shareError = false;
		file = undefined;
		pdf = undefined;
		html = undefined;
		retryable = false;
		page = 1;
		error = '';
		ready = false;
		void load().catch(() => {
			if (!signal.aborted) {
				retryable = !fetched;
				error = /\.pdf$/i.test(filename) ? 'Could not open this PDF.' : 'Could not open this file.';
			}
		});
		return () => {
			controller.abort();
			void task?.destroy();
		};
	});

	$effect(() => {
		const doc = pdf;
		const surface = canvas;
		if (!doc || !surface) return;
		let cancelled = false;
		let task: RenderTask | undefined;
		ready = false;
		void doc
			.getPage(page)
			.then(async (sheet) => {
				if (cancelled) return;
				const size = sheet.getViewport({ scale: 1 });
				const viewport = sheet.getViewport({
					scale: Math.min(1600 / size.width, 2400 / size.height)
				});
				surface.width = Math.ceil(viewport.width);
				surface.height = Math.ceil(viewport.height);
				task = sheet.render({ canvas: surface, viewport });
				await task.promise;
				if (!cancelled) ready = true;
			})
			.catch(() => {
				if (!cancelled) error = 'Could not open this PDF.';
			});
		return () => {
			cancelled = true;
			task?.cancel();
		};
	});

	async function share() {
		if (!file) return;
		shareError = false;
		try {
			await navigator.share({ files: [file] });
		} catch (e) {
			if ((e as Error).name !== 'AbortError') shareError = true;
		}
	}
</script>

<dialog bind:this={dialog} aria-label={name} onclose={close}>
	<header>
		<strong>{name}</strong>
		{#if canShare}<button onclick={share}>Share</button>{/if}
		<button onclick={() => dialog.close()}>Close</button>
	</header>
	{#if shareError}<p role="alert">Could not share this file.</p>{/if}
	{#if error}<p role="alert">{error}</p>
		{#if retryable}<button onclick={() => attempt++}>Retry</button>{/if}
	{:else if html !== undefined}
		<p class="preview-note">Static preview · scripts and external content are disabled.</p>
		<iframe title={name} sandbox="" referrerpolicy="no-referrer" srcdoc={html}></iframe>
	{:else}
		{#if !ready}<p role="status">Opening…</p>{/if}
		<div class="paper" class:enlarged>
			<canvas bind:this={canvas} hidden={!ready} aria-label={name}></canvas>
		</div>
		{#if pdf}
			<footer>
				<button aria-pressed={enlarged} onclick={() => (enlarged = !enlarged)}
					>{enlarged ? 'Fit' : 'Zoom'}</button
				>
				{#if pdf.numPages > 1}
					<button disabled={page === 1} onclick={() => page--}>Previous</button>
					<span aria-live="polite">{page} / {pdf.numPages}</span>
					<button disabled={page === pdf.numPages} onclick={() => page++}>Next</button>
				{/if}
			</footer>
		{/if}
	{/if}
</dialog>

<style>
	dialog {
		margin: auto;
		padding: 12px;
		width: min(96vw, 55rem);
		max-width: 96vw;
		max-height: 90dvh;
		border: 1px solid currentColor;
		background: white;
		color: #171717;
	}
	dialog[open] {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	dialog::backdrop {
		background: #0009;
	}
	header,
	footer {
		display: flex;
		align-items: center;
		gap: 10px;
		justify-content: space-between;
	}
	footer {
		flex-wrap: wrap;
	}
	strong {
		flex: 1;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	button {
		border: 1px solid currentColor;
		min-height: 44px;
		padding: 0 8px;
		border-radius: 8px;
	}
	button:disabled {
		opacity: 0.5;
	}
	.preview-note {
		margin: 0;
	}
	iframe {
		height: 70dvh;
		width: 100%;
		min-height: 0;
		border: 0;
	}
	.paper {
		overflow: auto;
		overscroll-behavior: contain;
	}
	canvas {
		width: 100%;
		height: auto;
	}
	.enlarged canvas {
		width: 220%;
	}
</style>
