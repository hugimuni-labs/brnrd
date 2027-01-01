// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
declare global {
	namespace App {
		// interface Error {}
		// interface Locals {}
		// interface PageData {}
		// a row tap on a phone leaves one shallow entry, so back returns (Board.svelte).
		// sheet: the entry is a thread rolled up over the first screen, not a column scrolled into place.
		interface PageState {
			desk?: import('./lib/board/desk.ts').DeskRoute;
			overview?: string;
			sheet?: boolean;
			conversation?: boolean;
			// an opened goal on a phone (his 2026-12-14 01:31Z): back closes it
			goal?: string;
		}
		// interface Platform {}
	}
}

export {};
