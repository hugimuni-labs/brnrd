"""Canonical fact bytes shared by the independent checkpoint view digests."""
from contextlib import contextmanager
from contextvars import ContextVar
import json

_batch = ContextVar("checkpoint_fact_encoding", default=None)


def encoded(fact):
    cache = _batch.get()
    key = id(fact)
    if cache is not None and key in cache:
        return cache[key][1]
    value = (json.dumps(fact.row(), sort_keys=True, separators=(",", ":")) + "\n").encode()
    if cache is not None:
        cache[key] = (fact, value)
    return value


@contextmanager
def encode_batch():
    """Share encodings only while the same batch of facts is held by replay."""
    token = _batch.set({})
    try:
        yield
    finally:
        _batch.reset(token)
