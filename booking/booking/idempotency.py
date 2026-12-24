from config import db, IdempotencyKey

def check_idempotency(key):
    if not key:
        return None, False

    existing = db.session.get(IdempotencyKey, key)
    if existing:
        return existing.result, True
    return None, False

def store_idempotency_result(key, result):
    """Add the result to the current transaction. The caller commits it."""
    db.session.add(IdempotencyKey(key=key, result=result))
