"""Offline Astra20 maintenance tasks.

Two families of small repos share production code within a language. Each ships
a different domain policy, issue, regression suite and independent holdouts.
Keep the templates executable as written. No padding or synthesized test logs.
"""
from dataclasses import dataclass
import json
from pathlib import Path
import random

from .catalog import TaskSpec, apply_reference_fix, inject_hidden_tests, materialize_task

__all__ = ["TASKS", "get_task", "materialize_task", "inject_hidden_tests", "apply_reference_fix"]


@dataclass(frozen=True)
class Issue:
    module: str
    title: str
    contract: str
    source: str
    fixes: tuple
    visible: tuple
    hidden: tuple
    examples: tuple


_EVENTS = '''"""Wire format for append-only event feeds."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import csv
import io
import json


class InvalidEvent(ValueError):
    """The input cannot be represented by our event schema."""


def text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise InvalidEvent(f"{field} must be nonempty text")
    if any(ord(char) < 32 for char in value):
        raise InvalidEvent(f"control character in {field}")
    return value.strip()


def integer(value, field):
    if type(value) is not int:
        raise InvalidEvent(f"{field} must be an integer")
    return value


@dataclass(frozen=True)
class Event:
    id: str
    subject: str
    action: str
    at: int
    value: int = 0
    tag: str = ""

    def __post_init__(self):
        for field in ("id", "subject", "action"):
            normalized = text(getattr(self, field), field)
            object.__setattr__(self, field, normalized)
        if integer(self.at, "at") < 0:
            raise InvalidEvent("negative timestamp")
        integer(self.value, "value")
        if not isinstance(self.tag, str):
            raise InvalidEvent("tag must be text")

    @property
    def day(self):
        return self.at // 86400

    def timestamp(self):
        return datetime.fromtimestamp(self.at, timezone.utc).isoformat()

    def retag(self, tag):
        return replace(self, tag=tag)

    def to_dict(self):
        return {
            "id": self.id,
            "subject": self.subject,
            "at": self.at,
            "action": self.action,
            "tag": self.tag,
            "value": self.value,
        }

    @classmethod
    def from_dict(cls, row):
        if not isinstance(row, dict):
            raise InvalidEvent("expected an object")
        try:
            return cls(**row)
        except TypeError as exc:
            raise InvalidEvent(str(exc)) from exc


FIELDS = ("id", "subject", "at", "action", "value", "tag")


def read_json(source):
    try:
        rows = json.loads(source)
    except json.JSONDecodeError as exc:
        raise InvalidEvent(str(exc)) from exc
    if not isinstance(rows, list):
        raise InvalidEvent("expected an array")
    return list(decode_rows(rows))


def decode_rows(rows):
    for index, row in enumerate(rows, 1):
        try:
            yield Event.from_dict(row)
        except InvalidEvent as exc:
            raise InvalidEvent(f"record {index}: {exc}") from exc


def write_json(events):
    return json.dumps([e.to_dict() for e in events], ensure_ascii=False)


def read_jsonl(source):
    for index, line in enumerate(source.split("\\n"), 1):
        if not line.strip():
            continue
        try:
            yield Event.from_dict(json.loads(line))
        except ValueError as exc:
            raise InvalidEvent(f"line {index}: {exc}") from exc


def write_jsonl(events):
    for event in events:
        yield json.dumps(event.to_dict()) + "\\n"


def read_csv(source):
    reader = csv.DictReader(io.StringIO(source, newline=""))
    if tuple(reader.fieldnames or ()) != FIELDS:
        raise InvalidEvent("unexpected columns")
    for row in reader:
        try:
            row["at"] = int(row["at"])
            row["value"] = int(row["value"])
            yield Event.from_dict(row)
        except (TypeError, ValueError) as exc:
            raise InvalidEvent(f"line {reader.line_num}: {exc}") from exc


def write_csv(events):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=FIELDS)
    writer.writeheader()
    for event in events:
        writer.writerow(event.to_dict())
    return buffer.getvalue()


def loads(source, format):
    if format == "json":
        return read_json(source)
    if format == "jsonl":
        return list(read_jsonl(source))
    if format == "csv":
        return list(read_csv(source))
    raise ValueError(f"unsupported input format: {format}")


def dumps(events, format):
    if format == "json":
        return write_json(events)
    if format == "jsonl":
        return "".join(write_jsonl(events))
    if format == "csv":
        return write_csv(events)
    raise ValueError(f"unsupported output format: {format}")
'''

_STORE = '''"""In-memory event index with atomic batch ingestion and rollback."""
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass

from events import Event, dumps, loads


class DuplicateEvent(ValueError):
    pass


@dataclass(frozen=True)
class Receipt:
    accepted: int
    duplicates: int
    revision: int


class Journal:
    def __init__(self, events=()):
        self._events = {}
        self._subjects = defaultdict(list)
        self._revision = 0
        self.extend(events)

    def __len__(self):
        return len(self._events)

    def __iter__(self):
        return iter(self._events.values())

    def __contains__(self, event_id):
        return event_id in self._events

    def __getitem__(self, event_id):
        return self._events[event_id]

    @property
    def revision(self):
        return self._revision

    @property
    def subjects(self):
        return tuple(sorted(self._subjects))

    def history(self, subject):
        # Sort is stable: ingestion order breaks timestamp ties.
        return sorted(self._subjects.get(subject, ()), key=lambda e: e.at)

    def actions(self):
        return Counter(event.action for event in self)

    def _index(self, event):
        self._events[event.id] = event
        self._subjects[event.subject].append(event)

    def _rebuild(self, events):
        self._events.clear()
        self._subjects.clear()
        for event in events:
            self._index(event)

    def extend(self, events):
        batch = {}
        duplicates = 0
        for event in events:
            if not isinstance(event, Event):
                raise TypeError("expected Event")
            existing = batch.get(event.id) or self._events.get(event.id)
            if existing is None:
                batch[event.id] = event
            elif existing == event:
                duplicates += 1
            else:
                raise DuplicateEvent(event.id)
        for event in batch.values():
            self._index(event)
        if batch:
            self._revision += 1
        return Receipt(len(batch), duplicates, self._revision)

    def append(self, event):
        return self.extend([event])

    def delete(self, event_id):
        event = self._events.pop(event_id)
        group = self._subjects[event.subject]
        group.remove(event)
        if not group:
            del self._subjects[event.subject]
        self._revision += 1
        return event

    def replace(self, event):
        old = self[event.id]
        if old != event:
            self._events[event.id] = event
            self._rebuild(tuple(self))
            self._revision += 1
        return old

    def prune(self, before):
        keep = [e for e in self if e.at >= before]
        removed = len(self) - len(keep)
        if removed:
            self._rebuild(keep)
            self._revision += 1
        return removed

    def clear(self):
        if self._events:
            self._rebuild([])
            self._revision += 1

    @contextmanager
    def transaction(self):
        checkpoint = tuple(self)
        revision = self.revision
        try:
            yield self
        except BaseException:
            self._rebuild(checkpoint)
            self._revision = revision
            raise

    def snapshot(self):
        return tuple(self)

    def fork(self):
        return Journal(self)

    def merge(self, other):
        return self.extend(other.snapshot())

    def export(self, format="json"):
        return dumps(self, format)

    def ingest(self, source, format="json"):
        return self.extend(loads(source, format))

    @classmethod
    def restore(cls, source, format="json"):
        return cls(loads(source, format))

    def partition(self):
        return {
            subject: Journal(self.history(subject))
            for subject in self.subjects
        }

    def counts(self):
        return {
            subject: len(events)
            for subject, events in self._subjects.items()
        }

    def missing(self, ids):
        return [event_id for event_id in ids if event_id not in self]

    def between(self, start, end):
        if end < start:
            raise ValueError("end precedes start")
        return Journal(e for e in self if start <= e.at < end)
'''

_REPORTS = '''"""Stable output formats for subject projections."""
from dataclasses import dataclass
import csv
import io
import json


@dataclass(frozen=True)
class Row:
    subject: str
    count: int
    first: int
    last: int
    result: object

    @classmethod
    def build(cls, history, result):
        if not history:
            raise ValueError("empty history")
        return cls(
            history[0].subject,
            len(history),
            history[0].at,
            history[-1].at,
            result,
        )

    @property
    def duration(self):
        return self.last - self.first

    def record(self):
        return {
            "subject": self.subject,
            "count": self.count,
            "first": self.first,
            "last": self.last,
            "result": self.result,
        }


@dataclass(frozen=True)
class Report:
    rows: tuple

    def __len__(self):
        return len(self.rows)

    def __iter__(self):
        return iter(self.rows)

    def __getitem__(self, subject):
        for row in self.rows:
            if row.subject == subject:
                return row
        raise KeyError(subject)

    @property
    def subjects(self):
        return tuple(row.subject for row in self)

    @property
    def count(self):
        return sum(row.count for row in self)

    def results(self):
        return {row.subject: row.result for row in self}

    def records(self):
        return [row.record() for row in self]

    def top(self, n, field="count"):
        if n < 0:
            raise ValueError("negative limit")
        if field not in ("count", "first", "last", "duration"):
            raise ValueError("unknown sort field")
        ranked = sorted(self, key=lambda r: getattr(r, field), reverse=True)
        return Report(tuple(ranked[:n]))

    def select(self, subjects):
        wanted = set(subjects)
        return Report(tuple(row for row in self if row.subject in wanted))

    def page(self, number, size):
        if number < 1 or size < 1:
            raise ValueError("page and size must be positive")
        start = (number - 1) * size
        return Report(self.rows[start:start + size])

    def pages(self, size):
        if size < 1:
            raise ValueError("invalid page size")
        for offset in range(0, len(self), size):
            yield Report(self.rows[offset:offset + size])

    def describe(self):
        return {
            "subjects": len(self),
            "events": self.count,
            "earliest": min((row.first for row in self), default=None),
            "latest": max((row.last for row in self), default=None),
        }

    def diff(self, newer):
        previous = self.results()
        current = newer.results()
        return {
            "added": sorted(current.keys() - previous.keys()),
            "removed": sorted(previous.keys() - current.keys()),
            "changed": sorted(
                key for key in previous.keys() & current.keys()
                if previous[key] != current[key]
            ),
        }

    def json(self, pretty=False):
        return json.dumps(
            self.records(),
            sort_keys=True,
            ensure_ascii=False,
            indent=2 if pretty else None,
        )

    def jsonl(self):
        for row in self:
            yield json.dumps(row.record()) + "\\n"

    def csv(self):
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["subject", "count", "first", "last", "result"])
        for row in self:
            writer.writerow([
                row.subject, row.count, row.first, row.last,
                json.dumps(row.result, sort_keys=True),
            ])
        return output.getvalue()

    def render(self, format):
        if format == "csv":
            return self.csv()
        if format == "json":
            return self.json()
        if format == "jsonl":
            return "".join(self.jsonl())
        raise ValueError(f"unknown report format: {format}")

    @classmethod
    def parse(cls, source):
        rows = json.loads(source)
        if not isinstance(rows, list):
            raise ValueError("expected a JSON array")
        report = cls(tuple(Row(**row) for row in rows))
        if len(set(report.subjects)) != len(report):
            raise ValueError("duplicate subject")
        return report
'''

