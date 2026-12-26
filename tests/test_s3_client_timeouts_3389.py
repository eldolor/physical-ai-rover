"""3.389: the evaluation shelf's and the inventory store's S3 clients are
bounded as 3.380.M bounded the walks service's."""
from __future__ import annotations

import time

import pytest

from control import walk_store as ws
from control.evaluation_shelf import EvaluationShelfError, S3EvaluationShelf
from control.inventory_store import InventoryStore
from tests.test_pre_e_fixes_3380 import _Silent, _check_bounded, aws_env  # noqa: F401


def test_bar1_the_shelf_builds_a_bounded_client(aws_env):  # noqa: F811
    _check_bounded(S3EvaluationShelf("bk").client)


def test_bar1_the_inventory_store_builds_a_bounded_client(aws_env, tmp_path):  # noqa: F811
    _check_bounded(InventoryStore(str(tmp_path), bucket="bk")._s3())


def _stalled(srv):
    return ws.make_s3_client({"read_timeout": 0.5, "connect_timeout": 0.5},
                             endpoint_url=f"http://127.0.0.1:{srv.port}")


@pytest.mark.timing
def test_bar2_a_stalled_shelf_list_is_an_evaluation_shelf_error(aws_env):  # noqa: F811
    srv = _Silent()
    try:
        shelf = S3EvaluationShelf("bk", client=_stalled(srv))
        t0 = time.monotonic()
        with pytest.raises(EvaluationShelfError):
            shelf.list()
        took = time.monotonic() - t0
    finally:
        srv.close()
    assert took < 10.0, took
    print(f"\n3.389: stalled shelf list() ended in {took:.1f} s")


def test_bar2_a_shelf_url_signs_locally_and_makes_no_call(aws_env):  # noqa: F811
    # url() presigns with no network call, so a stall cannot reach it; its
    # own error path (no credentials) is already EvaluationShelfError.
    srv = _Silent()
    try:
        t0 = time.monotonic()
        url = S3EvaluationShelf("bk", client=_stalled(srv)).url("evaluations/a/b.json")
        assert time.monotonic() - t0 < 2.0
        assert "Signature" in url or "X-Amz" in url
        assert not srv.conns
    finally:
        srv.close()


@pytest.mark.timing
def test_bar2_a_stalled_inventory_upload_is_returned_not_raised(aws_env, tmp_path):  # noqa: F811
    srv = _Silent()
    try:
        store = InventoryStore(str(tmp_path), bucket="bk", client=_stalled(srv))
        t0 = time.monotonic()
        out = store.save("m1", {"objects": []})
        took = time.monotonic() - t0
    finally:
        srv.close()
    assert took < 10.0, took
    assert out["s3"] is None and out["local"] is not None
    assert len(out["errors"]) == 1 and out["errors"][0].startswith("s3:")
    print(f"\n3.389: stalled inventory save() ended in {took:.1f} s: {out['errors'][0][:80]}")
