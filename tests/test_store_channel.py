"""The page identity that the store channel puts in each server message (GC-230 §020)."""
from genro_bag import Bag
from genro_tytx import from_tytx, to_tytx
from gramlot.documents import answer_envelope, read_answer, write_answer

from gramlot_py_server.store_channel import with_page_id


def test_an_answer_changes_only_its_envelope_line():
    source = Bag()
    source["title"] = "Text with ::, Unicode àè and a\nnew line"
    data = Bag()
    data["total"] = 12
    wire = write_answer({"id": "1", "contentType": "source"}, [source, data])
    routed = with_page_id(wire, "child")
    assert answer_envelope(routed) == {"id": "1", "contentType": "source", "__blocks": 2, "pageId": "child"}
    assert routed.partition("\n")[2] == wire.partition("\n")[2]
    envelope, blocks = read_answer(routed)
    assert envelope["pageId"] == "child"
    assert blocks[0]["title"] == source["title"] and blocks[1]["total"] == 12


def test_an_error_answer_keeps_its_outcome():
    error = {"code": "not_found", "name": "EndpointNotFound", "message": "x"}
    wire = write_answer({"id": "2", "contentType": "data", "error": error}, [])
    routed = with_page_id(wire, "page")
    assert answer_envelope(routed) == {"id": "2", "contentType": "data", "error": error, "__blocks": 0,
                                       "pageId": "page"}


def test_a_push_is_one_tytx_value():
    wire = to_tytx({"op": "closed", "pageId": "other"})
    assert from_tytx(with_page_id(wire, "page")) == {"op": "closed", "pageId": "page"}