_PY_ENGINE = '''"""@TITLE@: ingestion, filtering and subject reports."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
import sys

from events import Event, InvalidEvent, loads
from journal import Journal, DuplicateEvent
from reports import Row, Report


@dataclass(frozen=True)
class Query:
    """A half-open time window with optional subject and action filters."""

    start: int | None = None
    end: int | None = None
    subjects: frozenset | None = None
    actions: frozenset | None = None
    tags: frozenset | None = None
    min_value: int | None = None
    max_value: int | None = None

    def __post_init__(self):
        if self.start is not None and self.end is not None:
            if self.start > self.end:
                raise ValueError("invalid time window")
        if self.min_value is not None and self.max_value is not None:
            if self.min_value > self.max_value:
                raise ValueError("invalid value range")

    def matches(self, event):
        if self.start is not None and event.at < self.start:
            return False
        if self.end is not None and event.at >= self.end:
            return False
        if self.subjects is not None and event.subject not in self.subjects:
            return False
        if self.actions is not None and event.action not in self.actions:
            return False
        if self.tags is not None and event.tag not in self.tags:
            return False
        if self.min_value is not None and event.value < self.min_value:
            return False
        if self.max_value is not None and event.value > self.max_value:
            return False
        return True

    def for_subjects(self, *names):
        return replace(self, subjects=frozenset(names))

    def for_actions(self, *names):
        return replace(self, actions=frozenset(names))

    def for_tags(self, *names):
        return replace(self, tags=frozenset(names))

    def window(self, start, end):
        return replace(self, start=start, end=end)

    def values(self, low, high):
        return replace(self, min_value=low, max_value=high)

    def select(self, events):
        return (event for event in events if self.matches(event))

    def split(self, width):
        """Partition a finite query into adjoining windows."""
        if width <= 0:
            raise ValueError("nonpositive width")
        if self.start is None or self.end is None:
            raise ValueError("finite window required")
        for start in range(self.start, self.end, width):
            yield self.window(start, min(start + width, self.end))


class Timeline:
    """Immutable ordered slice of one subject's activity."""

    def __init__(self, events):
        self.events = tuple(sorted(events, key=lambda event: event.at))
        if len({event.subject for event in self}) > 1:
            raise ValueError("mixed subjects")

    def __iter__(self):
        return iter(self.events)

    def __len__(self):
        return len(self.events)

    def __getitem__(self, index):
        return self.events[index]

    @property
    def start(self):
        return self[0].at if self else None

    @property
    def end(self):
        return self[-1].at if self else None

    @property
    def duration(self):
        return self.end - self.start if self else 0

    def gaps(self):
        for before, after in zip(self, self.events[1:]):
            yield after.at - before.at

    def longest_gap(self):
        return max(self.gaps(), default=0)

    def filter(self, query):
        return Timeline(query.select(self))

    def active_days(self):
        return sorted({event.day for event in self})

    def totals(self):
        by_action = Counter()
        for event in self:
            by_action[event.action] += event.value
        return dict(by_action)

    def counts(self):
        return dict(Counter(event.action for event in self))

    def by_tag(self):
        groups = defaultdict(list)
        for event in self:
            groups[event.tag].append(event)
        return {tag: Timeline(events) for tag, events in groups.items()}

    def changes(self):
        for previous, current in zip(self, self.events[1:]):
            if previous.action != current.action:
                yield previous, current

    def sessions(self, idle):
        if idle < 0:
            raise ValueError("negative idle threshold")
        pending = []
        for event in self:
            if pending and event.at - pending[-1].at > idle:
                yield Timeline(pending)
                pending = []
            pending.append(event)
        if pending:
            yield Timeline(pending)


@POLICY@


class Projection:
    """Read model for one journal. Reuse timelines within a revision."""

    def __init__(self, journal):
        self.journal = journal
        self._revision = journal.revision
        self._timelines = {}

    def invalidate(self):
        self._timelines.clear()
        self._revision = self.journal.revision

    def timeline(self, subject):
        if self.journal.revision != self._revision:
            self.invalidate()
        if subject not in self._timelines:
            self._timelines[subject] = Timeline(self.journal.history(subject))
        return self._timelines[subject]

    def histories(self, query=Query()):
        for subject in self.journal.subjects:
            if query.subjects is not None and subject not in query.subjects:
                continue
            timeline = self.timeline(subject).filter(query)
            if timeline:
                yield timeline

    def result(self, subject, query=Query()):
        history = self.timeline(subject).filter(query)
        return project(history)

    def rows(self, query=Query()):
        for history in self.histories(query):
            yield Row.build(history, project(history))

    def report(self, query=Query()):
        return Report(tuple(self.rows(query)))

    def windows(self, query, width):
        for window in query.split(width):
            yield window.start, self.report(window)

    def daily(self, start_day, days):
        if days < 0:
            raise ValueError("negative day count")
        start = start_day * 86400
        query = Query(start, start + days * 86400)
        return dict(self.windows(query, 86400))

    def as_of(self, timestamp):
        return self.report(Query(end=timestamp + 1))

    def compare(self, before, after):
        return self.report(before).diff(self.report(after))

    def preview(self, events):
        """Show the impact of an import without modifying the journal."""
        fork = self.journal.fork()
        receipt = fork.extend(events)
        next_report = Projection(fork).report()
        return receipt, self.report().diff(next_report)

    def trace(self, subject, query=Query()):
        """Yield the projected state immediately after each accepted event."""
        history = self.timeline(subject).filter(query)
        for index, event in enumerate(history, start=1):
            prefix = Timeline(history[:index])
            yield event.id, project(prefix)

    def session_rows(self, subject, idle):
        history = self.timeline(subject)
        for session in history.sessions(idle):
            yield Row.build(session, project(session))

    def latest(self, subject):
        history = self.timeline(subject)
        if not history:
            return None
        return history[-1]

    def by_tag(self, subject):
        return {
            tag: project(timeline)
            for tag, timeline in self.timeline(subject).by_tag().items()
        }

    def activity(self, query=Query()):
        return {
            history[0].subject: {
                "duration": history.duration,
                "max_idle": history.longest_gap(),
                "days": history.active_days(),
                "actions": history.counts(),
            }
            for history in self.histories(query)
        }


@dataclass
class ImportStats:
    sources: int = 0
    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0

    def record(self, receipt):
        self.sources += 1
        self.accepted += receipt.accepted
        self.duplicates += receipt.duplicates

    def summary(self):
        return (
            f"{self.sources} imported, {self.rejected} rejected, "
            f"{self.accepted} events, {self.duplicates} duplicates"
        )


class Importer:
    """Load a collection of feeds in caller-defined priority order."""

    def __init__(self, journal, strict=True):
        self.journal = journal
        self.strict = strict
        self.errors = []

    def read(self, source, format, query):
        events = loads(source, format)
        return self.journal.extend(query.select(events))

    def batch(self, sources, query=Query()):
        stats = ImportStats()
        self.errors.clear()
        with self.journal.transaction():
            for name, source, format in sources:
                try:
                    receipt = self.read(source, format, query)
                except (InvalidEvent, DuplicateEvent) as exc:
                    if self.strict:
                        raise
                    self.errors.append((name, str(exc)))
                    stats.rejected += 1
                else:
                    stats.record(receipt)
        return stats

    def files(self, paths, query=Query()):
        def sources():
            for path in paths:
                name = Path(path)
                format = name.suffix.lstrip(".").lower()
                yield str(name), name.read_text(encoding="utf-8"), format

        return self.batch(sources(), query)


def summarize(events, query=Query()):
    journal = Journal(events)
    return Projection(journal).report(query)


def convert(source, input_format, output_format, query=Query()):
    events = loads(source, input_format)
    report = summarize(events, query)
    return report.render(output_format)


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="*", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--format", choices=["csv", "json", "jsonl"], default="json")
    parser.add_argument("--stdin-format", choices=["csv", "json", "jsonl"], default="json")
    parser.add_argument("--subject", action="append")
    parser.add_argument("--action", action="append")
    parser.add_argument("--tag", action="append")
    parser.add_argument("--start", type=int)
    parser.add_argument("--end", type=int)
    parser.add_argument("--min-value", type=int)
    parser.add_argument("--max-value", type=int)
    parser.add_argument("--top", type=int)
    parser.add_argument("--rank", choices=["count", "duration", "last"], default="count")
    parser.add_argument("--skip-invalid", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    if args.top is not None and args.top < 0:
        parser.error("top must be nonnegative")
    return args


def build_query(args):
    query = Query(args.start, args.end)
    if args.subject:
        query = query.for_subjects(*args.subject)
    if args.action:
        query = query.for_actions(*args.action)
    if args.tag:
        query = query.for_tags(*args.tag)
    return query.values(args.min_value, args.max_value)


def run(args, stdin, stderr):
    journal = Journal()
    query = build_query(args)
    importer = Importer(journal, strict=not args.skip_invalid)
    if args.inputs:
        stats = importer.files(args.inputs, query)
    else:
        source = ("stdin", stdin.read(), args.stdin_format)
        stats = importer.batch([source], query)

    for name, error in importer.errors:
        print(f"{name}: {error}", file=stderr)
    if args.verbose:
        print(stats.summary(), file=stderr)

    report = Projection(journal).report()
    if args.top is not None:
        report = report.top(args.top, args.rank)
    return report.render(args.format)


def main(argv=None):
    args = parse_args(argv)
    try:
        result = run(args, sys.stdin, sys.stderr)
        if args.output:
            args.output.write_text(result, encoding="utf-8")
        else:
            sys.stdout.write(result)
            if not result.endswith("\\n"):
                sys.stdout.write("\\n")
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
'''

