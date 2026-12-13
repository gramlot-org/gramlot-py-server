"""The envelope of ``POST /gramlot/rpc`` for the tests of every adapter (GC-230-020)."""
from uuid import uuid4

from genro_tytx import from_tytx, to_tytx
from gramlot.documents import is_answer, read_answer

RPC_HEADERS = {"content-type": "application/json"}


def envelope(page_id, name="main", params=None, content_type="source"):
    """The request envelope as TYTX text: the fragment ``main`` by default."""
    return to_tytx({"id": uuid4().hex, "pageId": page_id, "contentType": content_type,
                    "name": name, "params": {} if params is None else params})


def rpc_value(text):
    """The value of the RPC answer ``text`` (GC-230 §020): its first Bag block, else the ``value``
    of the envelope; fails on an outcome."""
    response, blocks = read_answer(text)
    assert "error" not in response, response["error"]
    return blocks[0] if blocks else response["value"]


def rpc_source(text):
    """The Source Bag of the RPC answer ``text``; fails on an outcome."""
    return rpc_value(text)


def rpc_outcome(text):
    """The ``code`` of the outcome of the RPC answer ``text``; fails on a value."""
    response, _ = read_answer(text)
    assert "error" in response, response
    return response["error"]["code"]


def server_message(text):
    """The message ``text`` that a server sends on a WebSocket channel, as one dictionary. An RPC
    answer gives its envelope with ``value``, the Bag block when there is one; any other message
    (a push of the PageStore) is one TYTX value."""
    if not is_answer(text):
        return from_tytx(text)
    response, blocks = read_answer(text)
    if blocks:
        response["value"] = blocks[0]
    return response
