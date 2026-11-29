"""Preserve the extraction, rows and validations displayed by a locked run."""
import json


def read_source_snapshot(cur, workspace_id, document_id, version):
    row = cur.execute(
        """
        SELECT payload_json FROM verification_source_snapshots
        WHERE workspace_id = ? AND document_id = ? AND source_version = ?
        """,
        (workspace_id, document_id, version),
    ).fetchone()
    return json.loads(row["payload_json"]) if row else None


def lock_source_snapshot(cur, workspace_id, document_id, version):
    """Capture once in the same transaction that creates the run."""
    if read_source_snapshot(cur, workspace_id, document_id, version) is not None:
        return
    extraction = cur.execute(
        """
        SELECT e.* FROM extractions e
        JOIN documents d ON d.id = e.document_id AND d.workspace_id = ?
        WHERE e.document_id = ? AND e.version = ? AND d.deleted_at IS NULL
        """,
        (workspace_id, document_id, version),
    ).fetchone()
    if extraction is None:
        return
    ext_id = extraction["id"]
    items = cur.execute(
        "SELECT * FROM line_items WHERE extraction_id = ? ORDER BY line_no",
        (ext_id,),
    ).fetchall()
    validations = cur.execute(
        "SELECT * FROM validations WHERE extraction_id = ?",
        (ext_id,),
    ).fetchall()
    payload = {
        "extraction": dict(extraction),
        "line_items": [dict(row) for row in items],
        "validations": [dict(row) for row in validations],
    }
    cur.execute(
        """
        INSERT INTO verification_source_snapshots (workspace_id, document_id, source_version, payload_json)
        VALUES (?, ?, ?, ?)
        """,
        (workspace_id, document_id, version, json.dumps(payload, ensure_ascii=False)),
    )
