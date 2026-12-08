"""End-to-end verification of the four P0 fixes against the real engine.

Run from the repo root with the project interpreter:
    /opt/homebrew/Caskroom/miniconda/base/bin/python scripts/verify_p0_fixes.py

Starts a real uvicorn server on a free port with a throwaway DATA_DIR, drives it
with real HTTP requests (so the concurrency case is genuinely concurrent), and
prints the numbers each fix is judged by.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PYTHON = sys.executable


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def close(a: float, b: float, tolerance: float = 0.01) -> bool:
    """Same tolerance the test suite uses for engine measurements."""
    return abs(a - b) <= tolerance


def request(base: str, method: str, path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method,
        headers={"content-type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as response:
            payload = response.read()
            return response.status, payload
    except urllib.error.HTTPError as failure:
        return failure.code, failure.read()


def json_request(base: str, method: str, path: str, body: dict | None = None) -> dict:
    status, payload = request(base, method, path, body)
    return {"status": status, **json.loads(payload)}


def load_env() -> dict[str, str]:
    """`.env`, exactly as the test suite reads it (`conftest.py`)."""
    values: dict[str, str] = {}
    env_file = REPO / ".env"
    if env_file.is_file():
        for raw in env_file.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def main() -> int:
    data_dir = Path(tempfile.mkdtemp(prefix="p0-verify-data-"))
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        **load_env(),
        "DATA_DIR": str(data_dir),
        "PYTHONPATH": str(REPO / "server"),
        "PYTHONUNBUFFERED": "1",
    }
    print(f"engine={env.get('SOLIDCRAFT_CLI')} data_dir={data_dir} port={port}")
    server = subprocess.Popen(
        [PYTHON, "-m", "uvicorn", "app.main:app", "--port", str(port), "--log-level", "warning"],
        cwd=REPO,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        healthy = False
        for _ in range(120):
            if server.poll() is not None:
                output = server.stdout.read() if server.stdout else ""
                raise SystemExit(f"server exited early:\n{output}")
            try:
                status, body = request(base, "GET", "/api/health")
                if status == 200:
                    healthy = True
                    break
            except (urllib.error.URLError, ConnectionError):
                pass
            time.sleep(0.5)
        if not healthy:
            raise SystemExit("server did not become healthy")

        created = json_request(base, "POST", "/api/records", {"template_id": "housing"})
        record_id = created["record_id"]
        print(f"engine={created['engine_version']} record={record_id}")
        print(f"revision 1: volume={created['volume_mm3']} mass={created['bom']['mass_g']} g")

        # -- P0-3: concurrent writes ---------------------------------------
        writers = 4
        barrier = threading.Barrier(writers)
        results: list[dict] = [{} for _ in range(writers)]
        lengths = [f"{45 + index * 15} mm" for index in range(writers)]

        def edit(index: int) -> None:
            barrier.wait(timeout=60)
            results[index] = json_request(
                base,
                "POST",
                f"/api/records/{record_id}/parameters",
                {"changes": {"cavity_length": lengths[index]}, "source_channel": "direct_edit"},
            )

        threads = [threading.Thread(target=edit, args=(i,)) for i in range(writers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=600)

        statuses = [result["status"] for result in results]
        revisions = sorted(result.get("revision", -1) for result in results)
        log = json_request(base, "GET", f"/api/records/{record_id}/changes")["changes"]
        sequences = [line["sequence"] for line in log]
        print("\nP0-3 concurrent writes")
        print(f"  statuses={statuses} revisions={revisions}")
        print(f"  log sequences={sequences}")
        assert statuses == [200] * writers, statuses
        assert revisions == list(range(2, 2 + writers)), revisions
        assert len(set(sequences)) == len(sequences), sequences

        # -- P0-1: replay is bounded by its own position --------------------
        carried = json_request(
            base,
            "POST",
            f"/api/records/{record_id}/parameters",
            {"changes": {"draft_angle": "3 deg"}, "source_channel": "direct_edit"},
        )
        rebuilt = json_request(
            base,
            "POST",
            f"/api/records/{record_id}/parameters",
            {"changes": {"wall_thickness": "4 mm"}, "source_channel": "direct_edit"},
        )
        lines = json_request(base, "GET", f"/api/records/{record_id}/changes")["changes"]
        derived = data_dir / "records" / record_id / "derived"

        def built_at_or_before(position: int) -> str:
            """Newest revision <= position with *both* files on disk."""
            built = [
                number
                for number in (
                    int(path.stem.split("-")[1]) for path in derived.glob("design-*.glb")
                )
                if number <= position
                and (derived / f"design-{number:04d}.step").is_file()
            ]
            return f"design-{max(built):04d}.glb" if built else "none"

        position = carried["revision"]
        replay = json_request(base, "GET", f"/api/records/{record_id}/replay/{position}")
        expected = built_at_or_before(position)
        print("\nP0-1 replay bound")
        print(f"  lines 2..{position - 1} = {writers} concurrent rebuilds, each with its own build")
        print(f"  carried line {position}: geometry_pending revision="
              f"{carried['geometry_pending']['revision']}")
        print(f"  later line {rebuilt['revision']}: glb={rebuilt['glb_url'].rsplit('/', 1)[-1]} "
              f"volume={rebuilt['volume_mm3']}")
        print(f"  replay/{position}: glb={replay['glb_url'].rsplit('/', 1)[-1]} "
              f"volume={replay['volume_mm3']}")
        print(f"  newest build at or before {position} on disk: {expected}")
        print(f"  line {position} recorded volume="
              f"{lines[position - 1]['quality']['volume_mm3']}")
        assert replay["glb_url"].endswith(expected), replay["glb_url"]
        assert not replay["glb_url"].endswith(f"design-{rebuilt['revision']:04d}.glb")
        assert replay["volume_mm3"] == lines[position - 1]["quality"]["volume_mm3"]

        # The clean single-build case, on its own record: a record-tier line
        # written by revision 2 must replay to revision 1's model, not revision
        # 3's, and its volume must be the one line 2 recorded.
        fresh = json_request(base, "POST", "/api/records", {"template_id": "bracket"})
        fresh_id = fresh["record_id"]
        carried_2 = json_request(
            base,
            "POST",
            f"/api/records/{fresh_id}/parameters",
            {"changes": {"draft_angle": "3 deg"}, "source_channel": "direct_edit"},
        )
        rebuilt_3 = json_request(
            base,
            "POST",
            f"/api/records/{fresh_id}/parameters",
            {"changes": {"width": "80 mm"}, "source_channel": "direct_edit"},
        )
        replayed_2 = json_request(base, "GET", f"/api/records/{fresh_id}/replay/2")
        print(f"  fresh record: line2 pending={carried_2['geometry_pending']['revision']}, "
              f"line3 glb={rebuilt_3['glb_url'].rsplit('/', 1)[-1]}, "
              f"replay/2 glb={replayed_2['glb_url'].rsplit('/', 1)[-1]} "
              f"volume={replayed_2['volume_mm3']}")
        assert replayed_2["glb_url"].endswith("design-0001.glb"), replayed_2["glb_url"]
        assert close(replayed_2["volume_mm3"], fresh["volume_mm3"]), (
            replayed_2["volume_mm3"],
            fresh["volume_mm3"],
        )

        # -- P0-2: material change writes no geometry ----------------------
        derived = data_dir / "records" / record_id / "derived"
        before = sorted(path.name for path in derived.iterdir() if path.is_file())
        head = json_request(base, "GET", f"/api/records/{record_id}")
        switched = json_request(
            base, "PUT", f"/api/rfqs/{record_id}/material", {"grade": "PP-T20"}
        )
        after = sorted(path.name for path in derived.iterdir() if path.is_file())
        read_back = json_request(base, "GET", f"/api/records/{record_id}")
        archive_status, archive_bytes = request(
            base, "GET", f"/api/records/{record_id}/deliverable"
        )
        archive = zipfile.ZipFile(io.BytesIO(archive_bytes))
        report = archive.read("report.html").decode("utf-8")
        step = archive.read("deliverable.step")
        print("\nP0-2 material change")
        print(f"  derived before={before}")
        print(f"  derived after ={after}")
        print(f"  head volume={head['volume_mm3']}  switched volume={switched['volume_mm3']} "
              f"read-back volume={read_back['volume_mm3']}")
        print(f"  new mass={switched['bom']['mass_g']} g at density "
              f"{switched['bom']['density_g_cm3']}")
        print(f"  deliverable: {archive_status}, report quotes "
              f"{head['volume_mm3']:.2f} mm³, step={len(step)} bytes")
        assert after == before, "material change produced derived files"
        assert switched["volume_mm3"] == read_back["volume_mm3"] == head["volume_mm3"]
        assert f"{head['volume_mm3']:.2f} mm³" in report
        # The STEP the archive ships is the newest build on disk, byte-for-byte.
        newest_step = sorted(derived.glob("*.step"))[-1]
        print(f"  shipped step == {newest_step.name}: {step == newest_step.read_bytes()}")
        assert step == newest_step.read_bytes()

        # -- P1-4: an infinite density is refused -------------------------
        raw = urllib.request.Request(
            base + f"/api/rfqs/{record_id}/material",
            data=b'{"grade": "PP-T20 XZ9", "density_g_cm3": Infinity}',
            method="PUT",
            headers={"content-type": "application/json"},
        )
        try:
            with urllib.request.urlopen(raw, timeout=60) as response:
                inf_status = response.status
        except urllib.error.HTTPError as failure:
            inf_status = failure.code
        finite = json_request(
            base,
            "PUT",
            f"/api/rfqs/{record_id}/material",
            {"grade": "PA66-GF30", "density_g_cm3": 1.36},
        )
        material_file = (data_dir / "records" / record_id / "rfq.json").read_text(encoding="utf-8")
        print("\nP1-4 density")
        print(f"  Infinity -> status={inf_status} (expect 422)")
        print(f"  finite 1.36 -> status={finite['status']} mass={finite['bom']['mass_g']} g")
        print(f"  rfq.json contains non-JSON constants: "
              f"{'Infinity' in material_file or 'NaN' in material_file}")
        assert inf_status == 422, inf_status
        assert finite["status"] == 200
        assert "Infinity" not in material_file and "NaN" not in material_file
        parsed = json.loads(material_file, parse_constant=lambda name: (_ for _ in ()).throw(
            AssertionError(f"non-JSON constant on disk: {name}")
        ))
        print(f"  rfq.json is strict JSON: density={parsed['material']['density_g_cm3']}")

        # -- P0-4: an orphan GLB is not a build ----------------------------
        # A failed export used to leave `design-NNNN.glb` with no STEP, and the
        # next settlement adopted it.  The real failure cannot be injected over
        # HTTP, so the *state* it produced is reproduced exactly: a GLB whose
        # STEP is missing.  Nothing may treat that revision as built.
        fresh_derived = data_dir / "records" / fresh_id / "derived"
        (fresh_derived / "design-0003.step").unlink()
        orphan_carry = json_request(
            base,
            "POST",
            f"/api/records/{fresh_id}/parameters",
            {"changes": {"draft_angle": "4 deg"}, "source_channel": "direct_edit"},
        )
        fresh_step = request(base, "GET", f"/api/records/{fresh_id}/export/step")
        print("\nP0-4 orphan geometry")
        print(f"  deleted design-0003.step; files="
              f"{sorted(p.name for p in fresh_derived.iterdir())}")
        print(f"  next record-tier change carried from: "
              f"{orphan_carry['geometry_pending']['revision']} "
              f"(glb={orphan_carry['glb_url'].rsplit('/', 1)[-1]})")
        print(f"  export/step -> {fresh_step[0]} ({len(fresh_step[1])} bytes, "
              f"must be design-0001's STEP, not the orphan)")
        assert orphan_carry["geometry_pending"]["revision"] == 1, orphan_carry
        assert fresh_step[0] == 200
        assert fresh_step[1] == (fresh_derived / "design-0001.step").read_bytes()

        print("\nALL CHECKS PASSED")
        return 0
    finally:
        server.terminate()
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
