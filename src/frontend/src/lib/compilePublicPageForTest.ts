import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { compile } from 'svelte/compiler';

export async function compilePublicPageForTest(name: string, source: string) {
	const components = ['PublicHeader', 'PublicFooter', 'PublicPage'];
	const generated = (component: string) => `./.${name}-${process.pid}-${component}.generated.mjs`;
	const url = (component: string) => new URL(generated(component), import.meta.url);

	function write(component: string, input: string) {
		const { js } = compile(input, { generate: 'server', runes: true, name: component });
		const code = js.code
			.replace(/import .* from '\.\/weaver\.js';/, '')
			.replace(/import '\.\/weaver\.css';/, '')
			.replace(
				/'(?:\$lib\/|\.\/)(PublicHeader|PublicFooter|PublicPage)\.svelte'/g,
				(_, child) => `'${generated(child)}'`
			)
			.replace(/'\$lib\/(\w+)'/g, "'./$1.ts'")
			.replace(/import\s*\{[^}]*\}\s*from\s*'\$app\/paths';/, 'const resolve = (path) => path;');
		writeFileSync(url(component), code);
	}

	try {
		for (const component of components) {
			write(component, readFileSync(new URL(`./${component}.svelte`, import.meta.url), 'utf8'));
		}
		write(name, source);
		return (await import(url(name).href)).default;
	} finally {
		for (const component of [...components, name]) rmSync(url(component), { force: true });
	}
}
