import hashlib
import json
import re
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

from fastapi import HTTPException

from .geniffy import SECRET
from .models import Category, HandoffInput, MemoryInput, utc_now


MARKER = "MEMORA_RECORD "
LABEL = "memora_type"


def normalize(value):
    return " ".join(value.casefold().split())


def serialize(record):
    fields = ["summary", "details", "evidence", "source_agent", "source_session", "source_reference"]
    lines = [f"{record['type']}: {record['title']}"]
    lines.extend(f"{field.replace('_', ' ').capitalize()}: {record[field]}" for field in fields if record.get(field))
    return "\n\n".join([MARKER + json.dumps(record, ensure_ascii=False, separators=(",", ":")), *lines])


def source_list(client, *, kind=None, agent=None, workflow=None, handoff_status=None, cursor=0, limit=25, external_id=None):
    params = [("limit", limit), ("cursor", cursor), ("label", f"{LABEL}:{kind}" if kind else "memora_app:record")]
    if agent:
        params.append(("label", f"memora_agent:{agent}"))
    if workflow:
        params.append(("label", f"memora_workflow:{workflow}"))
    if handoff_status:
        params.append(("label", f"memora_handoff_status:{handoff_status}"))
    if external_id:
        params.append(("external_id", external_id))
    result = client.read("/v1/sources", params=params, ttl=0 if external_id else 15)
    if not isinstance(result.get("sources"), list):
        raise HTTPException(502, "Geniffy did not return the expected source list.")
    return result


def category_counts(client, project):
    def aggregate():
        counts = dict.fromkeys(Category, 0)
        seen = set()
        cursor = 0
        while True:
            page = source_list(client, cursor=cursor, limit=200)
            for source in page["sources"]:
                if not belongs_to_project(source, project):
                    continue
                item_id = source_id(source)
                if item_id in seen:
                    continue
                seen.add(item_id)
                kind = (source.get("labels") or {}).get(LABEL)
                if kind in counts:
                    counts[kind] += 1
            next_cursor = page.get("next")
            if next_cursor is None:
                return counts
            if not isinstance(next_cursor, int) or next_cursor <= cursor:
                raise HTTPException(502, "Geniffy returned an invalid source page cursor.")
            cursor = next_cursor

    return client.cached(("source-category-counts", project.id), 15, aggregate)


def source_id(source):
    value = source.get("id") if isinstance(source, dict) else None
    if not isinstance(value, str) or re.fullmatch(r"[A-Za-z0-9_-]{1,100}", value) is None:
        raise HTTPException(502, "Geniffy did not confirm the source identifier.")
    return value


def belongs_to_project(source, project):
    labels = source.get("labels") or {}
    external_id = source.get("external_id")
    return labels.get("memora_app") == "record" and (
        labels.get("memora_project_id") == project.id
        or (not labels.get("memora_project_id") and isinstance(external_id, str)
            and re.fullmatch(rf"memora-{re.escape(project.id)}-[a-f0-9]{{64}}", external_id) is not None)
    )


def delete_source(client, project, item_id):
    path = f"/v1/sources/{item_id}"
    try:
        source = client.request("GET", path).get("source")
    except HTTPException as exc:
        if exc.status_code == 404:
            client.invalidate_memory(item_id)
            return
        raise
    if source_id(source) != item_id:
        raise HTTPException(502, "Geniffy returned a different source identifier.")
    if not belongs_to_project(source, project):
        raise HTTPException(404, "This source does not belong to the selected project.")
    try:
        client.request("DELETE", path)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
    client.invalidate_memory(item_id)


