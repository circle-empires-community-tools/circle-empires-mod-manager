"""Aggregate cumulative local Agent counters in monotonic time."""
from uuid import uuid4


MAX_WINDOW_MS = 60_000
MAX_NUMBER = 2**53 - 1
TRAFFIC_FIELDS = frozenset({
    "rx_bytes", "tx_bytes", "rx_datagrams", "tx_datagrams",
    "keepalive_bytes", "keepalive_datagrams",
})
LOSS_FIELDS = frozenset({
    "local_channel_closed", "local_channel_closed_bytes",
    "local_buffer_full", "local_buffer_full_bytes",
})
QUEUE_FIELDS = frozenset({"queue_bytes", "queue_items"})
PROCESS_FIELDS = frozenset({"cpu_time_ms", "rss_bytes"})
FIELDS = {
    "traffic": TRAFFIC_FIELDS, "loss": LOSS_FIELDS, "queue": QUEUE_FIELDS,
    "process": PROCESS_FIELDS,
}
MISSING_REASONS = frozenset({
    "not_applicable", "unsupported", "no_peer", "baseline_missing",
    "stale", "collector_gap", "capacity",
})


class CounterWindow:
    """One stream and epoch at a time. The caller registers emitted epochs.

    The initial sample is a baseline; later samples represent elapsed intervals.
    An identical timestamp is ignored, including when finishing a short window.
    """

    def __init__(self, stream_id, counter_epoch, context_id, groups, *,
                 window_ms=10_000, sample_ms=1_000, process_instance_id=None):
        self.groups = tuple(dict.fromkeys(groups))
        if not self.groups or not FIELDS.keys() >= set(self.groups):
            raise ValueError("unsupported Agent metric groups")
        if not 0 < sample_ms <= window_ms <= MAX_WINDOW_MS:
            raise ValueError("invalid Agent telemetry cadence")
        if "process" in self.groups and (
            type(process_instance_id) is not str or len(process_instance_id) != 32
            or any(c not in "0123456789abcdef" for c in process_instance_id)
        ):
            raise ValueError("invalid process instance ID")
        self.stream_id = stream_id
        self.counter_epoch = counter_epoch
        self.context_id = context_id
        self.window_ms = window_ms
        self.sample_ms = sample_ms
        self.process_instance_id = process_instance_id
        self.window_seq = 0
        self._last_ms = None
        self._last_counters = {}

    def _snapshot(self, metrics, missing):
        values = {}
        absent = {}
        for group in self.groups:
            fields = metrics.get(group)
            if fields is None:
                reason = (missing or {}).get(group, "unsupported")
                if reason not in MISSING_REASONS:
                    raise ValueError("unsupported Agent missing metric reason")
                absent[group] = reason
            elif not fields or not FIELDS[group] >= fields.keys() or any(
                type(value) is not int or not 0 <= value <= MAX_NUMBER
                for value in fields.values()
            ):
                raise ValueError(f"invalid Agent {group} counters")
            else:
                values[group] = dict(fields)
        return values, absent

    def _begin(self, now_ms, snapshot, absent):
        self._start_ms = self._last_ms = now_ms
        self._baseline = self._last = snapshot
        self._baseline_absent = self._last_absent = absent
        self._remember_counters(snapshot)
        self._missing = {}
        self._samples = self._late = 0
        self._queue = {}
        self._rss = {}
        self._rss_overflow = False

    @staticmethod
    def _counter_fields(group, fields):
        if group == "queue":
            return {}
        if group == "process":
            return {"cpu_time_ms": fields["cpu_time_ms"]} if "cpu_time_ms" in fields else {}
        return fields

    def _remember_counters(self, snapshot):
        for group, values in snapshot.items():
            self._last_counters.setdefault(group, {}).update(self._counter_fields(group, values))

    def _row(self, start_ms, end_ms, samples, observed_ms, late):
        duration_ms = end_ms - start_ms
        self.window_seq += 1
        return {
            "stream_id": self.stream_id,
            "counter_epoch": self.counter_epoch,
            "window_seq": self.window_seq,
            "context_id": self.context_id,
            "start_ms": start_ms,
            "duration_ms": duration_ms,
            "coverage": {
                "sample_count": samples,
                "observed_ms": observed_ms,
                "expected_samples": (duration_ms + self.sample_ms - 1) // self.sample_ms,
                "late_sample_count": late,
            },
            "missing": {},
        }

    def _emit(self):
        if self._last_ms == self._start_ms:
            return []
        row = self._row(self._start_ms, self._last_ms, self._samples,
                        self._last_ms - self._start_ms, self._late)
        for group in self.groups:
            reason = self._missing.get(group)
            if group == "process":
                value = self._process_value(reason)
                row[group] = value or None
                if not value:
                    row["missing"][group] = reason or self._baseline_absent.get(
                        group, "capacity" if self._rss_overflow else "baseline_missing"
                    )
            elif group == "queue" and self._queue and not reason:
                row[group] = self._queue.copy()
            elif group != "queue" and group in self._baseline and not reason:
                row[group] = {
                    name: self._last[group][name] - value
                    for name, value in self._baseline[group].items()
                }
            else:
                row[group] = None
                row["missing"][group] = reason or self._baseline_absent.get(group, "collector_gap")
        return [row]

    def _process_value(self, cpu_missing):
        values = self._rss.copy() if not self._rss_overflow else {}
        baseline = self._baseline.get("process", {}).get("cpu_time_ms")
        last = self._last.get("process", {}).get("cpu_time_ms")
        if not cpu_missing and baseline is not None and last is not None:
            values["cpu_time_ms"] = last - baseline
        if values:
            values.update(kind="manager", process_instance_id=self.process_instance_id)
        return values

    def _observe_process_rss(self, snapshot):
        rss = snapshot.get("rss_bytes")
        if rss is None or self._rss_overflow:
            return
        total = self._rss.get("rss_bytes_sum", 0) + rss
        if total > MAX_NUMBER:
            self._rss_overflow = True
            return
        self._rss.update(
            rss_samples=self._rss.get("rss_samples", 0) + 1,
            rss_bytes_sum=total,
            rss_bytes_max=max(self._rss.get("rss_bytes_max", 0), rss),
        )

    def _observe_queue(self, values):
        names = {"queue_samples"} | {
            field + suffix for field in values for suffix in ("_sum", "_max")
        }
        if self._queue and self._queue.keys() != names:
            self._missing["queue"] = "collector_gap"
            return
        self._queue["queue_samples"] = self._queue.get("queue_samples", 0) + 1
        for field, value in values.items():
            total, peak = field + "_sum", field + "_max"
            self._queue[total] = self._queue.get(total, 0) + value
            self._queue[peak] = max(self._queue.get(peak, 0), value)
            if self._queue[total] > MAX_NUMBER:
                self._missing["queue"] = "capacity"

    def sample(self, now_ms, metrics, *, missing=None):
        """Read one snapshot and return any completed wire rows."""
        if type(now_ms) is not int or now_ms < 0 or (
            self._last_ms is not None and now_ms < self._last_ms
        ):
            raise ValueError("non-monotonic Agent telemetry time")
        if now_ms == self._last_ms:
            return []
        snapshot, absent = self._snapshot(metrics, missing)
        if self._last_ms is None:
            self._begin(now_ms, snapshot, absent)
            return []

        elapsed = now_ms - self._last_ms
        reset = any(
            value < self._last_counters.get(group, {}).get(name, value)
            for group, fields in snapshot.items()
            for name, value in self._counter_fields(group, fields).items()
        )
        late = elapsed * 2 > self.sample_ms * 3
        gap = elapsed >= 2 * self.sample_ms or now_ms - self._start_ms > MAX_WINDOW_MS
        if reset or gap:
            rows = self._emit()
            if gap:
                # Long suspension is represented by a bounded gap row at resume.
                row = self._row(max(self._last_ms, now_ms - MAX_WINDOW_MS), now_ms, 1, 0, 1)
                row.update(dict.fromkeys(self.groups))
                row["missing"] = dict.fromkeys(self.groups, "collector_gap")
                rows.append(row)
            if reset:
                self.counter_epoch = uuid4().hex
                self.window_seq = 0
                self._last_counters.clear()
            self._begin(now_ms, snapshot, absent)
            return rows

        for group in self.groups:
            if group == "queue":
                if group in snapshot:
                    if not self._queue:
                        self._missing.pop(group, None)
                    self._observe_queue(snapshot[group])
                elif not self._queue:
                    self._missing[group] = absent[group]
                continue
            if group in absent:
                self._missing.setdefault(group, absent[group])
                continue
            if group == "process":
                self._observe_process_rss(snapshot[group])
                if "cpu_time_ms" not in snapshot[group]:
                    self._missing.setdefault(group, "collector_gap")
            if (self._counter_fields(group, self._baseline.get(group, {})).keys()
                    != self._counter_fields(group, snapshot[group]).keys()):
                self._missing.setdefault(group, "baseline_missing")
        self._samples += 1
        self._late += int(late)
        self._last_ms, self._last, self._last_absent = now_ms, snapshot, absent
        self._remember_counters(snapshot)
        if now_ms - self._start_ms < self.window_ms:
            return []
        rows = self._emit()
        self._begin(now_ms, snapshot, absent)
        return rows

    def finish(self, now_ms, metrics=None, *, missing=None):
        """Close this segment. With no fresh sample, stop at the last observation."""
        rows = self.sample(now_ms, metrics, missing=missing) if metrics is not None else []
        if self._last_ms is not None:
            rows.extend(self._emit())
            self._last_ms = None
        return rows

    def change(self, now_ms, context_id, metrics=None, *, missing=None):
        """Freeze the old context and seed the next with the boundary snapshot."""
        snapshot = None
        if now_ms == self._last_ms:
            snapshot = self._last
            absent = self._last_absent
        elif metrics is not None:
            snapshot, absent = self._snapshot(metrics, missing)
        rows = self.finish(now_ms, metrics, missing=missing)
        self.context_id = context_id
        if snapshot is not None:
            self._begin(now_ms, snapshot, absent)
        return rows

