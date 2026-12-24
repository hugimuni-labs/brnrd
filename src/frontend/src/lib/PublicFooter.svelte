<script lang="ts">
	import { resolve } from '$app/paths';
	import { isComplete as legalNoticeIsComplete } from '$lib/legalNotice';
	import { DOCS_URL, GITHUB_REPO } from '$lib/publicStats';
	const legalNoticeReady = legalNoticeIsComplete();
	const github = `https://github.com/${GITHUB_REPO}`;
</script>

<footer>
	<a href={resolve('/faq')}>FAQ</a>
	<a href={resolve('/learn')}>Learn</a>
	<a href={DOCS_URL} rel="external">Docs</a>
	<a href={github} rel="external">GitHub</a>
	<a href={`${github}/blob/main/SECURITY.md`} rel="external">Security</a>
	<a href={resolve('/terms')}>Terms</a>
	<a href={resolve('/privacy')}>Privacy</a>
	{#if legalNoticeReady}<a href={resolve('/legal-notice')}>Mentions légales</a>{/if}
</footer>
