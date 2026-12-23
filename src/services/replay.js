/**
 * Recorded runs, replayed in the browser.
 *
 * The pipeline needs a GPU, Earth Engine and a language model, so the public
 * copy of this app has no server behind it. `npm run build:replay` makes it
 * play back real runs instead: the same events, verdicts, scores and pictures,
 * exported by backend/scripts/export_replay.py. Only the waiting is shortened.
 */

import RECORDINGS from '../data/recordings.json';

export const REPLAY = import.meta.env?.MODE === 'replay';
export { RECORDINGS };

const folder = (id) => `${import.meta.env?.BASE_URL ?? '/'}replay/${id}`;

/** How long each agent appears to work, in ms. The generator really takes a minute or more. */
const PACE = { input_handler: 900, planner: 1500, dynamics: 900, generator: 2800, critic: 1300 };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

export const pictureToday = (id) => `${folder(id)}/before_optical.png`;

function withPictures(value, id) {
  if (typeof value === 'string') return value.replace('{run}', folder(id));
  if (Array.isArray(value)) return value.map((v) => withPictures(v, id));
  if (value && typeof value === 'object') {
    return Object.fromEntries(
      Object.entries(value).map(([k, v]) => [k, withPictures(v, id)]));
  }
  return value;
}

/** Same contract as simulateStreaming(), for a run chosen by its request text. */
export async function replayStreaming({ interventionText, onNode = () => {} }) {
  const run = RECORDINGS.find((r) => r.text === interventionText);
  if (!run) return { source: 'error', error: 'There is no recording of that request.' };
  try {
    const res = await fetch(`${folder(run.id)}/run.json`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const { events, payload } = await res.json();
    const result = withPictures(payload, run.id);
    for (const src of Object.values(result.imagery.optical)) new Image().src = src;

    for (const { event, data } of events) {
      if (event === 'node') await wait(PACE[data.node] ?? 1000);
      onNode(event === 'start' ? { node: null, logs: [], ...data } : data);
    }
    return { ...result, source: 'replay' };
  } catch (err) {
    return { source: 'error', error: `The recording did not load (${err.message}).` };
  }
}
