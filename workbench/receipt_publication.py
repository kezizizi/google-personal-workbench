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
  interruption between the two leaves the identity already claimed and the
  next reconciliation skips instead of double-applying;
* a card-write failure releases the claim so a retry may still apply it;
* after the card write the claim is promoted to ``pending`` -> ``entries``;
  a failure there is logged but never reported as a failed reconciliation,
  because both the card and the pre-committed claim are already durable;
* Markdown export errors are warnings, never failures.

Recovery is implicit and idempotent: loading the ledger finalizes any claim
stranded by an interruption into ``entries`` (at-most-once), and the caller
holds :data:`PUBLICATION_LOCK` together with the card state lock for the whole
transaction.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from storage import atomic_write_json, load_json

RECEIPT_LEDGER_VERSION = 1
RECEIPT_LEDGER_LIMIT = 1000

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
    write_json: Optional[WriteJson] = None,
) -> Dict[str, Any]:
    """Finalize claims left by an interruption, then return the ledger.

    The card write and the claim are separate atomic writes. An interruption
    between them leaves a ``pending`` entry whose card write may or may not
    have landed, and the two cases are indistinguishable after restart.
    At-most-once therefore treats a stranded claim as applied: it is promoted
    into ``entries`` so the receipt is never applied a second time. Failing to
    persist the promotion is safe too, because the claim stays ``pending`` on
    disk and is recovered again on the next load.
    """
    pending = ledger.get("pending")
    if not isinstance(pending, dict) or not pending:
        return ledger
    entries = ledger.setdefault("entries", {})
    for key, stamp in pending.items():
        entries.setdefault(key, stamp)
    ledger["pending"] = {}
    try:
        save_receipt_ledger(ledger, ledger_path, write_json=write_json)
    except (OSError, ValueError, TypeError):
        # Keep the recovered view in memory; the on-disk pending claim is
        # still authoritative and will be recovered again after a restart.
        pass
    return ledger