# Each case is a descriptive name, a compact feed and an independently
# specified expected result. Expand feeds to ordinary Event objects on disk.
_PY = (
    Issue("occupancy", "Conference room occupancy",
          "Count distinct badge tags currently inside. Repeated entries have no effect. "
          "Exit removes only that badge. Evacuation clears the room. Ignore unknown scans.",
          '''def project(history):
    inside = []
    for scan in history:
        if scan.action == "enter":
            inside.append(scan.tag)
        elif scan.action == "exit" and scan.tag in inside:
            inside.remove(scan.tag)
        elif scan.action == "evacuate":
            inside = inside[-1:]
    return len(inside)''',
          (("inside = []", "inside = set()"), ("inside.append(scan.tag)", "inside.add(scan.tag)"),
           ("inside = inside[-1:]", "inside.clear()")),
          (("repeat tap", "enter:a enter:a", 1), ("duplicate then exit", "enter:b enter:b exit:b", 0),
           ("evacuation", "enter:a enter:b evacuate", 0), ("reopen", "enter:a evacuate enter:b", 1)),
          (("interleaved scans", "enter:x enter:y enter:x exit:y", 1),
           ("fire drill", "enter:x evacuate exit:y enter:z", 1),
           ("multiple drills", "enter:w evacuate enter:x enter:x evacuate", 0)),
          (("enter:x enter:y exit:x", 1), ("exit:x", 0), ("enter:b enter:a", 2))),
    Issue("rental", "Bike rental billing",
          "Bill each completed ride separately at one unit per started minute. "
          "Seconds are integer timestamps. Ignore stray stops, unfinished rides and "
          "repeated starts while a ride is active. A zero-second ride costs zero.",
          '''def project(history):
    started = None
    units = 0
    for scan in history:
        if scan.action == "start":
            started = scan.at
        elif scan.action == "stop" and started is not None:
            seconds = scan.at - started
            units += seconds // 60
            started = None
    return units''',
          (('if scan.action == "start":', 'if scan.action == "start" and started is None:'),
           ("seconds // 60", "(seconds + 59) // 60")),
          (("one second", "start@0 stop@1", 1), ("over a minute", "start@1 stop@62", 2),
           ("second unlock", "start@0 start@60 stop@120", 2),
           ("same minute trips", "start@0 stop@10 start@20 stop@30", 2)),
          (("triple unlock", "start@5 start@65 start@125 stop@185", 3),
           ("zero and partial", "start@2 stop@2 start@8 stop@147", 3),
           ("out of order", "stop@123 start@2 start@95", 3)),
          (("start@0 stop@60", 1), ("stop@1 start@4", 0), ("start@70 stop@70", 0))),
    Issue("backorders", "Warehouse backorders",
          "Receipts increase on-hand inventory. Shipments consume it, allowing debt. "
          "A count event sets absolute signed inventory, including zero. Report outstanding "
          "debt as a nonnegative quantity, carrying any surplus between shipments.",
          '''def project(history):
    stock = 0
    for movement in history:
        if movement.action == "receipt":
            stock += movement.value
        elif movement.action == "ship":
            stock = min(0, stock - movement.value)
        elif movement.action == "count" and movement.value:
            stock = movement.value
    return max(0, -stock)''',
          (("min(0, stock - movement.value)", "stock - movement.value"),
           ('"count" and movement.value:', '"count":')),
          (("carry inventory", "receipt=9 ship=3 ship=4", 0), ("use surplus", "receipt=5 ship=2 ship=6", 3),
           ("zero audit", "ship=4 count=0", 0), ("lost stock", "receipt=8 count=0 ship=1", 1)),
          (("exact fill", "receipt=12 ship=7 ship=5", 0), ("debt reset", "count=-4 count=0 receipt=1", 0),
           ("cycle count", "count=8 ship=3 ship=6 count=0", 0)),
          (("receipt=10 ship=12", 2), ("ship=7 receipt=2", 5), ("count=-3", 3))),
    Issue("throttle", "Webhook retry deadlines",
          "Return the next permitted send time in seconds, or null when clear. Failure "
          "number n delays by min(300, 5 * 2**(n-1)) from that failure. A success "
          "clears the deadline and resets the consecutive failure count. Ignore probes.",
          '''def project(history):
    failures = 0
    deadline = None
    for attempt in history:
        if attempt.action == "failure":
            failures += 1
            delay = min(300, 5 * failures)
            deadline = attempt.at + delay
        elif attempt.action == "success":
            deadline = None
    return deadline''',
          (("5 * failures", "5 * 2 ** min(6, failures - 1)"),
           ('elif attempt.action == "success":', 'elif attempt.action == "success":\n            failures = 0')),
          (("third failure", "failure failure failure", 22),
           ("fourth failure", "failure failure failure failure", 43),
           ("successful retry", "failure success failure", 7),
           ("recovery after burst", "failure failure success probe failure", 9)),
          (("long outage", " ".join(["failure"] * 9), 308),
           ("interval", "failure@1 failure@7 failure@20 success@50 failure@82", 87),
           ("probe interleaved", "failure probe failure probe failure", 24)),
          (("failure@10", 15), ("failure failure", 11), ("failure success", None))),
    Issue("rankings", "Contest leaderboard",
          "For each player tag retain their highest score, including negative scores. "
          "Return player tags by descending best score, breaking ties by ascending "
          "case-sensitive tag. A withdraw event discards that player's scores.",
          '''def project(history):
    best = {}
    for entry in history:
        player = entry.tag
        if entry.action == "score":
            best[player] = max(best.get(player, 0), entry.value)
        elif entry.action == "withdraw":
            best.pop(player, None)
    return sorted(best, key=best.get, reverse=True)''',
          (("best.get(player, 0)", "best.get(player, entry.value)"),
           ("key=best.get, reverse=True", "key=lambda player: (-best[player], player)")),
          (("tie order", "score:z=1 score:a=1", ["a", "z"]),
           ("negative points", "score:a=-9 score:b=-2", ["b", "a"]),
           ("zero beats penalty", "score:a=-1 score:c=0", ["c", "a"]),
           ("late equalizer", "score:z=8 score:a=3 score:a=8", ["a", "z"])),
          (("three tied", "score:w=5 score:Z=5 score:b=5", ["Z", "b", "w"]),
           ("rejoin", "score:p=8 withdraw:p score:p=-9 score:q=-4", ["q", "p"]),
           ("penalties improve", "score:a=-5 score:b=-3 score:a=-4", ["b", "a"])),
          (("score:b=8 score:a=2", ["b", "a"]), ("score:x=8 withdraw:x", []), ("score:x=4 score:x=2", ["x"]))),
    Issue("incidents", "On-call incident duration",
          "Return total seconds with at least one open incident, counting overlapping time once. "
          "Open and close match by tag. Ignore duplicate opens and unmatched closes. "
          "An ongoing incident runs through the timestamp of the last event, including heartbeats.",
          '''def project(history):
    opened = {}
    total = 0
    for event in history:
        if event.action == "open":
            opened.setdefault(event.tag, event.at)
        elif event.action == "close" and event.tag in opened:
            total += event.at - opened.pop(event.tag)
    return total''',
          (('    for event in history:\n        if event.action == "open":',
            '    previous = 0\n    for event in history:\n        if opened:\n            total += event.at - previous\n        previous = event.at\n        if event.action == "open":'),
           ("total += event.at - opened.pop(event.tag)", "opened.pop(event.tag)")),
          (("overlap", "open:a open:b close:a close:b", 3),
           ("nested", "open:a open:b close:b close:a", 3),
           ("heartbeat", "open:x@5 tick@19", 14),
           ("still open", "open:a open:b close:a tick@8", 8)),
          (("gaps", "open:b@1 close:b@4 open:a@7 tick@15", 11),
           ("shared boundary", "open:a@3 open:b@3 close:a@10 close:b@10", 7),
           ("stray close", "open:a@2 close:b@5 tick@8", 6)),
          (("open:a close:a", 1), ("open:a open:a close:a", 2), ("close:a", 0))),
    Issue("subscriptions", "Subscription entitlements",
          "Return sorted active plan tags at the last event time. A grant adds value seconds "
          "to the later of now and the plan's current expiry. Revoke cancels all remaining "
          "time for that plan. A plan is inactive at its expiry. Tick only advances time.",
          '''def project(history):
    expiry = {}
    for event in history:
        if event.action == "grant":
            expiry[event.tag] = event.at + event.value
        elif event.action == "revoke":
            expiry.pop(event.tag, None)
    return sorted(plan for plan, end in expiry.items() if end >= history.end)''',
          (("event.at + event.value", "max(event.at, expiry.get(event.tag, 0)) + event.value"),
           ("end >= history.end", "end > history.end")),
          (("expiry", "grant:x=3 tick@3", []), ("zero duration", "grant:p=0", []),
           ("renew early", "grant:x=10 grant:x=3 tick@11", ["x"]),
           ("another plan", "grant:a=8 grant:a=4 grant:b=15 tick@10", ["a", "b"])),
          (("revoke grant", "grant:x=20 revoke:x grant:x=5 tick@7", []),
           ("three grants", "grant:a=3 grant:a=3 grant:a=3 tick@8", ["a"]),
           ("late renewal", "grant:q=4 grant:q=5@8 tick@13", [])),
          (("grant:x=8 revoke:x", []), ("grant:c=3 tick@1", ["c"]), ("grant:a=3 tick@4", []))),
    Issue("readings", "Sensor counter deltas",
          "Sum increments of each independent device tag's nonnegative cumulative meter. "
          "The first reading per device establishes a baseline. A drop indicates a reset "
          "to zero, so include the full new value. Ignore events other than sample.",
          '''def project(history):
    last = None
    total = 0
    for reading in history:
        if reading.action != "sample":
            continue
        if last is not None:
            total += max(0, reading.value - last)
        last = reading.value
    return total''',
          (("last = None\n    total = 0", "previous = {}\n    total = 0"),
           ("        if last is not None:\n            total += max(0, reading.value - last)\n        last = reading.value",
            "        last = previous.get(reading.tag)\n        if last is not None:\n            total += reading.value - (last if reading.value >= last else 0)\n        previous[reading.tag] = reading.value")),
          (("reset", "sample:x=15 sample:x=3", 3), ("reset then grow", "sample:q=8 sample:q=2 sample:q=9", 9),
           ("two baselines", "sample:a=1 sample:b=50", 0), ("interleaved", "sample:a=7 sample:b=2 sample:a=8", 1)),
          (("staggered resets", "sample:x=7 sample:y=12 sample:x=2 sample:y=3", 5),
           ("resume", "sample:a=2 sample:b=7 sample:b=9 sample:a=6", 6),
           ("double reset", "sample:x=20 sample:x=8 sample:x=2", 10)),
          (("sample:x=1 sample:x=7", 6), ("sample:x=0", 0), ("sample:x=5 ping:x=6 sample:x=5", 0))),
    Issue("payouts", "Marketplace payout reconciliation",
          "Report net cents after charges and refunds. Process only the first charge "
          "per transaction tag. Refunds apply only to prior charges and the sum refunded "
          "per tag cannot exceed that charge. Amounts are nonnegative.",
          '''def project(history):
    balances = {}
    for entry in history:
        if entry.action == "charge":
            balances[entry.tag] = entry.value
        elif entry.action == "refund" and entry.tag in balances:
            balances[entry.tag] -= entry.value
    return sum(balances.values())''',
          (("balances[entry.tag] = entry.value", "balances.setdefault(entry.tag, entry.value)"),
           ("balances[entry.tag] -= entry.value", "balances[entry.tag] = max(0, balances[entry.tag] - entry.value)")),
          (("replayed charge", "charge:a=7 charge:a=9", 7), ("replay after refund", "charge:x=8 refund:x=2 charge:x=8", 6),
           ("over refund", "charge:a=3 refund:a=4", 0), ("partial refunds", "charge:b=5 refund:b=4 refund:b=3", 0)),
          (("isolated refunds", "charge:a=10 charge:b=2 refund:b=50", 10),
           ("fully refunded", "charge:q=2 refund:q=2 charge:q=9", 0),
           ("zero initial charge", "charge:p=0 charge:p=8 refund:p=2", 0)),
          (("charge:x=7 refund:x=4", 3), ("refund:a=4", 0), ("charge:a=6 charge:b=5", 11))),
    Issue("aliases", "Mailing list membership",
          "Return sorted unique subscriber addresses. Trim surrounding whitespace, "
          "case-fold the entire address, and strip the first plus sign and following "
          "suffix from the local part only. Normalize both join and leave. Input "
          "addresses contain one @ and a nonempty base local part and domain.",
          '''def address_key(address):
    local, domain = address.strip().split("@")
    return local + "@" + domain.casefold()


def project(history):
    active = set()
    for change in history:
        if change.action == "join":
            active.add(address_key(change.tag))
        elif change.action == "leave":
            active.discard(change.tag)
    return sorted(active)''',
          (('return local + "@"', 'return local.split("+", 1)[0].casefold() + "@"'),
           ("active.discard(change.tag)", "active.discard(address_key(change.tag))")),
          (("local case", "join:Pat@EX.org", ["pat@ex.org"]), ("suffix", "join:a+n@b.io", ["a@b.io"]),
           ("case in leave", "join:x@y.net leave:X@Y.net", []), ("leave alias", "join:p@q.io leave:p+x@q.io", [])),
          (("two suffixes", "join:BOB+n+l@Z.dev", ["bob@z.dev"]),
           ("unicode", "join:Straße@A.net leave:STRASSE@a.net", []),
           ("spaces", "join:~Me+x@e.io~ leave:~me@e.io~", [])),
          (("join:x@A.io", ["x@a.io"]), ("join:a@b.io leave:a@b.io", []), ("leave:x@y.com", []))),
)


def _feed(spec):
    """Decode action[:tag][=value][@seconds] for regression feeds."""
    for index, token in enumerate(spec.split()):
        # '@' in email tags is data, never a timestamp.
        if "@" in token and token.rsplit("@", 1)[1].isdigit():
            token, stamp = token.rsplit("@", 1)
            at = int(stamp)
        else:
            at = index
        key, _, value = token.partition("=")
        action, _, tag = key.partition(":")
        yield (action, at, int(value or 0), tag.replace("~", " "))


def _fixture(issue):
    """Replay a month of independent subjects with varied timing and amounts."""
    rng = random.Random(issue.module)
    scenarios = [feed for feed, _ in issue.examples] + [feed for _, feed, _ in issue.visible]
    rows = []
    for i in range(100):
        start = 1735689600 + rng.randrange(31 * 86400)
        subject = f"{issue.module}-{i:04d}"
        for j in range(rng.randint(2, 4)):
            feed = list(_feed(rng.choice(scenarios)))
            multiplier = rng.randint(1, 12)
            interval = rng.choice((1, 5, 30, 60))
            for k, (action, at, value, tag) in enumerate(feed):
                rows.append(dict(id=f"evt-{i:04d}-{j}-{k}", subject=subject,
                                 at=start + at * interval, action=action,
                                 value=value * multiplier, tag=tag))
            start += max(row[1] for row in feed) * interval + rng.randint(60, 3600)
        if len(rows) >= 225:
            break
    rows.sort(key=lambda row: row["at"])
    return json.dumps(rows, indent=2) + "\n"


