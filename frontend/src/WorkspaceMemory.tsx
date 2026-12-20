import { useEffect, useState } from 'react';
import { api } from './api';
import type { NativeResult, RecordItem } from './api';
import { ActionResult, Feedback, NativeList, Panel, StatusTag, useAction, values } from './components';
import { ApiError } from './query-cache';

export function WorkspaceMemory({ endpoint }: { endpoint: string }) {
  const path = `${endpoint}/memories`;
  const [items, setItems] = useState<RecordItem[]>();
  const [listError, setListError] = useState('');
  const [revision, setRevision] = useState(0);
  const [blocked, setBlocked] = useState(false);
  const [saved, setSaved] = useState<RecordItem>();
  const [matches, setMatches] = useState<NativeResult['memories']>();
  const save = useAction();
  const search = useAction();

  function removeDeniedData(error: unknown) {
    if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
      setItems(undefined);
      setSaved(undefined);
      setMatches(undefined);
      setBlocked(true);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    void api<{ items: RecordItem[] }>(path, { signal: controller.signal }).then((result) => {
      if (!controller.signal.aborted) {
        setItems(result.items);
        setListError('');
      }
    }).catch((error: unknown) => {
      if (!controller.signal.aborted) {
        removeDeniedData(error);
        setListError(error instanceof Error ? error.message : 'Could not load project memories.');
      }
    });
    return () => controller.abort();
  }, [path, revision]);

  return <Panel title="Project memory">
    <Feedback loading={!blocked && items === undefined && !listError} error={listError} />
    {!blocked && <>
      {items && (items.length > 0 ? <ul className="records" aria-label="Saved project records">
        {items.map((item) => <li key={item.id}><div><strong>{item.title}</strong></div>
          <StatusTag value={item.learning_status} /></li>)}
      </ul> : <Feedback empty="No project records have been saved from MEMORA." />)}
      <form className="form" onSubmit={(event) => {
        const form = event.currentTarget;
        const { title, summary } = values(event);
        setSaved(undefined);
        void save.run(async () => {
          try {
            const record = await api<RecordItem>(path, { method: 'POST', body: JSON.stringify({
              type: 'PROJECT_CONTEXT', title, summary, source_agent: 'MEMORA',
            }) });
            setSaved(record);
            setRevision((value) => value + 1);
            form.reset();
          } catch (error) {
            removeDeniedData(error);
            throw error;
          }
        });
      }}>
        <label>Memory title<input name="title" required maxLength={200} /></label>
        <label>What should the project remember?<textarea name="summary" required maxLength={1200} /></label>
        <button className="button primary" disabled={save.pending || search.pending}>Save memory</button>
      </form>
      {saved && <p role="status" className="notice">Saved in Geniffy: {saved.title} <StatusTag value={saved.learning_status} /></p>}
      <form className="form" onSubmit={(event) => {
        const { cue } = values(event);
        setMatches(undefined);
        void search.run(async () => {
          try {
            const result = await api<NativeResult>(`${endpoint}/search`, { method: 'POST', body: JSON.stringify({ cue }) });
            setMatches(result.memories ?? []);
          } catch (error) {
            removeDeniedData(error);
            throw error;
          }
        });
      }}>
        <label>Search project memory<input name="cue" required maxLength={2000} /></label>
        <button className="button" disabled={search.pending || save.pending}>Search memory</button>
      </form>
      {matches && <NativeList items={matches} empty="Geniffy found no matching memories in this project." />}
    </>}
    <ActionResult error={save.error || search.error} notice="" />
  </Panel>;
}
