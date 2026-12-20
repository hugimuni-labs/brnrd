import type { Bodies } from './types.ts';

export function slashChoices(text: string, bodies?: Bodies): string[] {
	const match = /^(\/[a-z]*)(?:[ \t]+([^\s]*))?$/i.exec(text);
	if (!match || match[0] !== text) return [];
	const command = match[1].toLowerCase();
	const argument = match[2]?.toLowerCase();
	const commands = bodies?.commands ?? [];
	if (argument === undefined) return commands.filter((entry) => entry.startsWith(command));
	if (!commands.includes(command)) return [];
	return (bodies?.choices ?? [])
		.filter(
			(body) =>
				body.toLowerCase().startsWith(argument) ||
				body.toLowerCase().replace('/gpt-', '/').startsWith(argument)
		)
		.map((body) => command + ' ' + body);
}