_PY_CASES = '''import unittest

from events import Event
from journal import Journal
from @MODULE@ import Projection


class TestProjection(unittest.TestCase):
    def check_feed(self, feed, expected):
        events = [
            Event(str(i), "demo", action, at, value, tag)
            for i, (action, at, value, tag) in enumerate(feed)
        ]
        self.assertEqual(Projection(Journal(events)).result("demo"), expected)

'''

_PY_TESTS = '''import io
import json
from pathlib import Path
import unittest

from events import Event, InvalidEvent, dumps, loads
from journal import Journal, DuplicateEvent
from reports import Report
from @MODULE@ import Projection, Timeline, Query, Importer, parse_args, run

SAMPLE = Path("fixtures/events.json").read_text(encoding="utf-8")
FEED = loads(SAMPLE, "json")
A = Event("a", "north", "ping", 0, -5, "edge")
B = Event("b", "south", "ack", 60, 0, "core")
C = Event("c", "north", "ack", 90, 5, "core")


class TestJournal(unittest.TestCase):
    def setUp(self):
        self.db = Journal([C, B, A])

    def test_order(self):
        self.assertEqual(self.db.history("north"), [A, C])

    def test_empty(self):
        self.assertEqual(self.db.history("west"), [])

    def test_ties(self):
        other = Event("aa", "north", "noop", 0)
        self.db.append(other)
        self.assertEqual(self.db.history("north"), [A, other, C])

    def test_duplicate(self):
        self.assertEqual(self.db.extend([A, A]).duplicates, 2)

    def test_conflict_rolls_back(self):
        with self.assertRaises(DuplicateEvent):
            self.db.extend([Event("d", "x", "y", 1), A.retag("other")])
        self.assertNotIn("d", self.db)

    def test_nested_rollback(self):
        with self.db.transaction():
            self.db.delete("a")
            with self.assertRaises(KeyError), self.db.transaction():
                self.db.clear()
                self.db.delete("absent")
            self.assertEqual(list(self.db), [C, B])

    def test_partition(self):
        self.assertEqual(list(self.db.partition()["north"]), [A, C])

    def test_prune(self):
        self.assertEqual(self.db.prune(60), 1)
        self.assertEqual(self.db.counts(), {"north": 1, "south": 1})

    def test_cache_refresh(self):
        view = Projection(self.db)
        self.assertEqual(view.latest("north"), C)
        self.db.delete("c")
        self.assertEqual(view.latest("north"), A)

    def test_split_sessions(self):
        self.assertEqual(len(list(Timeline([C, A]).sessions(89))), 2)

    def test_session_boundary(self):
        self.assertEqual(len(list(Timeline([C, A]).sessions(90))), 1)

    def test_lenient(self):
        stats = Importer(self.db, False).batch([("broken", "[", "json"), ("sample", SAMPLE, "json")])
        self.assertEqual((stats.rejected, stats.accepted), (1, len(FEED)))

    def test_strict_import(self):
        with self.assertRaises(InvalidEvent):
            Importer(self.db).batch([("sample", SAMPLE, "json"), ("broken", "[", "json")])
        self.assertEqual(len(self.db), 3)


class TestFeed(unittest.TestCase):
    def test_export(self):
        report = Projection(Journal(FEED)).report()
        self.assertEqual(Report.parse(report.json()), report)
        self.assertEqual(report.count, len(FEED))

    def test_pages(self):
        report = Projection(Journal(FEED)).report()
        self.assertEqual([r for page in report.pages(7) for r in page], list(report))

    def test_cli(self):
        output = run(parse_args(["--top", "2"]), io.StringIO(SAMPLE), io.StringIO())
        self.assertEqual(len(json.loads(output)), 2)

    def test_batch_idempotent(self):
        db = Journal(FEED)
        self.assertEqual(db.ingest(SAMPLE).accepted, 0)

    def test_simulation(self):
        projection = Projection(Journal())
        _, diff = projection.preview(FEED)
        self.assertEqual(len(diff["added"]), len(Journal(FEED).subjects))
        self.assertEqual(len(projection.report()), 0)

    def test_query_partition(self):
        windows = Query(0, 100).split(33)
        self.assertEqual([e for q in windows for e in q.select([A, B, C])], [A, B, C])


def round_trip(format, events):
    def check(self):
        self.assertEqual(loads(dumps(events, format), format), events)
    return check


def invalid(field, value):
    def check(self):
        with self.assertRaises(InvalidEvent):
            Event.from_dict({**A.to_dict(), field: value})
    return check


def filtered(query, ids):
    def check(self):
        self.assertEqual([e.id for e in query.select([A, B, C])], list(ids))
    return check


for format in ("json", "jsonl", "csv"):
    for name, events in {
        "empty": [],
        "bulk": FEED,
        "unordered": [C, A, B],
        "unicode": [A.retag("東京")],
        "quote": [A.retag('say "ok"')],
        "comma": [A.retag("a,b")],
        "multiline": [A.retag("x\\ny")],
        "tabs": [A.retag("x\\ty")],
        "whitespace": [A.retag("   ")],
    }.items():
        setattr(TestFeed, f"test_{format}_{name}", round_trip(format, events))

for field in ("id", "action", "subject", "at", "value", "tag"):
    bad = [None, True, [], {}]
    if field in ("id", "action", "subject"):
        bad += ["", " ", "a\\tb"]
    if field in ("at", "value"):
        bad += [0.5, "7"]
    for index, value in enumerate(bad):
        setattr(TestFeed, f"test_invalid_{field}_{index}", invalid(field, value))

for name, query, ids in [
    ("all", Query(), "abc"),
    ("start", Query(start=60), "bc"),
    ("end", Query(end=60), "a"),
    ("empty", Query(0, 0), ""),
    ("north", Query().for_subjects("north"), "ac"),
    ("ack", Query().for_actions("ack"), "bc"),
    ("tag", Query().for_tags("edge"), "a"),
    ("none", Query().for_tags(), ""),
    ("bounded", Query().values(-5, 0), "ab"),
    ("exact", Query().values(0, 0), "b"),
    ("combined", Query(1, 100).for_subjects("north"), "c"),
]:
    setattr(TestFeed, f"test_query_{name}", filtered(query, ids))
'''


_PY_CONTROLS = {
    "occupancy": ("unknown scanner event", "enter:a exit:b warning:a enter:c exit:a", 1),
    "rental": ("incomplete journey", "stop@3 start@4 stop@124 start@125", 2),
    "backorders": ("partial recovery", "count=-13 receipt=8 ship=2 receipt=1", 6),
    "throttle": ("terminal success", "failure probe failure failure failure success probe", None),
    "rankings": ("withdraw winner", "score:x=7 score:y=4 score:z=2 withdraw:x score:y=0", ["y", "z"]),
    "incidents": ("no double open", "open:x@9 open:x@22 close:x@35 close:x@49", 26),
    "subscriptions": ("lapsed plan", "grant:g=4 grant:g=2@9 tick@12", []),
    "readings": ("zero reset", "sample:x=10 sample:x=0 ping:x=7 sample:x=6", 6),
    "payouts": ("refund before charge", "refund:k=4 charge:k=20 refund:k=18 charge:p=7", 9),
    "aliases": ("two domains", "join:m@a.io join:m@b.io leave:m@a.io", ["m@b.io"]),
}


def _py_cases(issue, hidden):
    cases = (*issue.hidden, _PY_CONTROLS[issue.module]) if hidden else issue.visible + tuple(
        (f"example {i}", feed, expected) for i, (feed, expected) in enumerate(issue.examples)
    )
    content = _PY_CASES.replace("@MODULE@", issue.module)
    for name, feed, expected in cases:
        content += (f"    def test_{name.replace(' ', '_')}(self):\n"
                    f"        self.check_feed({list(_feed(feed))!r}, {expected!r})\n\n")
    return content

_PACKAGES = r'''"use strict";

const fs = require("node:fs");

function object(value, label) {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new TypeError(`${label} must be an object`);
  }
  return value;
}

function normalizePath(path) {
  if (path === "") return path;
  const parts = path.split("/");
  if (parts.some(part => !part || part === ".." || part === "." || part.includes("\\"))) {
    throw new Error(`invalid package path: ${path}`);
  }
  return path;
}

function packageName(path) {
  const parts = path.split("/");
  const offset = parts.lastIndexOf("node_modules");
  if (offset === -1) return parts.at(-1);
  return parts.slice(offset + 1).join("/");
}

function parentPath(path) {
  if (path === "") return null;
  const offset = path.lastIndexOf("/node_modules/");
  return offset < 0 ? "" : path.slice(0, offset);
}

function childPath(path, name) {
  return path ? `${path}/node_modules/${name}` : `node_modules/${name}`;
}

function declarations(raw, key) {
  const fields = raw[key] === undefined ? {} : object(raw[key], key);
  for (const [name, range] of Object.entries(fields)) {
    if (!name || typeof range !== "string") {
      throw new TypeError(`invalid ${key} entry`);
    }
  }
  return new Map(Object.entries(fields));
}

class Package {
  constructor(path, raw) {
    this.path = normalizePath(path);
    this.raw = object(raw, path);
    this.name = raw.name ?? packageName(path);
    this.version = raw.version ?? null;
    this.dependencies = declarations(raw, "dependencies");
    this.optional = declarations(raw, "optionalDependencies");
    this.peers = declarations(raw, "peerDependencies");
    this.development = declarations(raw, "devDependencies");
  }

  get root() {
    return this.path === "";
  }

  get parent() {
    return parentPath(this.path);
  }

  get scope() {
    return this.name.startsWith("@") ? this.name.split("/")[0] : null;
  }

  get depth() {
    return this.path.split("/").filter(part => part === "node_modules").length;
  }

  get label() {
    return this.version ? `${this.name}@${this.version}` : this.name;
  }

  get registry() {
    if (!this.raw.resolved) return null;
    try {
      return new URL(this.raw.resolved).hostname || null;
    } catch {
      return null;
    }
  }

  peerOptional(name) {
    return this.raw.peerDependenciesMeta?.[name]?.optional === true;
  }

  *requirements({dev = false, peers = false, optional = true} = {}) {
    const seen = new Set(this.optional.keys());
    if (optional) {
      for (const [name, range] of this.optional) {
        yield {name, range, kind: "optional"};
      }
    }
    for (const [name, range] of this.dependencies) {
      if (!seen.has(name)) yield {name, range, kind: "runtime"};
      seen.add(name);
    }
    if (dev) {
      for (const [name, range] of this.development) {
        if (!seen.has(name)) yield {name, range, kind: "dev"};
        seen.add(name);
      }
    }
    if (peers) {
      for (const [name, range] of this.peers) {
        if (!seen.has(name)) yield {name, range, kind: "peer"};
      }
    }
  }

  *candidates(name) {
    let base = this.path;
    while (base !== null) {
      yield childPath(base, name);
      base = parentPath(base);
    }
  }
}

function parseLock(source) {
  const lock = object(JSON.parse(source), "lockfile");
  if (![2, 3].includes(lock.lockfileVersion)) {
    throw new Error("expected lockfile version 2 or 3");
  }
  const packages = object(lock.packages, "packages");
  if (!Object.hasOwn(packages, "")) {
    throw new Error("missing root package");
  }
  return Object.entries(packages).map(([path, raw]) => new Package(path, raw));
}

function readLock(filename) {
  return parseLock(fs.readFileSync(filename, "utf8"));
}

function serialize(packages, version = 3) {
  const records = Object.fromEntries(
    Array.from(packages, pkg => [pkg.path, pkg.raw])
  );
  if (!Object.hasOwn(records, "")) throw new Error("missing root package");
  return JSON.stringify({
    name: records[""].name,
    lockfileVersion: version,
    requires: true,
    packages: records,
  }, null, 2);
}

module.exports = {
  Package, normalizePath, packageName, parentPath, childPath,
  declarations, parseLock, readLock, serialize,
};
'''