def detail(client, project, item_id, source=None, *, fresh=False):
    ttl = 0 if fresh else 15
    if source is None:
        source = client.read(f"/v1/sources/{item_id}", ttl=ttl).get("source", {})
    if source_id(source) != item_id:
        raise HTTPException(502, "Geniffy returned a different source identifier.")
    if not belongs_to_project(source, project):
        raise HTTPException(404, "This source does not belong to the selected project.")
    page = client.read(f"/v1/sources/{item_id}/text", params={"limit": 100000}, ttl=ttl)
    text = page.get("text")
    if not isinstance(text, str):
        raise HTTPException(502, "Geniffy did not return source text.")
    first_line = text.split("\n", 1)[0]
    if not first_line.startswith(MARKER):
        if belongs_to_project(source, project):
            labels = source["labels"]
            return {
                "id": item_id, "project_id": project.id, "type": labels.get(LABEL, "PROJECT_CONTEXT"),
                "title": source.get("title") or "Unavailable source", "summary": "Geniffy no longer returns the structured source text.",
                "source_agent": labels.get("memora_agent", "Unavailable"), "created_at": source.get("created_at"),
                "learning_status": source.get("status"), "review_status": "unreviewed_note",
                "source_text_unavailable": True,
            }
        raise HTTPException(404, "This source is not a MEMORA record.")
    try:
        record = json.loads(first_line[len(MARKER):])
    except ValueError:
        raise HTTPException(502, "The stored MEMORA record could not be decoded.") from None
    if not isinstance(record, dict) or record.get("project_id") != project.id:
        raise HTTPException(404, "This record does not belong to the selected project.")
    return {**record, "id": item_id, "learning_status": source.get("status"), "review_status": "unreviewed_note"}


def list_records(client, project, *, summary=False, **filters):
    result = source_list(client, **filters)
    sources = result["sources"]
    if summary:
        items = []
        for source in sources:
            if not belongs_to_project(source, project):
                continue
            labels = source["labels"]
            items.append({
                "id": source_id(source), "type": labels.get(LABEL, "PROJECT_CONTEXT"),
                "title": source.get("title") or "Untitled source", "summary": "",
                "source_agent": labels.get("memora_agent", "Unavailable"), "created_at": source.get("created_at"),
                "learning_status": source.get("status"),
            })
        return {"items": items, "total": result.get("total"), "next": result.get("next")}

    def read(source):
        item_id = source_id(source)
        try:
            return detail(client, project, item_id, source)
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            return None

    unique = {source_id(source): source for source in sources}
    with ThreadPoolExecutor(max_workers=5) as pool:
        items = [item for item in pool.map(read, unique.values()) if item is not None]
    return {"items": items, "total": result.get("total"), "next": result.get("next")}


def signature(record):
    return tuple(normalize(record.get(field, "")) for field in ("type", "title", "summary", "details"))


def attribution(record):
    return {field: record.get(field, "") for field in ("source_agent", "source_session", "source_reference", "evidence")}


def similar_records(client, project, record):
    search = client.request("POST", "/v1/search", body={
        "q": record["title"], "limit": 5, "labels": {LABEL: record["type"]},
    })
    recent = [item for item in list_records(client, project, kind=record["type"], limit=5)["items"]
              if not item.get("source_text_unavailable")]
    seen = {item["id"] for item in recent}
    for match in search.get("memories", []):
        source = match.get("source") or {}
        candidate = source.get("id")
        if not isinstance(candidate, str):
            continue
        candidate = candidate.removeprefix("source:")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", candidate) or candidate in seen:
            continue
        seen.add(candidate)
        try:
            item = detail(client, project, candidate)
            if not item.get("source_text_unavailable"):
                recent.append(item)
        except HTTPException as error:
            if error.status_code != 404:
                raise
    return recent


def submit(client, project, data, *, previous=None, workflow=None):
    with client.submission_lock:
        return _submit(client, project, data, previous=previous, workflow=workflow)


def update_record(client, project, item_id, data):
    with client.submission_lock:
        previous = detail(client, project, item_id, fresh=True)
        external_id = previous.get("external_id")
        if (previous.get("source_text_unavailable") or previous.get("handoff") or previous.get("workflow")
                or not isinstance(external_id, str)
                or not re.fullmatch(rf"memora-{re.escape(project.id)}-[a-f0-9]{{64}}", external_id)):
            raise HTTPException(409, "This source cannot be edited using the engineering record form.")
        if data.type != previous["type"]:
            raise HTTPException(422, "The engineering record category cannot be changed.")
        data = data.model_copy(update={"source_agent": previous["source_agent"]})
        return _submit(client, project, data, previous=previous)


