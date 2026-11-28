// See https://svelte.dev/docs/kit/types#app.d.ts
// for information about these interfaces
declare global {
	namespace App {
		// interface Error {}
		// interface Locals {}
		// interface PageData {}
		// a row tap on a phone leaves the overview for a column: one shallow entry, so back returns (Board.svelte)
		interface PageState {
			overview?: string;
		}
		// interface Platform {}
	}
}

export {};