_GRAPH = '''"use strict";

const {parseLock, readLock, serialize} = require("./packages");

class Graph {
  constructor(packages) {
    this.index = new Map();
    this.names = new Map();
    for (const pkg of packages) {
      if (this.index.has(pkg.path)) throw new Error("duplicate path");
      this.index.set(pkg.path, pkg);
      if (!this.names.has(pkg.name)) this.names.set(pkg.name, []);
      this.names.get(pkg.name).push(pkg);
    }
    if (!this.index.has("")) throw new Error("missing root package");
  }

  static parse(source) {
    return new Graph(parseLock(source));
  }

  static read(filename) {
    return new Graph(readLock(filename));
  }

  serialize() {
    return serialize(this.index.values());
  }

  get root() {
    return this.index.get("");
  }

  get size() {
    return this.index.size - 1;
  }

  get(path) {
    return this.index.get(path);
  }

  *[Symbol.iterator]() {
    for (const pkg of this.index.values()) {
      if (!pkg.root) yield pkg;
    }
  }

  named(name) {
    return [...(this.names.get(name) ?? [])];
  }

  resolve(pkg, name) {
    for (const candidate of pkg.candidates(name)) {
      const match = this.get(candidate);
      if (match) return match;
    }
    return null;
  }

  *edges(pkg, options) {
    for (const request of pkg.requirements(options)) {
      yield {
        ...request,
        from: pkg,
        to: this.resolve(pkg, request.name),
      };
    }
  }

  *allEdges(options) {
    for (const pkg of this.index.values()) {
      yield* this.edges(pkg, options);
    }
  }

  *children(pkg, options) {
    for (const edge of this.edges(pkg, options)) {
      if (edge.to) yield edge.to;
    }
  }

  reverse(options) {
    const inbound = new Map();
    for (const pkg of this.index.values()) inbound.set(pkg.path, []);
    for (const edge of this.allEdges(options)) {
      if (edge.to) inbound.get(edge.to.path).push(edge.from);
    }
    return inbound;
  }

  *walk(start = this.root, options) {
    const queue = [start];
    const seen = new Set([start.path]);
    for (const pkg of queue) {
      yield pkg;
      for (const child of this.children(pkg, options)) {
        if (seen.has(child.path)) continue;
        seen.add(child.path);
        queue.push(child);
      }
    }
  }

  shortest(target, options) {
    const paths = new Map([["", []]]);
    for (const pkg of this.walk(this.root, options)) {
      if (pkg.path === target) return paths.get(target);
      for (const child of this.children(pkg, options)) {
        if (!paths.has(child.path)) {
          paths.set(child.path, [...paths.get(pkg.path), child.path]);
        }
      }
    }
    return null;
  }

  unreachable(options) {
    const seen = new Set(this.walk(this.root, options));
    return [...this].filter(pkg => !seen.has(pkg));
  }

  missing(options) {
    return [...this.allEdges(options)].filter(edge => edge.to === null);
  }

  group(key) {
    const groups = new Map();
    for (const pkg of this) {
      const value = key(pkg);
      if (!groups.has(value)) groups.set(value, []);
      groups.get(value).push(pkg);
    }
    return groups;
  }

  frequencies(key) {
    const result = new Map();
    for (const [value, items] of this.group(key)) {
      result.set(value, items.length);
    }
    return result;
  }

  diff(other) {
    const added = [];
    const removed = [];
    const changed = [];
    for (const pkg of this) {
      const next = other.get(pkg.path);
      if (!next) removed.push(pkg.path);
      else if (next.version !== pkg.version) changed.push(pkg.path);
    }
    for (const pkg of other) {
      if (!this.get(pkg.path)) added.push(pkg.path);
    }
    return {
      added: added.sort(),
      removed: removed.sort(),
      changed: changed.sort(),
    };
  }
}

module.exports = {Graph};
'''

_OUTPUT = r'''"use strict";

const fs = require("node:fs");

function quote(value) {
  const text = String(value ?? "");
  if (/["\r\n,]/.test(text)) return '"' + text.replaceAll('"', '""') + '"';
  return text;
}

function csv(records, fields) {
  const rows = [fields.map(quote).join(",")];
  for (const record of records) {
    rows.push(fields.map(key => quote(record[key])).join(","));
  }
  return rows.join("\r\n") + "\r\n";
}

function jsonLines(records) {
  return records.map(record => JSON.stringify(record) + "\n").join("");
}

function cell(value) {
  return String(value ?? "").replace(/[\r\n\t]/g, " ");
}

function table(records, fields) {
  const rows = [
    fields,
    ...records.map(record => fields.map(field => cell(record[field]))),
  ];
  const widths = fields.map((_, column) =>
    rows.reduce((width, row) => Math.max(width, row[column].length), 0)
  );
  return rows.map(row =>
    row.map((text, col) => text.padEnd(widths[col])).join("  ").trimEnd()
  ).join("\n") + "\n";
}

class Report {
  constructor(records, fields) {
    this.records = Array.from(records);
    this.fields = Array.from(fields);
    if (!this.fields.length) throw new Error("no columns selected");
    if (new Set(this.fields).size !== this.fields.length) {
      throw new Error("repeated column");
    }
  }

  get length() {
    return this.records.length;
  }

  [Symbol.iterator]() {
    return this.records[Symbol.iterator]();
  }

  filter(predicate) {
    return new Report(this.records.filter(predicate), this.fields);
  }

  select(fields) {
    for (const field of fields) {
      if (!this.fields.includes(field)) throw new Error("unknown field");
    }
    return new Report(this.records, fields);
  }

  sort(field, descending = false) {
    if (!this.fields.includes(field)) throw new Error("unknown sort key");
    const records = [...this.records];
    const sign = descending ? -1 : 1;
    records.sort((a, b) => {
      if (a[field] === b[field]) return 0;
      return a[field] < b[field] ? -sign : sign;
    });
    return new Report(records, this.fields);
  }

  page(offset, limit) {
    if (!Number.isInteger(offset) || offset < 0) throw new Error("bad offset");
    if (!Number.isInteger(limit) || limit < 0) throw new Error("bad limit");
    return new Report(this.records.slice(offset, offset + limit), this.fields);
  }

  *pages(size) {
    if (!Number.isInteger(size) || size <= 0) throw new Error("bad page size");
    for (let i = 0; i < this.length; i += size) {
      yield this.page(i, size);
    }
  }

  unique(field) {
    const seen = new Set();
    return this.filter(record => {
      if (seen.has(record[field])) return false;
      seen.add(record[field]);
      return true;
    });
  }

  project() {
    return this.records.map(record =>
      Object.fromEntries(this.fields.map(key => [key, record[key]]))
    );
  }

  render(format = "json") {
    switch (format) {
      case "csv":
        return csv(this.records, this.fields);
      case "table":
        return table(this.records, this.fields);
      case "json":
        return JSON.stringify(this.project(), null, 2) + "\n";
      case "jsonl":
        return jsonLines(this.project());
      default:
        throw new Error(`unsupported format: ${format}`);
    }
  }

  write(filename, format) {
    const text = this.render(format);
    if (filename === "-") {
      process.stdout.write(text);
      return;
    }
    fs.writeFileSync(filename, text);
  }

  static fromJSON(source) {
    const records = JSON.parse(source);
    if (!Array.isArray(records) || !records.length) {
      throw new Error("expected a nonempty array");
    }
    return new Report(records, Object.keys(records[0]));
  }
}

function totals(records, field) {
  const groups = new Map();
  for (const record of records) {
    const key = record[field];
    groups.set(key, (groups.get(key) ?? 0) + 1);
  }
  return new Report(
    [...groups].map(([key, count]) => ({key, count})),
    ["key", "count"]
  ).sort("count", true);
}

module.exports = {Report, totals, csv, jsonLines, table, quote};
'''

