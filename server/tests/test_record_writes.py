"""P0-3: one record, one writer at a time.

ADR-0008 makes "two channels edit almost at once" a normal case, so the *server*
has to keep the log coherent — the browser's own queue only covers one tab.  The
sequence of a line is derived by counting the lines already in the file, and the
line is written by a later `append_entry`; without a lock around that whole
stretch both writers read "1 line so far" and both claim sequence 2.

The damage is silent: `_applied_changes` keys on `sequence`, so a duplicate makes
one change vanish from the undo stack, and undoing it removes both lines.  The
tests below assert the only externally visible consequence that matters: every
accepted edit gets its own, increasing sequence, and every accepted edit is in
the log.
"""

import threading

import pytest
from app import intent
from app.settings import Settings
from fastapi.testclient import TestClient


@pytest.fixture
def settings(engine_settings, repo_root, data_dir) -> Settings:
    return Settings(
        solidcraft_cli=engine_settings["cli"],
        solidcraft_version=engine_settings["version"],
        derive_timeout_seconds=float(engine_settings["timeout"]),
        data_dir=data_dir,
        repo_root=repo_root,
    )


@pytest.fixture
def record(settings, monkeypatch) -> dict:
    from app import main

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    client = TestClient(main.create_app())
    created = client.post("/api/records", json={"template_id": "bracket"})
    assert created.status_code == 201, created.text
    return created.json()


def _client():
    """One client per writer: each thread drives the app through its own portal."""
    from app import main

    return TestClient(main.create_app())


def test_concurrent_parameter_edits_get_unique_monotonic_sequences(record):
    """Two edits that arrive together must not both be "revision 2".

    Four writers start on a barrier so they all read the record before any of
    them has appended — the exact interleaving a second tab produces.  Every
    request must be answered with its own revision, and the log must contain
    every edit exactly once.
    """
    record_id = record["record_id"]
    writers = 4
    values = [f"{140 + index * 20} mm" for index in range(writers)]
    barrier = threading.Barrier(writers)

    def edit(index: int) -> None:
        client = _client()
        barrier.wait(timeout=60)
        results[index] = client.post(
            f"/api/records/{record_id}/parameters",
            json={"changes": {"length": values[index]}},
        )

    results: list = [None] * writers
    threads = [threading.Thread(target=edit, args=(index,)) for index in range(writers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert all(result is not None for result in results), "某个写请求没有返回"
    assert [result.status_code for result in results] == [200] * writers, [
        result.text for result in results
    ]

    revisions = sorted(result.json()["revision"] for result in results)
    assert revisions == [2, 3, 4, 5], f"并发写入拿到了重复/跳跃的版本号:{revisions}"

    log = _client().get(f"/api/records/{record_id}/changes").json()["changes"]
    sequences = [line["sequence"] for line in log]
    assert sequences == [1, 2, 3, 4, 5]
    assert len(set(sequences)) == len(sequences), f"sequence 重复:{sequences}"

    # No lost update: each edit is in the log under its own value, and the last
    # line's parameter set is the accumulation of all of them.
    written = {line["changed"]["length"] for line in log[1:]}
    assert written == set(values)
    assert log[-1]["parameters"]["length"] == log[-1]["changed"]["length"]


def test_the_record_lock_is_per_record_and_exclusive(tmp_path):
    """The mutex is a lock, not a semaphore, and one record's lock is its own."""
    first = tmp_path / "record-a" / "intent.jsonl"
    second = tmp_path / "record-b" / "intent.jsonl"

    assert intent.record_lock(first) is intent.record_lock(first)
    assert intent.record_lock(first) is not intent.record_lock(second)

    inside = threading.Event()
    started = threading.Event()
    acquired = threading.Event()

    def hold() -> None:
        with intent.record_lock(first):
            started.set()
            inside.wait(timeout=10)

    def contend() -> None:
        with intent.record_lock(first):
            acquired.set()

    holder = threading.Thread(target=hold)
    holder.start()
    assert started.wait(timeout=10)

    waiter = threading.Thread(target=contend)
    waiter.start()
    assert not acquired.wait(timeout=0.3), "第二把写请求没有被挡在临界区外"

    inside.set()
    holder.join(timeout=10)
    waiter.join(timeout=10)
    assert acquired.is_set()


def test_two_container_edits_arriving_together_do_not_overwrite_each_other(record, settings):
    """`rfq.json` is read-modify-written too, so the *store* needs the same mutex.

    A customer note and an unmet requirement are separate doors onto one file.
    Without the lock the later write replaced the whole document from a stale
    read, and the earlier field disappeared with no error — the commercial
    counterpart of the duplicate-sequence failure.

    Driven at the store seam rather than over HTTP so the property under test is
    the store's own lock, not the route decorator's.
    """
    from app.store import RecordStore

    record_id = record["record_id"]
    store = RecordStore(settings.data_dir / "records")
    paths = store.get(record_id)
    rounds = 8
    barrier = threading.Barrier(rounds * 2)
    failures: list[BaseException] = []

    def note(index: int) -> None:
        try:
            barrier.wait(timeout=60)
            store.update_customer(paths, note=f"备注-{index}")
        except BaseException as error:  # noqa: BLE001 - surfaced below
            failures.append(error)

    def requirement(index: int) -> None:
        try:
            barrier.wait(timeout=60)
            store.add_unmet_requirement(
                paths, text=f"需求-{index}", reason="测试", reason_code="unmappable"
            )
        except BaseException as error:  # noqa: BLE001 - surfaced below
            failures.append(error)

    threads = [threading.Thread(target=note, args=(i,)) for i in range(rounds)] + [
        threading.Thread(target=requirement, args=(i,)) for i in range(rounds)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert failures == [], failures

    # Not one write was lost: the requirement list holds every appended sentence,
    # and the customer note is one that was actually requested (not blank).
    document = store.rfq(paths)
    assert len(document.unmet_requirements) == rounds, [
        item.text for item in document.unmet_requirements
    ]
    assert {item.text for item in document.unmet_requirements} == {
        f"需求-{index}" for index in range(rounds)
    }
    assert document.customer.note.startswith("备注-")
