<script lang="ts">
	import { durationLabel } from '../../runLedger.ts';
	import type { DailyTiming } from '../types.ts';

	let { days }: { days: DailyTiming[] } = $props();
</script>

<details>
	<summary>Response times</summary>
	<div class="timing-panel">
		<p>Message dates in UTC. Timing starts when the loom receives the message.</p>
		<table>
			<caption>Median / 90th percentile and sample count</caption>
			<thead>
				<tr>
					<th scope="col">Date</th>
					<th scope="col">Received to read</th>
					<th scope="col">Read to reply</th>
				</tr>
			</thead>
			<tbody>
				{#each days as day (day.day)}
					<tr>
						<th scope="row"><time datetime={day.day}>{day.day.slice(5)}</time></th>
						{#each [day.intake_to_read, day.read_to_reply] as stats, i (i)}
							<td>
								{durationLabel(stats.median)} / {durationLabel(stats.p90)}
								<small>{stats.n} of {day.messages}</small>
							</td>
						{/each}
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
</details>

<style>
	details {
		flex: none;
		font-size: 0.75rem;
		padding: 0.375rem 1rem;
		border-bottom: 1px solid color-mix(in srgb, currentColor 18%, transparent);
	}
	summary {
		cursor: pointer;
		width: fit-content;
	}
	.timing-panel {
		max-height: 43dvh;
		overflow-y: auto;
	}
	table {
		width: 100%;
		text-align: left;
		border-collapse: collapse;
		font-variant-numeric: tabular-nums;
	}
	caption {
		text-align: left;
		margin: 0 0 0.5rem;
	}
	th,
	td {
		vertical-align: top;
		padding: 0.25rem 0.5rem 0.25rem 0;
	}
	time {
		white-space: nowrap;
	}
	small {
		display: block;
	}
</style>
