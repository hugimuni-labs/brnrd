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
			overview?: string;
			sheet?: boolean;
			conversation?: boolean;
		}
		// interface Platform {}
	}
}

export {};
