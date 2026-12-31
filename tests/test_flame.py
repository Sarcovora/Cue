"""The flame graph profiler (cue/flame.py): stacks, folding, the picture, the workload."""
import sys
import threading
import time
import xml.etree.ElementTree as ET

import pytest

from cue import flame


def test_folded_round_trip_and_merge():
    f = flame.Folded()
    f.add(("a", "b"), 3)
    f.add(("a", "b"), 2)
    f.add(("a",), 1)
    assert f.stacks == {("a", "b"): 5, ("a",): 1} and f.total == 6
    assert f.text() == "a 1\na;b 5\n"
    assert flame.Folded.parse(f.text()).stacks == f.stacks


def test_frame_names_cannot_break_the_folded_format():
    f = flame.Folded()
    f.add(("x;y\nz",), 1)
    assert flame.Folded.parse(f.text()).stacks == {("x,y z",): 1}


def test_self_time_and_inclusive_time():
    f = flame.Folded()
    f.add(("a", "b"), 6)
    f.add(("a", "b", "a"), 1)     # recursion counts once in the inclusive time
    f.add(("a",), 3)
    rows = {r.name: (r.self_us, r.total_us) for r in f.table()}
    assert rows == {"a": (4, 10), "b": (6, 7)}


def test_sampler_finds_the_busy_function_and_skips_waiting_threads():
    stop = threading.Event()

    def parked():
        stop.wait()

    def spin(until):
        while time.perf_counter() < until:
            sum(range(50))

    t = threading.Thread(target=parked)
    t.start()
    try:
        with flame.Sampler(interval_ms=1) as s:
            spin(time.perf_counter() + 0.3)
    finally:
        stop.set()
        t.join()
    names = {r.name.split(" ")[0].split(".")[-1]: r.total_us for r in s.folded.table()}
    assert names["spin"] > 0.7 * s.folded.total
    assert "parked" not in names


def test_sample_weights_add_up_to_the_time_spent():
    def spin(until):
        while time.perf_counter() < until:
            sum(range(50))

    with flame.Sampler(interval_ms=1) as s:
        spin(time.perf_counter() + 0.3)
    assert 200_000 < s.folded.total < 450_000      # microseconds, not a count of samples


@pytest.mark.parametrize("tick", [0, 0.0156], ids=["fine timer", "windows timer"])
def test_sampler_is_not_locked_out_when_it_loses_its_turn(monkeypatch, tick):
    """The program can take over while a sample is being named (a file read, a slow machine). The
    sampler must get back in soon after, or the rest of the run goes missing."""
    short, before, switch = flame._short, sys.getswitchinterval(), sys.setswitchinterval
    beats, over, entered = [0], threading.Event(), 0.0
    lost: list[tuple[float, float]] = []       # each turn lost: when, and how long until back in
    samples: list[tuple[float, int]] = []      # each sample of the program: when, and its weight

    def lose_a_turn(path):
        start, seen = time.perf_counter(), beats[0]
        while beats[0] == seen and not over.is_set():      # until the program has really run
            time.sleep(0.002)
        if beats[0] != seen:
            lost.append((start, time.perf_counter() - start))
        return short(path)

    monkeypatch.setattr(flame, "_short", lose_a_turn)
    # However short the wait for a turn is set, Windows can round it up to its 15.6 ms clock tick.
    monkeypatch.setattr(sys, "setswitchinterval", lambda s: switch(max(s, tick)))
    s = flame.Sampler(interval_ms=1)
    add = s.folded.add

    def record(stack, us):
        if any(".program " in name for name in stack):
            samples.append((time.perf_counter(), us))
        add(stack, us)

    monkeypatch.setattr(s.folded, "add", record)

    def program():
        # Busy until the sampler has lost its turn and come back, however long this machine takes.
        # It never waits, so the sampler gets in only by asking for a turn. The limit is for a hang.
        nonlocal entered
        entered = time.perf_counter()
        with s:
            while (len(lost) < 3 or len(samples) < 6) and time.perf_counter() < entered + 30:
                beats[0] += 1
                sum(range(50))
            over.set()

    t = threading.Thread(target=program)       # its own thread, for a stack of a few functions
    try:
        t.start()
        t.join()
    finally:
        switch(before)
    assert len(lost) >= 3 and len(samples) >= 6
    # The quickest return: a busy machine delays some of them, but a sampler that is locked out (it
    # once asked for its turn only after a whole second) is late every time.
    assert tick / 2 < min(wait for _, wait in lost) < 0.25
    # Time that passes while the first sample is named belongs to the next one; none counts twice.
    naming = max(start for start, _ in lost if start < samples[0][0])
    rounding = len(samples)                    # microseconds
    assert sum(us for _, us in samples[1:]) >= (samples[-2][0] - naming) * 1e6 - rounding
    assert sum(us for _, us in samples) <= (samples[-1][0] - entered) * 1e6 + rounding


def test_svg_is_valid_escaped_and_hides_slivers():
    f = flame.Folded()
    f.add(("main", "<lambda> & co"), 100_000)
    f.add(("main", "sliver"), 1)
    svg = flame.render_svg(f, title="T <1>")
    ET.fromstring(svg)
    assert "&lt;lambda&gt; &amp; co" in svg and "sliver" not in svg
    assert "http" not in svg.replace("http://www.w3.org/2000/svg", "")   # nothing loaded from outside


def test_diff_colours_growth_red_and_savings_blue():
    before, after = flame.Folded(), flame.Folded()
    before.add(("main", "faster"), 80)
    before.add(("main", "slower"), 20)
    after.add(("main", "faster"), 20)
    after.add(("main", "slower"), 80)
    root = ET.fromstring(flame.render_svg(after, before=before))
    fill = {}
    for g in root.iter("{http://www.w3.org/2000/svg}g"):
        if g.get("data-n"):
            r, _, b = (int(x) for x in g.find("{http://www.w3.org/2000/svg}rect").get("fill")[4:-1].split(","))
            fill[g.get("data-n")] = r - b
    assert fill["slower"] > 0 > fill["faster"]


async def test_workload_runs_the_real_pipeline(tmp_path):
    r = await flame.run_text(rounds=1, max_words=60, packs=tmp_path)
    assert r.fragments >= 5 and r.deltas > r.fragments
    assert len(r.asr_us) >= 10 and len(r.send_us) == r.deltas + r.fragments


def test_every_stack_is_read_whole(monkeypatch):
    """Looking up a source line reads a file, which lets the program run on: the whole stack must
    be read before that, or its bottom is cut off."""
    monkeypatch.setattr(flame, "_short", lambda path: "cue/x.py")
    monkeypatch.setattr(flame.linecache, "getline", lambda *a: time.sleep(0.002) or "code")

    def deep(n):
        if n:
            return deep(n - 1)
        [str(i) for i in range(2000)]

    with flame.Sampler(interval_ms=1) as s:
        until = time.perf_counter() + 0.4
        while time.perf_counter() < until:
            deep(40)
    roots = {k[0] for k in s.folded.stacks}
    assert len(roots) == 1, roots
