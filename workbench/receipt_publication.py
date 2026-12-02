"""Recoverable publication of Dispatch Receipts onto Action Cards.

A Dispatch Receipt has three durable effects, and they must not be confused:

1. the Action Card (with its scoped Action Graph edits) is committed to
   ``projects.json`` -- this is the publication;
2. the receipt identity ``(session_id, turn_index, receipt_hash)`` is claimed
   in a durable ledger so a restart can never apply the same receipt twice;
3. the Markdown overview is a *derived* export of the committed card.

The original code wrote the card, then the Markdown export, then the ledger,
so a failure in either downstream write reported the whole reconciliation as
failed even though the card was already persisted. This module concentrates
the card write and the receipt identity into one recoverable unit:

* the identity is claimed (``pending``) *before* the card write, so an
  interruption between the two leaves the identity claimed rather than lost;
* the card write records the identity inside ``projects.json`` in the same
  atomic write, so recovery can tell whether the card write landed;
* a card-write failure releases the claim so a retry may still apply it;
* after the card write the claim is promoted to ``pending`` -> ``entries``;
  a failure there is logged but never reported as a failed reconciliation,
  because both the card and the recorded identity are already durable;
* Markdown export errors are warnings, never failures.

Recovery is implicit and idempotent. Loading the ledger reconciles every claim
stranded by an interruption against the identities recorded in the card:
a claim whose card write landed is promoted into ``entries`` (at-most-once),
and a claim whose card write never landed is dropped so the receipt is
retried instead of being silently lost. Failing to persist that recovery is
safe: the claim stays ``pending`` on disk and is re-derived from the same card
evidence on the next load, and it is never promoted without that evidence.
The caller holds :data:`PUBLICATION_LOCK` with the card state lock for the
whole transaction.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Set

from storage import atomic_write_json, load_json

RECEIPT_LEDGER_VERSION = 1
RECEIPT_LEDGER_LIMIT = 1000

# Receipt identities recorded inside ``projects.json``, committed by the same
# atomic write as the Action Card. This is the evidence recovery needs to tell
# a stranded claim whose card write landed from one whose card write did not.
RECEIPT_DOC_FIELD = "receipt_ledger"

# Serializes the read-modify-write of the receipt ledger. Callers hold this
# together with the card state lock so the card and its receipt identity are
# published as one ordered transaction.
PUBLICATION_LOCK = threading.Lock()

LoadJson = Callable[[Path], Dict[str, Any]]
WriteJson = Callable[[Path, Dict[str, Any]], None]


def receipt_identity(session_id: str, turn_index: int, digest: str) -> str:
    """Return the durable ``(session_id, turn_index, receipt_hash)`` key."""
    return f"{session_id}:{turn_index}:{digest}"


def _empty_ledger() -> Dict[str, Any]:
    return {"version": RECEIPT_LEDGER_VERSION, "entries": {}, "pending": {}}


def load_receipt_ledger(
    ledger_path: Path, *, load: Optional[LoadJson] = None
) -> Dict[str, Any]:
    """Read the ledger, tolerating a missing or unreadable file."""
    path = Path(ledger_path)
    reader = load or load_json
    if not path.is_file():
        return _empty_ledger()
    try:
        raw = reader(path)
    except (OSError, ValueError, TypeError):
        return _empty_ledger()
    ledger = _empty_ledger()
    if isinstance(raw, dict):
        entries = raw.get("entries")
        pending = raw.get("pending")
        if isinstance(entries, dict):
            ledger["entries"] = dict(entries)
        if isinstance(pending, dict):
            ledger["pending"] = dict(pending)
    return ledger


def prune_receipt_ledger(ledger: Dict[str, Any], *, limit: int = RECEIPT_LEDGER_LIMIT) -> None:
    for field in ("entries", "pending"):
        bucket = ledger.get(field)
        if not isinstance(bucket, dict):
            ledger[field] = {}
            continue
        while len(bucket) > limit:
            bucket.pop(next(iter(bucket)), None)


def save_receipt_ledger(
    ledger: Dict[str, Any], ledger_path: Path, *, write_json: Optional[WriteJson] = None
) -> None:
    """Normalize, bound, and atomically persist the ledger."""
    ledger["version"] = RECEIPT_LEDGER_VERSION
    prune_receipt_ledger(ledger)
    writer = write_json or atomic_write_json
    writer(Path(ledger_path), ledger)


def receipt_is_claimed(ledger: Dict[str, Any], key: str) -> bool:
    """True when the key is already committed or claimed by an earlier run."""
    return key in ledger.get("entries", {}) or key in ledger.get("pending", {})


def receipt_keys_recorded_in_doc(doc: Any) -> Set[str]:
    """Return the receipt identities committed alongside the Action Card."""
    recorded = doc.get(RECEIPT_DOC_FIELD) if isinstance(doc, dict) else None
    return set(recorded) if isinstance(recorded, dict) else set()


def record_receipt_in_doc(
    doc: Dict[str, Any], key: str, now: Any, *, limit: int = RECEIPT_LEDGER_LIMIT
) -> None:
    """Attach the receipt identity to the card so both commit atomically.

    The identity is written in the same ``projects.json`` payload as the card
    mutation. Recovery therefore only treats a stranded claim as applied when
    this record actually landed on disk.
    """
    recorded = doc.get(RECEIPT_DOC_FIELD)
    if not isinstance(recorded, dict):
        recorded = {}
        doc[RECEIPT_DOC_FIELD] = recorded
    recorded[key] = now
    while len(recorded) > limit:
        recorded.pop(next(iter(recorded)), None)


def claim_receipt(ledger: Dict[str, Any], key: str, now: Any) -> None:
    """Record the identity *before* the card write so a crash cannot double-apply."""
    ledger.setdefault("pending", {})[key] = now


def commit_receipt(ledger: Dict[str, Any], key: str, now: Any) -> None:
    """Promote a claim after the card write has been committed."""
    ledger.setdefault("entries", {})[key] = now
    ledger.get("pending", {}).pop(key, None)


def release_receipt(ledger: Dict[str, Any], key: str) -> None:
    """Drop a claim whose card write failed so a retry may still apply it."""
    ledger.get("pending", {}).pop(key, None)


def recover_stranded_claims(
    ledger: Dict[str, Any],
    ledger_path: Path,
    *,
    applied_keys: Iterable[str] = (),
    write_json: Optional[WriteJson] = None,
) -> Dict[str, Any]:
    """Reconcile claims left by an interruption against the committed card.

    The claim and the card write are separate atomic writes, so a ``pending``
    entry whose card write landed is promoted into ``entries`` (at-most-once),
    while a ``pending`` entry whose card write never landed is dropped so the
    receipt can be retried instead of being permanently lost. ``applied_keys``
    carries the identities recorded inside ``projects.json`` -- the evidence
    that separates the two cases.

    Persisting the recovery is best effort. If the ledger cannot be rewritten,
    the in-memory view still reflects the decision for this call, and the
    on-disk claim is re-derived from the same card evidence on the next load.
    A claim is never promoted without that evidence.
    """
    pending = ledger.get("pending")
    if not isinstance(pending, dict) or not pending:
        return ledger
    confirmed = set(applied_keys or ())
    entries = ledger.setdefault("entries", {})
    for key, stamp in list(pending.items()):
        if key in confirmed:
            entries.setdefault(key, stamp)
        pending.pop(key, None)
    try:
        save_receipt_ledger(ledger, ledger_path, write_json=write_json)
    except (OSError, ValueError, TypeError):
        # Keep the recovered view in memory; the on-disk claim is still
        # authoritative and will be recovered again after a restart.
        pass
    return ledger
