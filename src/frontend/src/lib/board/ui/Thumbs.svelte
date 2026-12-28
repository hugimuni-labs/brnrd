<script lang="ts">
	// The files a letter carried: those sent from this page by their own blob: URL, else the ledger's (after a reload,
	// or from another device) through the server. A picture is a thumbnail that opens it, anything else a name; a
	// picture the server cannot give shows what it was, never a bare time (the 2026-12-10 20:54Z screenshots).
	import { iosApp } from '$lib/iosApp';
	import type { Queued } from '../outbox.ts';
	import type { Thumb } from '../files.ts';
	import { SvelteSet } from 'svelte/reactivity';
	import type { Letter } from '../types.ts';
	import { blobThumbs, thumbsFor } from '../files.ts';
	import { BASE } from '../parts.ts';
	import { board } from './board.svelte.ts';
	let { letter, files }: { letter: Letter; files?: Queued['files'] } = $props();
	const b = board();
	const local = $derived(b.sentFiles.size ? thumbsFor(b.sentFiles, letter.id) : []);
	let queued = $state.raw<Thumb[]>([]);
	$effect(() => {
		const next = (files ?? []).map((file) => ({
			url: URL.createObjectURL(new Blob([file.bytes], { type: file.type })),
			image: file.type.startsWith('image/'),
			name: file.name
		}));
		queued = next;
		return () => next.forEach((thumb) => URL.revokeObjectURL(thumb.url));
	});
	const thumbs = $derived(
		queued.length ? queued : local.length ? local : blobThumbs(letter.blobs, BASE)
	);
	const broken = new SvelteSet<string>();
</script>

{#if thumbs.length}<span class="thumbs">
		<!-- eslint-disable svelte/no-navigation-without-resolve -- a blob: URL or the server's own file route -->
		{#each thumbs as t (t.url)}
			<a
				href={t.url}
				target="_blank"
				rel="noopener"
				title={t.name}
				onclick={(e) => {
					e.stopPropagation();
					if (iosApp() && !t.image) {
						e.preventDefault();
						b.attachment = { url: t.url, name: t.name };
					}
				}}
				>{#if t.image && !broken.has(t.url)}<img
						src={t.url}
						alt={t.name}
						loading="lazy"
						onerror={() => broken.add(t.url)}
					/>{:else}<span class="name">{t.name}</span>{/if}</a
			>{/each}
		<!-- eslint-enable svelte/no-navigation-without-resolve -->
	</span>{/if}

<style>
	.thumbs {
		display: flex;
		flex-wrap: wrap;
		justify-content: flex-end;
		gap: 6px;
		margin: 4px 0;
	}
	a {
		display: block;
		max-width: 100%;
		font-size: 12px;
		color: inherit;
	}
	.name {
		display: inline-block;
		padding: 6px 10px;
		border: 1px solid currentColor;
		border-radius: 10px;
		opacity: 0.7;
	}
	img {
		display: block;
		max-width: 180px;
		max-height: 180px;
		border-radius: 10px;
		object-fit: cover;
	}
</style>
