import { callService } from './tests/helpers';

/** 19:00 on the next Wednesday that is at least 2 days out, plus *days*. */
function wednesday(days = 0, hour = 19): string {
  const d = new Date();
  d.setUTCDate(d.getUTCDate() + 2);
  while (d.getUTCDay() !== 3) d.setUTCDate(d.getUTCDate() + 1);
  d.setUTCDate(d.getUTCDate() + days);
  d.setUTCHours(hour, 0, 0, 0);
  // With no offset, Home Assistant reads it in its own zone.
  return d.toISOString().slice(0, 19);
}

/** The same with the UTC offset of the fixture's zone, as Home Keeper stores a limit. */
function zoned(local: string): string {
  const zone = new Intl.DateTimeFormat('en-US', {
    timeZone: 'America/New_York',
    timeZoneName: 'longOffset',
  }).formatToParts(new Date(`${local}Z`));
  const name = zone.find((part) => part.type === 'timeZoneName')!.value;
  return local + name.replace('GMT', '');
}

/**
 * A bin that goes out each Wednesday at 19:00, with a history: done 1 and 3 weeks
 * before, and skipped by the clock in between. Only an import can write that skip,
 * because a browser test cannot move the clock. Returns the id of the task.
 */
export async function importBinTask(name: string, automaticSkip?: string): Promise<string> {
  const task = {
    name,
    recurrence_type: 'fixed',
    rrule: 'FREQ=WEEKLY',
    anchor: wednesday(),
    ...(automaticSkip ? { automatic_skip: { at: automaticSkip } } : {}),
    history: [{ completed_at: wednesday(-28) }, { completed_at: wednesday(-14) }],
    skips: [
      {
        skipped_at: wednesday(-20, 9).replace('09:00', '09:02'),
        not_done_by: zoned(wednesday(-20, 9)),
      },
    ],
  };
  const report = await callService(
    'home_keeper',
    'import_data',
    { document: { home_keeper: { format: 1 }, tasks: [task] } },
    true,
  );
  return report.records[0].id;
}
