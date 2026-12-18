import { spawnSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { createGeniffyClient } from '../src/geniffy.mjs';

const SPACE = 'team_nova';
const RUN_ID_PATTERN = /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/;

async function waitForLearning(request, sourceId, runId) {
  const sourcePath = `/v1/sources/${encodeURIComponent(sourceId)}`;
  const result = await request('GET', `${sourcePath}?wait=45`);
  if (result?.source?.status === 'reading') {
    throw new Error(`Geniffy is still learning run ${runId}. Retry with npm run geniffy:read -- ${runId}`);
  }
  if (result?.source?.status !== 'learned') {
    throw new Error(`Geniffy did not report successful learning for run ${runId}.`);
  }
  return sourcePath;
}

async function main([action, runId, ...extraArgs]) {
  if (action === 'proof' && runId === undefined) {
    const newRunId = randomUUID();
    const script = fileURLToPath(import.meta.url);
    console.log(`Geniffy proof run ${newRunId}.`);

    for (const step of ['write', 'read']) {
      const result = spawnSync(process.execPath, [script, step, newRunId], { stdio: 'inherit' });
      if (result.error) {
        throw new Error(`Could not start the ${step} process (${result.error.code}).`);
      }
      if (result.status !== 0) {
        process.exitCode = result.status ?? 1;
        return;
      }
    }

    return;
  }

  if (!['write', 'read'].includes(action) || !RUN_ID_PATTERN.test(runId) || extraArgs.length) {
    throw new Error('Usage: npm run geniffy:proof or npm run geniffy:read -- YOUR_RUN_ID');
  }

  if ((process.env.GENIFFY_SPACE_ID ?? SPACE) !== SPACE) {
    throw new Error(`Set GENIFFY_SPACE_ID to ${SPACE}.`);
  }

  const request = createGeniffyClient(SPACE);
  // Geniffy marks single-space keys with limited: true. A broader Team key can
  // read team_nova, so the scoped read alone cannot establish this restriction.
  const identity = await request('GET', '/v1/me');
  if (identity?.limited !== true) {
    throw new Error(`Geniffy did not identify this as a limited key. Use a key limited to ${SPACE}.`);
  }

  const runHash = createHash('sha256').update(runId).digest();
  const referenceNumber = 100_000_000 + (runHash.readUInt32BE() % 900_000_000);
  const title = `MEMORA synthetic build validation ${runId}`;
  const note = `The build artifact reference number for ${title} is ${referenceNumber}.`;
  const labels = { memora_proof: runId };
  const externalId = `memora-proof-${runId}`;

  if (action === 'write') {
    // The client sends X-Geniffy-Space: team_nova. Geniffy rejects any other
    // space for a limited key with out_of_scope, so this read identifies the
    // key's one allowed space before the write. The reader's lookup is scoped too.
    await request('GET', '/v1/sources?limit=1');
    const result = await request('POST', '/v1/memories', {
      text: note,
      title,
      external_id: externalId,
      labels,
    });
    if (typeof result?.source?.id !== 'string' || !result.source.id) {
      throw new Error(`Geniffy returned no source ID for run ${runId}.`);
    }

    console.log(`Geniffy write accepted. Run ${runId}. Source ${result.source.id}.`);
    await waitForLearning(request, result.source.id, runId);
    console.log(`Geniffy finished learning run ${runId}.`);
    return;
  }

  const query = new URLSearchParams({ external_id: externalId });
  const result = await request('GET', `/v1/sources?${query}`);
  const sourceId = result?.sources?.[0]?.id;
  if (result?.sources?.length !== 1 || typeof sourceId !== 'string' || !sourceId) {
    throw new Error(`Expected one stored Geniffy source for run ${runId}.`);
  }

  const sourcePath = await waitForLearning(request, sourceId, runId);
  const stored = await request('GET', `${sourcePath}/text`);
  if (typeof stored?.text !== 'string' || stored.text.trim() !== note) {
    throw new Error(`Geniffy returned different source text for run ${runId}.`);
  }

  const recall = await request('POST', '/v1/context', {
    question: `What is the build artifact reference number for ${title}?`,
    labels,
    with_sources: true,
  });
  const context = typeof recall?.context === 'string'
    ? recall.context.replace(/(?<=\d),(?=\d)/g, '')
    : '';
  const expectedNumber = new RegExp(`\\b${referenceNumber}\\b`);
  if (recall?.empty !== false || !Array.isArray(recall.memories) || !recall.memories.length || !expectedNumber.test(context)) {
    throw new Error(`Geniffy did not recall the expected reference number for run ${runId}. Retry the read with this run ID.`);
  }

  console.log(`PASS. A fresh process recovered the source text and learned fact from Geniffy. Run ${runId}. Source ${sourceId}.`);
}

main(process.argv.slice(2)).catch((error) => {
  console.error(`Geniffy proof failed. ${error.message}`);
  process.exitCode = 1;
});