_JS_ENGINE = r'''"use strict";

// @TITLE@. The scanner accepts npm v2 and v3 lockfiles.
const fs = require("node:fs");
const {parseArgs} = require("node:util");
const {Graph} = require("./graph");
const {Report, totals} = require("./output");

const INVENTORY = [
  "path", "name", "version", "scope", "registry",
  "license", "depth", "optional", "dev", "scripts",
];

function describe(pkg) {
  return {
    path: pkg.path,
    name: pkg.name,
    version: pkg.version,
    scope: pkg.scope ?? "",
    registry: pkg.registry ?? "",
    license: pkg.raw.license ?? "",
    depth: pkg.depth,
    optional: Boolean(pkg.raw.optional),
    dev: Boolean(pkg.raw.dev),
    scripts: Boolean(pkg.raw.hasInstallScript),
  };
}

function edgeRecord(edge) {
  return {
    source: edge.from.path,
    name: edge.name,
    range: edge.range,
    kind: edge.kind,
    target: edge.to?.path ?? null,
    version: edge.to?.version ?? null,
  };
}

function byName(pkg, names) {
  if (!names.length) return true;
  return names.some(name => pkg.name === name || pkg.scope === name);
}

function byPlatform(values, target) {
  if (!target || !values?.length) return true;
  if (values.includes(`!${target}`)) return false;
  const allowed = values.filter(value => !value.startsWith("!"));
  return !allowed.length || allowed.includes(target);
}

class Filter {
  constructor(options = {}) {
    this.names = options.names ?? [];
    this.os = options.os;
    this.cpu = options.cpu;
    this.runtime = Boolean(options.runtime);
    this.maxDepth = options.maxDepth ?? Infinity;
    this.exclude = new Set(options.exclude ?? []);
    this.includeOptional = options.optional !== false;
  }

  matches(pkg) {
    if (this.runtime && pkg.raw.dev) return false;
    if (!this.includeOptional && pkg.raw.optional) return false;
    if (this.exclude.has(pkg.name)) return false;
    if (pkg.depth > this.maxDepth) return false;
    if (!byPlatform(pkg.raw.os, this.os)) return false;
    if (!byPlatform(pkg.raw.cpu, this.cpu)) return false;
    return byName(pkg, this.names);
  }

  *select(packages) {
    for (const pkg of packages) {
      if (this.matches(pkg)) yield pkg;
    }
  }
}

@POLICY@

class Audit {
  constructor(graph, options = {}) {
    this.graph = graph;
    this.filter = new Filter(options);
    this.options = options;
    this.edges = {
      optional: options.optional !== false,
      dev: !options.runtime,
      peers: Boolean(options.peers),
    };
  }

  static read(filename, options) {
    if (filename === "-") {
      return new Audit(Graph.parse(fs.readFileSync(0, "utf8")), options);
    }
    return new Audit(Graph.read(filename), options);
  }

  inventory() {
    const packages = this.filter.select(this.graph);
    return new Report(Array.from(packages, describe), INVENTORY);
  }

  dependencies() {
    const records = [];
    for (const edge of this.graph.allEdges(this.edges)) {
      if (!edge.from.root && !this.filter.matches(edge.from)) continue;
      records.push(edgeRecord(edge));
    }
    return new Report(records, [
      "source", "name", "range", "kind", "target", "version",
    ]);
  }

  missing() {
    return this.dependencies().filter(edge => edge.target === null);
  }

  findings() {
    const findings = inspect(this.graph, this.options);
    return new Report(findings.map(finding => ({finding})), ["finding"]);
  }

  routes() {
    const rows = [];
    for (const pkg of this.filter.select(this.graph)) {
      const chain = this.graph.shortest(pkg.path, this.edges);
      rows.push({
        path: pkg.path,
        reachable: chain !== null,
        distance: chain?.length ?? null,
        chain: chain?.join(" -> ") ?? null,
      });
    }
    return new Report(rows, ["path", "reachable", "distance", "chain"]);
  }

  orphans() {
    const orphaned = this.graph.unreachable(this.edges);
    const packages = this.filter.select(orphaned);
    return new Report(Array.from(packages, describe), INVENTORY);
  }

  inbound() {
    const reverse = this.graph.reverse(this.edges);
    const rows = [];
    for (const pkg of this.filter.select(this.graph)) {
      const parents = reverse.get(pkg.path);
      rows.push({
        name: pkg.name,
        path: pkg.path,
        count: parents.length,
        direct: parents.includes(this.graph.root),
      });
    }
    return new Report(rows, ["name", "path", "count", "direct"]);
  }

  versions() {
    const rows = [];
    for (const [name, group] of this.graph.group(pkg => pkg.name)) {
      const packages = [...this.filter.select(group)];
      if (!packages.length) continue;
      const versions = new Set(packages.map(pkg => pkg.version));
      rows.push({
        name,
        installed: packages.length,
        distinct: versions.size,
        versions: [...versions].sort().join(", "),
      });
    }
    return new Report(rows, ["name", "installed", "distinct", "versions"]);
  }

  commands() {
    const rows = [];
    for (const pkg of this.filter.select(this.graph)) {
      let bin = pkg.raw.bin;
      if (!bin) continue;
      if (typeof bin === "string") {
        bin = {[pkg.name.split("/").at(-1)]: bin};
      }
      for (const [command, target] of Object.entries(bin)) {
        rows.push({command, target, path: pkg.path});
      }
    }
    return new Report(rows, ["command", "target", "path"]);
  }

  engines() {
    const rows = [];
    for (const pkg of this.filter.select(this.graph)) {
      for (const [engine, range] of Object.entries(pkg.raw.engines ?? {})) {
        rows.push({path: pkg.path, engine, range});
      }
    }
    return new Report(rows, ["path", "engine", "range"]);
  }

  funding() {
    const rows = [];
    for (const pkg of this.filter.select(this.graph)) {
      const funding = pkg.raw.funding;
      if (!funding) continue;
      for (const item of [funding].flat()) {
        rows.push({
          path: pkg.path,
          type: item.type ?? "",
          url: typeof item === "string" ? item : item.url,
        });
      }
    }
    return new Report(rows, ["path", "type", "url"]);
  }

  changes(previous) {
    const diff = previous.diff(this.graph);
    const rows = [];
    for (const [kind, paths] of Object.entries(diff)) {
      for (const path of paths) {
        const before = previous.get(path);
        const after = this.graph.get(path);
        if (!this.filter.matches(after ?? before)) continue;
        rows.push({
          path,
          kind,
          before: before?.version ?? null,
          after: after?.version ?? null,
        });
      }
    }
    return new Report(rows, ["path", "kind", "before", "after"]);
  }

  summary() {
    const inventory = this.inventory();
    const edges = this.dependencies();
    return {
      packages: inventory.length,
      dependencies: edges.length,
      unresolved: edges.filter(edge => edge.target === null).length,
      scripts: inventory.filter(pkg => pkg.scripts).length,
      findings: this.findings().length,
      licenses: totals(inventory, "license").project(),
    };
  }

  report(name) {
    switch (name) {
      case "findings":
        return this.findings();
      case "inventory":
        return this.inventory();
      case "dependencies":
        return this.dependencies();
      case "missing":
        return this.missing();
      case "routes":
        return this.routes();
      case "orphans":
        return this.orphans();
      case "versions":
        return this.versions();
      case "inbound":
        return this.inbound();
      case "commands":
        return this.commands();
      case "engines":
        return this.engines();
      case "funding":
        return this.funding();
      case "licenses":
        return totals(this.inventory(), "license");
      case "registries":
        return totals(this.inventory(), "registry");
      case "scopes":
        return totals(this.inventory(), "scope");
      case "changes":
        if (!this.options.previous) throw new Error("provide a previous lock");
        return this.changes(Graph.read(this.options.previous));
      default:
        throw new Error(`unknown report: ${name}`);
    }
  }
}

function nonnegative(value, name) {
  if (value === undefined) return undefined;
  if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value))) {
    throw new Error(`invalid ${name}`);
  }
  return Number(value);
}

function parse(argv) {
  const {values, positionals} = parseArgs({
    args: argv,
    allowPositionals: true,
    options: {
      report: {type: "string", short: "r", default: "findings"},
      format: {type: "string", short: "f", default: "table"},
      output: {type: "string", short: "o", default: "-"},
      name: {type: "string", multiple: true},
      exclude: {type: "string", multiple: true},
      previous: {type: "string"},
      os: {type: "string"},
      cpu: {type: "string"},
      runtime: {type: "boolean"},
      peers: {type: "boolean"},
      "skip-optional": {type: "boolean"},
      "max-depth": {type: "string"},
      columns: {type: "string"},
      group: {type: "string"},
      sort: {type: "string"},
      desc: {type: "boolean"},
      limit: {type: "string"},
      offset: {type: "string"},
      unique: {type: "string"},
      summary: {type: "boolean"},
      help: {type: "boolean", short: "h"},
    },
  });
  if (positionals.length > 1) throw new Error("expected one lockfile");
  return {
    ...values,
    filename: positionals[0] ?? "package-lock.json",
    names: values.name,
    optional: !values["skip-optional"],
    maxDepth: nonnegative(values["max-depth"], "max depth"),
    columns: values.columns?.split(","),
    limit: nonnegative(values.limit, "limit"),
    offset: nonnegative(values.offset, "offset"),
  };
}

function transform(report, options) {
  let result = report;
  if (options.group) {
    if (!result.fields.includes(options.group)) throw new Error("unknown group");
    result = totals(result, options.group);
  }
  if (options.sort) result = result.sort(options.sort, options.desc);
  if (options.unique) result = result.unique(options.unique);
  if (options.columns) result = result.select(options.columns);
  return result.page(options.offset ?? 0, options.limit ?? result.length);
}

function usage() {
  return [
    "Usage: node src/@MODULE@.js [options] [lockfile]",
    "  -r, --report       findings, inventory, dependencies, routes, versions",
    "  -o, --output       write to file (default stdout)",
    "  -f, --format       table, csv, json or jsonl",
    "      --name         include a package or scope in the inventory",
    "      --exclude      exclude a package from the inventory",
    "      --runtime      skip development dependencies",
    "      --peers        include peer edges",
    "      --columns      comma-separated output fields",
    "      --summary      write summary counts to stderr",
  ].join("\n");
}

function main(argv) {
  const options = parse(argv);
  if (options.help) {
    console.log(usage());
    return;
  }
  const audit = Audit.read(options.filename, options);
  const result = transform(audit.report(options.report), options);
  result.write(options.output, options.format);
  if (options.summary) {
    console.error(JSON.stringify(audit.summary()));
  }
}

if (require.main === module) {
  try {
    main(process.argv.slice(2));
  } catch (error) {
    console.error(error.message);
    process.exitCode = 1;
  }
}

module.exports = {
  Audit, Filter, inspect, describe, edgeRecord, parse, transform, main,
};
'''

# Node regressions use minimal lockfiles to isolate the relevant npm fields.
# An empty key is the root. Nested paths preserve npm's node_modules separators.
def _pkg(**fields):
    return {"app": fields}


def _deps(*names):
    return {name: "*" for name in names}


def _versions(*versions):
    return {("lib" if i == 0 else f"client{i}/node_modules/lib"): {"version": version}
            for i, version in enumerate(versions)}


def _peer(name, optional=False, installed=False):
    packages = _pkg(peerDependencies={name: "*"},
                    peerDependenciesMeta={name: {"optional": optional}})
    if installed:
        packages[name] = {"version": "1.0.0"}
    return packages


def _chain(*names):
    return {name: {"dependencies": _deps(names[i + 1])} if i + 1 < len(names) else {}
            for i, name in enumerate(names)}


