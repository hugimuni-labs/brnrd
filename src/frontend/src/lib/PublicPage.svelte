<script lang="ts">
	import type { Snippet } from 'svelte';
	import PublicHeader from './PublicHeader.svelte';
	import PublicFooter from './PublicFooter.svelte';
	import './weaver.css';

	let { children }: { children: Snippet } = $props();
</script>

<div class="public-page">
	<PublicHeader />
	{@render children()}
	<PublicFooter />
</div>

<style>
	.public-page {
		min-height: 100vh;
		display: flex;
		flex-direction: column;
		background: var(--bg);
		color: var(--ink);
	}
	.public-page > :global(header.top),
	.public-page > :global(footer) {
		display: flex;
		align-items: center;
		gap: 12px 20px;
		padding: 14px clamp(16px, 5vw, 64px);
		font: 13px/1.5 var(--mono);
	}
	.public-page > :global(header.top) {
		justify-content: space-between;
		border-bottom: 1px solid var(--line);
	}
	.public-page > :global(footer) {
		flex-wrap: wrap;
		border-top: 1px solid var(--line);
		margin-top: auto;
	}
	.public-page > :global(div h1) {
		font-family: var(--disp);
		color: var(--ink);
	}
	.public-page :global(.mark) {
		font: 800 22px/1 var(--disp);
		letter-spacing: 0.04em;
	}
	.public-page :global(.mark i) {
		font-style: normal;
		color: var(--mag);
	}
	.public-page :global(.nav) {
		display: flex;
		gap: clamp(9px, 3vw, 24px);
	}
	.public-page :global(.nav a:hover),
	.public-page > :global(footer a:hover) {
		color: var(--amb);
	}
</style>
