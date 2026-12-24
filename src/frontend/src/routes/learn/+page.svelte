<script lang="ts">
	import PublicPage from '$lib/PublicPage.svelte';
	import { resolve } from '$app/paths';
	import { SEARCH_TOPICS } from '$lib/searchTopics';
	import { SOCIAL_IMAGE } from '$lib/seo';

	const title = 'Learn · brnrd';
	const description =
		'Technical notes on AI harnesses, coding agents, persistence, orchestration and remote local-first execution.';
</script>

<svelte:head>
	<title>{title}</title>
	<meta name="description" content={description} />
	<meta property="og:title" content={title} />
	<meta property="og:description" content={description} />
	<meta property="og:image" content={SOCIAL_IMAGE} />
	<meta name="twitter:title" content={title} />
	<meta name="twitter:description" content={description} />
</svelte:head>

<PublicPage>
	<div class="mx-auto max-w-4xl p-5 sm:p-6">
		<main class="mt-12">
			<section class="max-w-3xl" aria-labelledby="learn-title">
				<p class="eyebrow">field notes</p>
				<h1
					id="learn-title"
					class="mt-2 font-mono text-2xl font-semibold tracking-tight text-amber-100 sm:text-3xl"
				>
					The system around the model.
				</h1>
				<p class="mt-4 max-w-2xl text-sm leading-relaxed text-stone-400 sm:text-base">
					How work stays organized across jobs, how memory persists, and how different coding agents
					fit together.
				</p>
			</section>

			<section class="mt-10 grid grid-cols-1 gap-6 md:grid-cols-2" aria-label="technical topics">
				{#each SEARCH_TOPICS as topic (topic.slug)}
					<article class="border-t border-stone-800 pt-4">
						<p class="font-mono text-[10px] tracking-wide text-amber-200/70 uppercase">
							{topic.kicker}
						</p>
						<h2 class="mt-2 font-mono text-lg font-semibold tracking-tight text-amber-100">
							<a class="hover:text-amber-200" href={resolve(`/learn/${topic.slug}`)}
								>{topic.title}</a
							>
						</h2>
						<p class="mt-3 text-sm leading-relaxed text-stone-400">{topic.description}</p>
						<a
							class="mt-4 inline-flex font-mono text-[11px] tracking-wide text-sky-400 underline underline-offset-2"
							href={resolve(`/learn/${topic.slug}`)}>read note →</a
						>
					</article>
				{/each}
			</section>
		</main>
	</div>
</PublicPage>
