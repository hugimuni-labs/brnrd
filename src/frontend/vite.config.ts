import tailwindcss from '@tailwindcss/vite';
import adapter from '@sveltejs/adapter-static';
import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';
import { createHash } from 'node:crypto';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

// The page's version is what the page is made of, so a backend-only deploy is not a newer page (every push to main
// rebuilds the image; the build time made each one a reload). Read from the files, not git: the image's build
// stage has no .git.
function frontendTree(): string {
	const root = fileURLToPath(new URL('.', import.meta.url));
	const h = createHash('sha256');
	const walk = (d: string): string[] =>
		readdirSync(d, { withFileTypes: true })
			.flatMap((e) => (e.isDirectory() ? walk(join(d, e.name)) : [join(d, e.name)]))
			.filter((f) => !/\.test\.ts$/.test(f));
	for (const f of [
		...['src', 'static'].flatMap((d) => walk(join(root, d))).sort(),
		join(root, 'package-lock.json'),
		join(root, 'vite.config.ts')
	]) {
		h.update(relative(root, f) + '\0');
		h.update(readFileSync(f));
	}
	return h.digest('hex').slice(0, 16);
}

export default defineConfig({
	plugins: [
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) =>
					filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},

			// Static SPA build: the FastAPI backend (src/brnrd/routers/) stays the JSON
			// API + session-cookie auth boundary; this build's output is mounted as
			// static assets behind it, not served by its own Node process. See
			// frontend/README.md for the integration plan.
			//
			// Mounted at domain root ("/") — briefly
			// previewed under "/app/" first (2026-07-06), which needed an
			// explicit `paths.base` override since every emitted asset URL
			// is absolute; root needs no override (default base is '').
			// `fallback` is the generic SPA-shell file adapter-static writes for
			// every route that can't be prerendered (ssr=false client-only pages:
			// /login, /daily, /new, /connect, the dashboard's other paths).
			//
			// It is named 'index.html' — the same name `/`'s own prerendered
			// output wants now that `routes/+page.ts` prerenders `/` to bake real
			// anon-face SEO into its raw HTML (kb: the unfurl fix, 2026-09-01).
			// SvelteKit writes the fallback *after* the prerendered pages and
			// warns "Overwriting build/index.html with fallback page" — the
			// fallback silently clobbers `/`'s real prerendered content, so in
			// today's build `/` is back to the generic shell despite prerender
			// succeeding. Fixing this for real means renaming this fallback (the
			// conventional distinct name is '200.html') *and* updating the
			// hardcoded fallback filename in src/brnrd/spa.py (outside this
			// package — not changed here). Left as 'index.html' rather than
			// renamed unilaterally: renaming without the matching backend change
			// deployed in the same release would break every client-only route's
			// bootstrap shell (backend keeps looking for 'index.html'). See
			// /tmp/brnrd-unfurl.md for the precise two-file fix this needs.
			// The board takes a newer build while it is open (Board.svelte, `updated`); 60 s is board.html's cadence.
			version: { name: frontendTree(), pollInterval: 60_000 },
			// src/service-worker.ts is registered by a signed-in board only (lib/board/shell.ts), never on every page.
			serviceWorker: { register: false },
			// The loom builds into a fresh dir and swaps it in only once the build succeeds (brr loom/runtime/spabuild.py).
			adapter: adapter({
				pages: process.env.BRNRD_SPA_OUT || 'build',
				assets: process.env.BRNRD_SPA_OUT || 'build',
				fallback: '200.html',
				precompress: false,
				strict: true
			})
		})
	],
	server: {
		// Dev-only: `npm run dev` serves this app on its own port, so JSON
		// fetches to the FastAPI backend (`/v1/dashboard/quota` etc.) need a
		// proxy to a locally-running `brnrd` instance.
		//
		// This list used to claim it mirrored the passthru rule in the route
		// config of the PaaS this backend then ran on; it had already drifted
		// from it (no `logout`, no `terms/accept`) and nothing noticed,
		// because nothing checked. There is no production copy to mirror any
		// more (#847, and that config went with its host) — the boundary is
		// derived from the route table in `src/brnrd/spa.py`, and
		// `tests/test_spa_serving.py` asserts this pattern reaches every
		// namespace the backend declares and steals none of the SPA's own.
		// Adding a backend prefix without adding it here now fails the suite.
		proxy: {
			'^/(api|auth|healthz|hi|install([.]sh)?|logout|metrics|p|r|static|v1)(/|$)': {
				target: process.env.BRNRD_DEV_TARGET ?? 'http://localhost:8000',
				changeOrigin: true
			}
		}
	}
});