_JS = (
    Issue("targets", "Linux deployment compatibility",
          "List packages incompatible with linux x64. Each os and cpu list is "
          "independent. A negated match vetoes an allow. Missing, empty or "
          "negative-only lists allow everything except explicit exclusions.",
          '''function accepts(list, value) {
  if (!list?.length) return true;
  return list.includes(value);
}

function inspect(graph) {
  const rejected = new Set();
  for (const pkg of graph) {
    const os = accepts(pkg.raw.os, "linux");
    const cpu = accepts(pkg.raw.cpu, "x64");
    if (!os && !cpu) rejected.add(pkg.name);
  }
  return [...rejected].sort();
}''',
          (("return list.includes(value);", "return byPlatform(list, value);"),
           ("!os && !cpu", "!os || !cpu")),
          (("os mismatch", _pkg(os=["darwin"]), ["app"]),
           ("cpu mismatch", _pkg(cpu=["arm"]), ["app"]),
           ("negative only", _pkg(cpu=["!arm"], os=["!win32"]), []),
           ("veto", _pkg(os=["linux", "!linux"]), ["app"])),
          (("both allowed by exclusion", _pkg(cpu=["!x86", "!arm64"], os=["!darwin"]), []),
           ("cpu override", _pkg(cpu=["x64", "!x64"], os=["linux"]), ["app"]),
           ("mixed allow", _pkg(os=["!win32", "freebsd"]), ["app"])),
          (("native", _pkg(os=["linux"], cpu=["x64"]), []),
           ("other target", _pkg(os=["darwin"], cpu=["arm64"]), ["app"]))),
    Issue("peers", "Missing peer dependencies",
          "List names of missing required peers declared by installed packages. "
          "Ignore peers whose own metadata has optional set to true. Resolve "
          "each name from the declaring package using normal graph lookup, "
          "including nested installations. Ignore version ranges.",
          '''function inspect(graph) {
  const missing = new Set();
  for (const pkg of graph) {
    for (const name of pkg.peers.keys()) {
      const metadata = pkg.raw.peerDependenciesMeta ?? {};
      if (metadata[name]) continue;
      const match = graph.get("node_modules/" + name);
      if (!match) missing.add(name);
    }
  }
  return [...missing].sort();
}''',
          (("if (metadata[name])", "if (metadata[name]?.optional === true)"),
           ('graph.get("node_modules/" + name)', 'graph.resolve(pkg, name)')),
          (("required metadata", _peer("react"), ["react"]),
           ("empty metadata", _pkg(peerDependencies=_deps("db"), peerDependenciesMeta={"db": {}}), ["db"]),
           ("local peer", {**_pkg(peerDependencies=_deps("db")), "app/node_modules/db": {}}, []),
           ("nested sibling", {"a/node_modules/b": {"peerDependencies": _deps("c")}, "a/node_modules/c": {}}, [])),
          (("scoped required", _peer("@scope/a"), ["@scope/a"]),
           ("scoped nested", {"@x/app": {"peerDependencies": _deps("x")}, "@x/app/node_modules/x": {}}, []),
           ("unrelated copy", {**_peer("a"), "other/node_modules/a": {}}, ["a"])),
          (("optional", _peer("react", True), []), ("present", _peer("db", installed=True), []))),
    Issue("majors", "Runtime major version drift",
          "List names installed at two or more distinct numeric major versions. "
          "Ignore entries marked dev and entries without a version. Versioned "
          "entries use major.minor.patch with optional prerelease or build suffix.",
          '''function inspect(graph) {
  const releases = new Map();
  for (const pkg of graph) {
    if (!pkg.version) continue;
    const major = pkg.version[0];
    if (!releases.has(pkg.name)) releases.set(pkg.name, new Set());
    releases.get(pkg.name).add(major);
  }
  const conflicts = [];
  for (const [name, versions] of releases) {
    if (versions.size > 1) conflicts.push(name);
  }
  return conflicts.sort();
}''',
          (("if (!pkg.version) continue;", "if (!pkg.version || pkg.raw.dev) continue;"),
           ("pkg.version[0]", 'pkg.version.split(".")[0]')),
          (("ten and one", _versions("1.2.0", "10.0.1"), ["lib"]),
           ("two digits", _versions("21.0.0", "22.4.1"), ["lib"]),
           ("dev only", {"lib": {"version": "2.0.0", "dev": True}, "app/node_modules/lib": {"version": "1.0.0"}}, []),
           ("test runner", {"x": {"version": "3.0.0"}, "test/node_modules/x": {"version": "4.0.0", "dev": True}}, [])),
          (("large prerelease", _versions("100.0.1-alpha", "11.0.0"), ["lib"]),
           ("runtime survives", {**_versions("1.0.0", "1.1.0"), "d/node_modules/lib": {"dev": True, "version": "5.0.1"}}, []),
           ("many installs", _versions("17.0.0", "17.5.4", "18.0.0"), ["lib"])),
          (("patch release", _versions("1.0.0", "1.0.1"), []), ("major change", _versions("2.0.0", "3.1.0"), ["lib"]))),
    Issue("registries", "External archive inventory",
          "List packages whose resolved URL uses HTTP or HTTPS and whose normalized "
          "hostname differs from registry.npmjs.org. Ignore non-web and invalid "
          "references. Compare hostnames case-insensitively, excluding ports.",
          '''function inspect(graph) {
  const external = new Set();
  for (const pkg of graph) {
    const source = pkg.raw.resolved;
    if (!source || !source.startsWith("https://")) continue;
    if (source.includes("registry.npmjs.org")) continue;
    if (!pkg.registry) continue;
    external.add(pkg.name);
  }
  return [...external].sort();
}''',
          (('!source.startsWith("https://")', r'!/^https?:\/\//i.test(source)'),
           ('source.includes("registry.npmjs.org")', 'pkg.registry === "registry.npmjs.org"')),
          (("http mirror", _pkg(resolved="http://mirror.test/a"), ["app"]),
           ("case insensitive", _pkg(resolved="https://REGISTRY.NPMJS.ORG/a"), []),
           ("mirror prefix", _pkg(resolved="https://mirror.test/registry.npmjs.org/a"), ["app"]),
           ("subdomain", _pkg(resolved="https://cache.registry.npmjs.org/a"), ["app"])),
          (("mixed scheme", _pkg(resolved="HTTP://archives.test/a.tgz"), ["app"]),
           ("port", _pkg(resolved="https://REGISTRY.npmjs.ORG:8090/a"), []),
           ("custom suffix", _pkg(resolved="https://registry.npmjs.org.example/a"), ["app"])),
          (("local tarball", _pkg(resolved="file:abc.tgz"), []), ("mirror", _pkg(resolved="https://mirror.test"), ["app"]))),
    Issue("commands", "Executable name collisions",
          "List command names exposed by at least two distinct package names, "
          "including nested installs. A string bin exposes the package's unscoped "
          "basename. An object exposes its keys. Multiple versions of one "
          "package do not conflict with each other.",
          '''function inspect(graph) {
  const owners = new Map();
  const collisions = new Set();
  for (const pkg of graph) {
    const bin = pkg.raw.bin;
    if (!bin) continue;
    const commands = typeof bin === "string" ? [pkg.name] : Object.keys(bin);
    for (const command of commands) {
      if (owners.has(command)) collisions.add(command);
      owners.set(command, pkg.name);
    }
  }
  return [...collisions].sort();
}''',
          (("? [pkg.name] :", '? [pkg.name.split("/").at(-1)] :'),
           ("if (owners.has(command))", "if (owners.has(command) && owners.get(command) !== pkg.name)")),
          (("scope overlap", {"@a/build": {"bin": "cli.js"}, "build": {"bin": "start"}}, ["build"]),
           ("scope alias", {"@x/dev": {"bin": "dev"}, "y": {"bin": {"dev": "run"}}}, ["dev"]),
           ("nested copy", {"x": {"bin": "a"}, "a/node_modules/x": {"bin": "b"}}, []),
           ("same owner", {"x": {"bin": {"t": "p"}}, "lib/node_modules/x": {"bin": {"t": "q"}}}, [])),
          (("two scopes", {"@a/tool": {"bin": "."}, "@b/tool": {"bin": "."}}, ["tool"]),
           ("aliased owner", {"x": {"bin": "x"}, "b": {"name": "x", "bin": "b"}}, []),
           ("several commands", {"@p/a": {"bin": "."}, "z": {"bin": {"b": ".", "a": "."}}, "b": {"bin": "."}}, ["a", "b"])),
          (("no binary", _pkg(), []), ("conflict", {"x": {"bin": "a"}, "y": {"bin": {"x": "b"}}}, ["x"]))),
    Issue("impact", "Native rebuild impact",
          "List all packages that directly or transitively depend on an installed "
          "package with hasInstallScript true, following ordinary runtime edges only. "
          "Exclude the root and the script packages themselves. Handle cycles.",
          '''function inspect(graph) {
  const reverse = graph.reverse();
  const scripts = [...graph].filter(pkg => pkg.raw.hasInstallScript);
  const affected = new Set(scripts);
  for (const native of scripts) {
    for (const parent of reverse.get(native.path)) {
      affected.add(parent);
    }
  }
  const names = new Set();
  for (const pkg of affected) {
    if (!pkg.root && !pkg.raw.hasInstallScript) names.add(pkg.name);
  }
  return [...names].sort();
}''',
          (("const reverse = graph.reverse();", "const reverse = graph.reverse({optional: false});"),
           ("for (const native of scripts)", "for (const native of affected)")),
          (("transitive", {**_chain("a", "b", "c"), "c": {"hasInstallScript": True}}, ["a", "b"]),
           ("deep import", {**_chain("a", "b", "c", "d"), "d": {"hasInstallScript": True}}, ["a", "b", "c"]),
           ("optional", {**_pkg(optionalDependencies=_deps("native")), "native": {"hasInstallScript": True}}, []),
           ("override", {**_pkg(dependencies=_deps("x"), optionalDependencies=_deps("x")), "x": {"hasInstallScript": True}}, [])),
          (("cycle", {"a": {"dependencies": _deps("b")}, "b": {"dependencies": _deps("a", "c")}, "c": {"hasInstallScript": True}}, ["a", "b"]),
           ("optional branch", {**_chain("a", "b"), "b": {"optionalDependencies": _deps("c")}, "c": {"hasInstallScript": True}}, []),
           ("fork", {**_chain("x", "y", "z"), "a": {"dependencies": _deps("y")}, "z": {"hasInstallScript": True}}, ["a", "x", "y"])),
          (("direct", {**_chain("a", "b"), "b": {"hasInstallScript": True}}, ["a"]), ("plain", _chain("x", "y"), []))),
    Issue("licenses", "License alternatives",
          "List packages with no acceptable license alternative. Accept MIT, "
          "ISC and Apache-2.0 exactly. Input is missing, a single SPDX identifier, "
          "or a flat expression with uppercase OR and AND, optionally enclosed "
          "in one pair of parentheses. AND binds tighter and requires all terms.",
          r'''function acceptable(expression) {
  const allowed = new Set(["ISC", "MIT", "Apache-2.0"]);
  const body = expression.trim().replace(/^\(|\)$/g, "");
  const choices = body.split(/\s+OR\s+/);
  return choices.every(choice => {
    const terms = choice.trim().split(/\s+AND\s+/);
    return terms.some(term => allowed.has(term));
  });
}

function inspect(graph) {
  const rejected = new Set();
  for (const pkg of graph) {
    if (!acceptable(pkg.raw.license ?? "")) rejected.add(pkg.name);
  }
  return [...rejected].sort();
}''',
          (("choices.every(", "choices.some("), ("terms.some(", "terms.every(")),
          (("permitted alternative", _pkg(license="MIT OR GPL-3.0"), []),
           ("parentheses", _pkg(license="(Unlicense OR ISC)"), []),
           ("obligations", _pkg(license="MIT AND Unlicense"), ["app"]),
           ("reversed obligations", _pkg(license="BSD-2-Clause AND ISC"), ["app"])),
          (("compound", _pkg(license="MIT AND ISC OR BSD-3-Clause"), []),
           ("all obligations", _pkg(license="(ISC AND Apache-2.0 AND LicenseRef-X)"), ["app"]),
           ("whitespace", _pkg(license="  MIT  OR  LicenseRef-Z  "), [])),
          (("missing", _pkg(), ["app"]), ("permitted", _pkg(license="ISC AND MIT"), []))),
    Issue("prerelease", "Preview release audit",
          "List installed packages with a prerelease component in an exact "
          "major.minor.patch version. Ignore build metadata even if it contains "
          "hyphens. Exclude releases whose first prerelease identifier is exactly "
          "'internal'. Missing versions are skipped.",
          '''function inspect(graph) {
  const previews = new Set();
  for (const pkg of graph) {
    const version = pkg.version;
    if (!version) continue;
    const index = version.indexOf("-");
    if (index < 0) continue;
    const release = version.slice(index + 1);
    if (release.startsWith("internal")) continue;
    previews.add(pkg.name);
  }
  return [...previews].sort();
}''',
          (("const version = pkg.version;", 'const version = pkg.version?.split("+")[0];'),
           ('release.startsWith("internal")', 'release.split(".")[0] === "internal"')),
          (("build date", _pkg(version="1.2.3+2026-10"), []),
           ("hash build", _pkg(version="1.2.3+ci-9.a"), []),
           ("internalized", _pkg(version="1.2.3-internalized.0"), ["app"]),
           ("hyphen label", _pkg(version="1.2.3-internal-rc"), ["app"])),
          (("internal prefix", _pkg(version="13.2.0-internals+ci-4"), ["app"]),
           ("dotted build", _pkg(version="0.0.0+rc.2-beta"), []),
           ("similar label", _pkg(version="1.0.2-internal2.0"), ["app"])),
          (("internal", _pkg(version="1.0.1-internal.2"), []), ("candidate", _pkg(version="2.3.4-rc.0+build"), ["app"]))),
    Issue("cycles", "Circular import membership",
          "List every package participating in a directed dependency cycle, "
          "including self references. Traverse all installed components, even "
          "unreachable ones, using runtime and optional edges. Do not report "
          "packages that only lead into a cycle.",
          '''function inspect(graph) {
  const cyclic = new Set();
  for (const start of graph) {
    const pending = [...graph.children(start, {optional: false})];
    const seen = new Set();
    for (const next of pending) {
      if (seen.has(next)) continue;
      if (next === start && seen.size > 0) {
        cyclic.add(start.name);
        break;
      }
      seen.add(next);
      pending.push(...graph.children(next, {optional: false}));
    }
  }
  return [...cyclic].sort();
}''',
          (("next === start && seen.size > 0", "next === start"),
           ("graph.children(start, {optional: false})", "graph.children(start)"),
           ("graph.children(next, {optional: false})", "graph.children(next)")),
          (("self reference", _pkg(dependencies=_deps("app")), ["app"]),
           ("scoped self", {"@a/b": {"dependencies": _deps("@a/b")}}, ["@a/b"]),
           ("optional edge", {**_chain("a", "b"), "b": {"optionalDependencies": _deps("a")}}, ["a", "b"]),
           ("optional loop", _pkg(optionalDependencies=_deps("app")), ["app"])),
          (("tail", {**_chain("a", "b", "c"), "c": {"optionalDependencies": _deps("b")}}, ["b", "c"]),
           ("self and tail", {**_chain("z", "x"), "x": {"dependencies": _deps("x")}}, ["x"]),
           ("indirect", {**_chain("p", "q", "r"), "r": {"optionalDependencies": _deps("p")}}, ["p", "q", "r"])),
          (("ordinary cycle", {**_chain("x", "y"), "y": {"dependencies": _deps("x")}}, ["x", "y"]),
           ("acyclic", _chain("a", "b", "c"), []))),
    Issue("funding", "Sponsor link inventory",
          "List packages with no usable funding link. Funding can be a string, "
          "an object with url, or an array mixing both forms. One absolute "
          "HTTPS URL with a hostname is sufficient. Ignore missing or invalid links.",
          '''function funded(item) {
  const link = typeof item === "string" ? item : item?.url;
  try {
    return Boolean(new URL(link).hostname);
  } catch {
    return false;
  }
}

function inspect(graph) {
  const missing = new Set();
  for (const pkg of graph) {
    const sources = [pkg.raw.funding].flat();
    if (!sources.length || !sources.every(funded)) missing.add(pkg.name);
  }
  return [...missing].sort();
}''',
          (("return Boolean(new URL(link).hostname);", 'const url = new URL(link);\n    return url.protocol === "https:" && Boolean(url.hostname);'),
           ("sources.every(funded)", "sources.some(funded)")),
          (("http only", _pkg(funding="http://fund.test/a"), ["app"]),
           ("ftp link", _pkg(funding={"url": "ftp://files.test"}), ["app"]),
           ("fallback", _pkg(funding=["bad", "https://fund.test/ok"]), []),
           ("mixed shape", _pkg(funding=[{"url": "https://abc.test"}, {}]), [])),
          (("custom scheme", _pkg(funding="git://repo.test/x"), ["app"]),
           ("partial metadata", _pkg(funding=[None, "bad", {"url": "https://fund.test"}]), []),
           ("multiple insecure", _pkg(funding=["http://foo.test", "ftp://foo.test"]), ["app"])),
          (("absent", _pkg(), ["app"]), ("valid", _pkg(funding="https://fund.test"), []))),
)