def _submit(client, project, data, *, previous=None, workflow=None):
    if isinstance(data, HandoffInput):
        handoff = data.model_dump(mode="json")
        sections = []
        for field in ("completed", "verified_findings", "files_modified", "blockers", "next_steps"):
            if handoff[field]:
                sections.append(f"{field.replace('_', ' ').capitalize()}: " + "; ".join(handoff[field]))
        if handoff["failed_attempts"]:
            sections.append("Failed approaches: " + "; ".join(
                f"{item['approach']} ({item['reason']})" for item in handoff["failed_attempts"]
            ))
        record = {
            "type": Category.HANDOFF.value, "title": data.task, "summary": f"Handoff {data.status.replace('_', ' ')}",
            "details": "\n".join(sections), "source_agent": data.source_agent, "handoff": handoff,
            "related_memories": data.related_memories,
        }
        record["completed_at"] = (
            (previous or {}).get("completed_at") or utc_now().isoformat()
        ) if data.status == "completed" else None
    else:
        assert isinstance(data, MemoryInput)
        record = data.model_dump(mode="json")
        if previous and previous.get("attributions"):
            record["attributions"] = previous["attributions"]
    if workflow:
        record["workflow"] = workflow
    fingerprint = signature(record) if not workflow else (*signature(record), workflow)
    digest = hashlib.sha256(json.dumps(fingerprint, ensure_ascii=False).encode()).hexdigest()
    external_id = previous["external_id"] if previous else f"memora-{project.id}-{digest}"
    record.update(
        project_id=project.id, external_id=external_id,
        created_at=previous["created_at"] if previous else utc_now().isoformat(),
        updated_at=utc_now().isoformat(),
    )
    if SECRET.search(serialize(record)):
        raise HTTPException(422, "Remove credentials from the submission.")
    duplicate = False
    if not previous:
        matches = source_list(client, external_id=external_id, limit=1)["sources"]
        if matches:
            existing = detail(client, project, source_id(matches[0]), matches[0], fresh=True)
            if existing.get("source_text_unavailable"):
                raise HTTPException(409, "Remove the unavailable source before resubmitting this record.")
            if isinstance(data, MemoryInput) and signature(existing) != signature(record):
                raise HTTPException(409, "This submission belongs to a record that has been edited. Open the existing record to revise it.")
            attributions = existing.get("attributions") or [attribution(existing)]
            contributor = attribution(record)
            if isinstance(data, HandoffInput) or contributor in attributions:
                return {**existing, "duplicate": True}
            updated_at = record["updated_at"]
            record = {key: value for key, value in existing.items()
                      if key not in {"id", "learning_status", "review_status"}}
            record.update(attributions=[*attributions, contributor], updated_at=updated_at)
            duplicate = True
        elif isinstance(data, MemoryInput) and not workflow:
            for item in similar_records(client, project, record):
                similarity = [SequenceMatcher(None, left, right).ratio()
                              for left, right in zip(signature(record), signature(item))]
                if min(similarity) >= 0.93:
                    raise HTTPException(409, f"A similar engineering record already exists ({item['id']}). Review it before submitting.")
    text = serialize(record)
    if len(text) > 90_000:
        raise HTTPException(422, "Shorten the submission so it fits in one Geniffy source-text page.")
    labels = {
        "memora_app": "record", "memora_project_id": project.id, LABEL: record["type"],
        "project": project.name, "memora_agent": record["source_agent"],
    }
    if record.get("workflow"):
        labels["memora_workflow"] = record["workflow"]["kind"]
    if record.get("handoff"):
        labels["memora_handoff_status"] = record["handoff"]["status"]
    result = client.request("POST", "/v1/memories", body={
        "title": record["title"], "text": text, "external_id": external_id, "labels": labels,
    })
    source = result.get("source")
    item_id = source_id(source)
    if previous and previous["id"] != item_id:
        client.invalidate_memory(previous["id"])
    client.invalidate_memory(item_id)
    return {
        **record, "id": item_id, "learning_status": source.get("status"),
        "review_status": "unreviewed_note", "duplicate": duplicate,
    }
