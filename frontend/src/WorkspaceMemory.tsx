import { useContext, useState } from 'react';
import { PenLine, Search } from 'lucide-react';
import { queries, recallItems, send, useMemoryApi, ProjectMemoryAvailability } from './api';
import type { NativeResult, RecordItem } from './api';
import { ActionResult, Feedback, NativeList, Panel, StatusTag, useAction, values } from './components';
import { ApiError } from './query-cache';

export function WorkspaceMemory({ endpoint }: { endpoint: string }) {
  const available = useContext(ProjectMemoryAvailability);
  const path = `${endpoint}/memories`;
  const [blocked, setBlocked] = useState(false);
  const list = useMemoryApi<{ items: RecordItem[] }>(blocked ? null : path);
  const items = list.data?.items;
  const denied = blocked || (list.errorStatus !== undefined && [401, 403, 404].includes(list.errorStatus));
  const [saved, setSaved] = useState<RecordItem>();
  const [matches, setMatches] = useState<NativeResult['memories']>();
  const save = useAction();
  const search = useAction();

  function removeDeniedData(error: unknown) {
    if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
      queries.invalidate((key) => key === path, () => undefined, false);
      setSaved(undefined);
      setMatches(undefined);
      setBlocked(true);
    }
  }

  return <Panel title="Project memory" description="Save decisions, fixes, and context that agents can retrieve in this project.">
    {!denied && <>
      <div className="project-memory-grid">
        <div className="tool-section">
          <h3><PenLine size={16} aria-hidden="true" /> Save a record</h3>
          <form className="form" onSubmit={(event) => {
            const form = event.currentTarget;
            const { title, summary } = values(event);
            if (!available) return;
            setSaved(undefined);
            void save.run(async () => {
              try {
                const record = await send<RecordItem>(path, 'POST', {
                  type: 'PROJECT_CONTEXT', title, summary, source_agent: 'MEMORA',
                });
                setSaved(record);
                form.reset();
              } catch (error) {
                removeDeniedData(error);
                throw error;
              }
            });
          }}>
            <label>Memory title<input name="title" required maxLength={200} /></label>
            <label>What should the project remember?<textarea name="summary" required maxLength={1200} /></label>
            <button className="button primary" disabled={!available || save.pending || search.pending}>{save.pending ? 'Saving…' : 'Save memory'}</button>
          </form>
          {available && saved && <p role="status" className="notice">Saved in Geniffy: {saved.title} <StatusTag value={saved.learning_status} /></p>}
          <ActionResult error={save.error} notice="" />
        </div>
        <div className="tool-section">
          <h3><Search size={16} aria-hidden="true" /> Recall knowledge</h3>
          <form className="form" onSubmit={(event) => {
            const { cue } = values(event);
            if (!available) return;
            setMatches(undefined);
            void search.run(async () => {
              try {
                const result = await send<NativeResult>(`${endpoint}/search`, 'POST', { cue });
                setMatches(recallItems(result));
              } catch (error) {
                removeDeniedData(error);
                throw error;
              }
            });
          }}>
            <label>Search project memory<input name="cue" required maxLength={2000} placeholder="e.g. How did we fix the build?" /></label>
            <button className="button" disabled={!available || search.pending || save.pending}>{search.pending ? 'Searching…' : 'Search memory'}</button>
          </form>
          {available && matches && <NativeList items={matches} empty="Geniffy found no matching memories in this project." />}
          <ActionResult error={search.error} notice="" />
        </div>
      </div>
      <div className="tool-history">
        <h3>Saved records</h3>
        <Feedback {...list} empty={!available ? 'Saved records are unavailable until project memory is connected.' : items?.length === 0 ? 'No project records have been saved from MEMORA.' : undefined} />
        {!!items?.length && <ul className="records" aria-label="Saved project records">
          {items.map((item) => <li className="compact-row" key={item.id}><strong>{item.title}</strong><StatusTag value={item.learning_status} /></li>)}
        </ul>}
      </div>
    </>}
    {denied && <Feedback error={list.error || save.error || search.error || 'Project memory access could not be verified.'} />}
  </Panel>;
}