_JS_TESTS = r'''"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {Package, parseLock, parentPath, packageName} = require("../src/packages");
const {Graph} = require("../src/graph");
const {Report, quote} = require("../src/output");
const {Audit, Filter, parse, transform} = require("../src/@MODULE@");

const graph = Graph.read("fixtures/package-lock.json");
const audit = new Audit(graph);

test("round trip preserves package metadata", () => {
  const copy = Graph.parse(graph.serialize());
  assert.deepEqual([...copy], [...graph]);
});

test("root is not a package row", () => {
  assert.equal(graph.size, 62);
  assert.equal(audit.inventory().length, graph.size);
});

test("resolve direct dependency", () => {
  assert.equal(graph.resolve(graph.root, "vitest").version, "5.1.2");
});

test("nearest installed copy wins", () => {
  const sub = new Package("node_modules/a/node_modules/b", {});
  const local = new Package("node_modules/a/node_modules/x", {});
  const global = new Package("node_modules/x", {});
  const index = new Graph([graph.root, sub, local, global]);
  assert.equal(index.resolve(sub, "x"), local);
});

test("dependency path", () => {
  assert.deepEqual(graph.shortest("node_modules/chai"), ["node_modules/vitest", "node_modules/chai"]);
});

test("reverse edges include root", () => {
  assert.ok(graph.reverse().get("node_modules/vitest").includes(graph.root));
});

test("walking visits each path once", () => {
  const paths = [...graph.walk()].map(pkg => pkg.path);
  assert.equal(new Set(paths).size, paths.length);
});

test("fixture is stable after reporting", () => {
  const before = graph.serialize();
  audit.summary();
  assert.equal(graph.serialize(), before);
});

test("removing installed packages", () => {
  const empty = new Graph([graph.root]);
  assert.equal(graph.diff(empty).removed.length, graph.size);
});

test("optional platform selector", () => {
  const linux = new Filter({os: "linux"});
  assert.ok(linux.matches(graph.named("lightningcss-linux-x64-gnu")[0]));
  assert.ok(!linux.matches(graph.named("lightningcss-darwin-x64")[0]));
});

test("aggregate licenses", () => {
  const counts = audit.report("licenses").records;
  assert.equal(counts.reduce((n, row) => n + row.count, 0), graph.size);
});

test("inventory pagination", () => {
  const report = audit.inventory();
  assert.deepEqual([...report.pages(9)].flatMap(page => page.records), report.records);
});

test("scope selection", () => {
  const filter = new Filter({names: ["@types"]});
  assert.equal([...filter.select(graph)].length, 3);
});

test("top names", () => {
  const options = parse(["--sort", "name", "--columns", "name", "--limit", "1"]);
  const rows = transform(audit.inventory(), options).project();
  assert.deepEqual(rows, [{name: "@jridgewell/resolve-uri"}]);
});

for (const name of [
  "inventory", "dependencies", "missing", "findings", "routes", "orphans",
  "versions", "inbound", "commands", "engines", "funding", "licenses",
  "registries", "scopes",
]) {
  test(name + " projects only selected fields", () => {
    const report = audit.report(name);
    const column = report.fields[0];
    const result = JSON.parse(report.select([column]).render("json"));
    assert.deepEqual(result, report.records.map(row => ({[column]: row[column]})));
  });

  test(name + " writes one object per line", () => {
    const report = audit.report(name);
    const lines = report.render("jsonl").split("\n").filter(Boolean);
    assert.deepEqual(lines.map(line => JSON.parse(line)), report.project());
  });

  test(name + " CSV has a header and escaped records", () => {
    const report = audit.report(name);
    const lines = report.render("csv").split("\r\n");
    assert.equal(lines[0], report.fields.join(","));
    assert.equal(lines.length, report.length + 2);
    assert.equal(lines.at(-1), "");
  });
}

for (const path of [
  "node_modules/dep", "node_modules/@scope/dep",
  "node_modules/a/node_modules/dep", "node_modules/@scope/a/node_modules/@scope/dep",
]) {
  test("path parsing " + path, () => {
    const offset = path.lastIndexOf("node_modules/");
    assert.equal(packageName(path), path.slice(offset + 13));
    assert.equal(parentPath(path), path.slice(0, Math.max(0, offset - 1)));
  });
}

for (const input of ["", "[]", "null", "{}", "false", '{"lockfileVersion":1}',
                     '{"lockfileVersion":3,"packages":{}}']) {
  test("reject malformed lock " + input, () => {
    assert.throws(() => parseLock(input));
  });
}

for (const path of ["/x", "..", ".", "node_modules//x", "a/../b", "x\\b"]) {
  test("reject bad path " + path, () => {
    assert.throws(() => new Package(path, {}), /invalid package path/);
  });
}

for (const flag of ["--limit", "--offset", "--max-depth"]) {
  for (const bad of ["1.5", "10x", "9007199254740992"]) {
    test("reject " + flag + "=" + bad, () => {
      assert.throws(() => parse([flag, bad]), /invalid/);
    });
  }
}

for (const [value, expected] of [
  ["", ""], [null, ""], [0, "0"], ["a,b", '"a,b"'],
  ['a"b', '"a""b"'], ["a\nb", '"a\nb"'], ["a\rb", '"a\rb"'],
]) {
  test("quote " + JSON.stringify(value), () => assert.equal(quote(value), expected));
}
'''

_JS_CASES = '''"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const {Graph} = require("../src/graph");
const {inspect} = require("../src/@MODULE@");

function check(entries, expected) {
  const packages = {"": {}};
  for (const [key, value] of Object.entries(entries)) {
    packages[key ? "node_modules/" + key : ""] = value;
  }
  const graph = Graph.parse(JSON.stringify({lockfileVersion: 3, packages}));
  assert.deepEqual(inspect(graph), expected);
}
'''


_JS_CONTROLS = {
    "targets": ("portable and native", {"ui": {}, "db": {"os": ["win32"], "cpu": ["x64"]}}, ["db"]),
    "peers": ("optional and required", {"ui": {"peerDependencies": _deps("a", "b"),
               "peerDependenciesMeta": {"a": {"optional": True}}}}, ["b"]),
    "majors": ("prerelease and stable", _versions("12.0.1", "12.9.0-beta.1", "12.8.0"), []),
    "registries": ("non web", {"repo": {"resolved": "git+https://example.org/x"}, "local": {}}, []),
    "commands": ("different executables", {"m": {"bin": "start"}, "n": {"bin": "start"}}, []),
    "impact": ("script at root", {"": {"dependencies": _deps("tool")}, "tool": {"hasInstallScript": True}}, []),
    "licenses": ("all forbidden", {"pkg": {"license": "BSD-3-Clause OR Unlicense"}, "lib": {}}, ["lib", "pkg"]),
    "prerelease": ("internal with build", {"dev": {"version": "4.2.1-internal+ci-1"}}, []),
    "cycles": ("diamond", {"a": {"dependencies": _deps("b", "c")}, "b": {"dependencies": _deps("c")}, "c": {}}, []),
    "funding": ("empty list", {"a": {"funding": []}, "b": {"funding": {"url": "https://fund.test"}}}, ["a"]),
}


def _js_cases(issue, hidden):
    cases = (*issue.hidden, _JS_CONTROLS[issue.module]) if hidden else issue.visible + issue.examples
    content = _JS_CASES.replace("@MODULE@", issue.module)
    for name, entries, expected in cases:
        content += (f"\ntest({json.dumps(name)}, () => {{\n"
                    f"  check({json.dumps(entries)}, {json.dumps(expected)});\n}});\n")
    return content


def _build(number, issue, python):
    prefix = "py" if python else "js"
    task_id = f"{prefix}_{number:02d}"
    template = _PY_ENGINE if python else _JS_ENGINE
    source = (template.replace("@POLICY@", issue.source)
              .replace("@MODULE@", issue.module).replace("@TITLE@", issue.title))
    if python:
        primary = f"{issue.module}.py"
        cmd = ("python3", "-m", "unittest", "-v")
        fixture = "fixtures/events.json"
        files = {
            primary: source, "events.py": _EVENTS, "journal.py": _STORE, "reports.py": _REPORTS,
            "tests/__init__.py": "", fixture: _fixture(issue),
            "tests/test_feed.py": _PY_TESTS.replace("@MODULE@", issue.module),
            "tests/test_projection.py": _py_cases(issue, False),
        }
        hidden = {"tests/test_hidden.py": _py_cases(issue, True)}
        layout = (f"`{primary}` projects one subject's events in ascending timestamp order "
                  "(ingestion order breaks ties). `events.py` decodes feeds, `journal.py` "
                  "indexes events and `reports.py` formats results. Times are in seconds.\n\n"
                  f"Try `python3 {primary} {fixture} --top 3`.")
    else:
        primary = f"src/{issue.module}.js"
        cmd = ("node", "--test", "--test-reporter=spec")
        fixture = "fixtures/package-lock.json"
        lock = Path(__file__).resolve().parents[1] / "fixtures/astra20/package-lock.json"
        files = {
            primary: source, "src/packages.js": _PACKAGES, "src/graph.js": _GRAPH,
            "src/output.js": _OUTPUT, fixture: lock.read_text(encoding="utf-8"),
            "package.json": json.dumps({"name": issue.module, "private": True, "type": "commonjs",
                                        "scripts": {"test": " ".join(cmd)}}, indent=2) + "\n",
            "test/inventory.test.js": _JS_TESTS.replace("@MODULE@", issue.module),
            "test/policy.test.js": _js_cases(issue, False),
        }
        hidden = {"test/hidden.test.js": _js_cases(issue, True)}
        layout = (f"`{primary}` runs the audit. `src/packages.js` decodes lock entries, "
                  "`src/graph.js` resolves the installed tree and `src/output.js` formats reports. "
                  "Return sorted unique strings from inspect. Exclude the root.\n\n"
                  f"Try `node {primary} {fixture}`. The sample Vitest lock is data only.")
    files["README.md"] = (f"# {issue.title}\n\n{layout}\n\n## Expected behavior\n\n{issue.contract}\n\n"
                          f"Run `{' '.join(cmd)}` from the repo root. No installation required.\n")
    prompt = (f"Fix the failing tests for {issue.title}. {issue.contract} "
              f"Preserve the public API. Change implementation files only. "
              f"Run `{' '.join(cmd)}` to verify. No external dependencies.")
    return TaskSpec(task_id, "python" if python else "node", issue.title, prompt,
                    cmd, files, hidden, {primary: issue.fixes}, primary, fixture)


TASKS = [_build(i, issue, python) for i, pair in enumerate(zip(_PY, _JS, strict=True), 1)
         for python, issue in zip((True, False), pair)]
_BY_ID = {task.task_id: task for task in TASKS}


def get_task(task_id):
    return _BY_ID[task_id]
