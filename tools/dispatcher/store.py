"""Destination state. Every ownership change linearizes inside BEGIN IMMEDIATE."""
from __future__ import annotations

from contextlib import contextmanager
import base64
import hashlib
import json
import random
import sqlite3
import time
import uuid

from . import pressure, provider_wait, queue_reasons
from .placement import rank, selected_pool


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS finding(
 source TEXT, id TEXT, digest TEXT, body TEXT, created REAL, registered REAL, delivered REAL,
 PRIMARY KEY(source,id));
CREATE TABLE IF NOT EXISTS output(
 task TEXT PRIMARY KEY, run TEXT, value TEXT);
CREATE TABLE IF NOT EXISTS coding_result(
 run TEXT PRIMARY KEY REFERENCES attempt(run), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS coding_revision(
 run TEXT NOT NULL REFERENCES attempt(run), revision TEXT NOT NULL, parent TEXT NOT NULL,
 request TEXT NOT NULL, value TEXT, PRIMARY KEY(run,revision), UNIQUE(run,parent));
CREATE TABLE IF NOT EXISTS task(
 id TEXT PRIMARY KEY, job TEXT NOT NULL, state TEXT NOT NULL, generation INTEGER DEFAULT 0,
 due REAL NOT NULL, why TEXT DEFAULT '{}', checkpoint TEXT, result TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS amendment(
 source TEXT, request TEXT, task TEXT REFERENCES task(id), revision INTEGER, changes TEXT, created REAL,
 PRIMARY KEY(source,request), UNIQUE(task,revision));
CREATE TABLE IF NOT EXISTS submission(
 source TEXT NOT NULL, request TEXT NOT NULL, body TEXT NOT NULL, task TEXT UNIQUE REFERENCES task(id),
 refusal TEXT, created REAL NOT NULL, PRIMARY KEY(source,request));
CREATE TABLE IF NOT EXISTS desk_order(
 task TEXT PRIMARY KEY REFERENCES task(id), origin_device TEXT NOT NULL, work_id TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS shared_retry(
 source TEXT NOT NULL, request TEXT NOT NULL, digest TEXT NOT NULL,
 task TEXT NOT NULL REFERENCES desk_order(task), PRIMARY KEY(source,request));
CREATE TABLE IF NOT EXISTS desk_offer(
 task TEXT NOT NULL REFERENCES desk_order(task), revision INTEGER NOT NULL, offer TEXT NOT NULL UNIQUE,
 sender TEXT NOT NULL, sender_device TEXT NOT NULL, recipient TEXT NOT NULL, recipient_device TEXT NOT NULL,
 offered REAL NOT NULL, outcome TEXT, resolved REAL, PRIMARY KEY(task,revision));
CREATE TABLE IF NOT EXISTS withdrawal(
 source TEXT NOT NULL, project TEXT NOT NULL, request TEXT NOT NULL, created REAL NOT NULL,
 PRIMARY KEY(source,project,request));
CREATE TABLE IF NOT EXISTS attempt(
 task TEXT REFERENCES task(id), generation INTEGER, machine TEXT, pool TEXT, session TEXT,
 run TEXT UNIQUE, mib INTEGER, started REAL, finished REAL, failure TEXT, evidence TEXT, sample TEXT,
 PRIMARY KEY(task,generation));
CREATE TABLE IF NOT EXISTS saved_session(
 run TEXT PRIMARY KEY REFERENCES attempt(run), resume_id TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS one_result ON attempt(task)
 WHERE finished IS NOT NULL AND failure IS NULL;
CREATE TABLE IF NOT EXISTS projection(
 run TEXT PRIMARY KEY REFERENCES attempt(run), digest TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS handoff(
 run TEXT PRIMARY KEY REFERENCES projection(run), request TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS forwarded(run TEXT PRIMARY KEY REFERENCES projection(run), consumed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS draining(run TEXT PRIMARY KEY REFERENCES attempt(run));
CREATE TABLE IF NOT EXISTS effect(
 task TEXT REFERENCES task(id), key TEXT, generation INTEGER, state TEXT, receipt TEXT,
 PRIMARY KEY(task,key));
"""


class Store:
    def __init__(self, path, clock=time.time):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=15)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.clock = clock

    @contextmanager
    def write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def rows(self, query, *args):
        return [dict(row) for row in self.db.execute(query, args)]

    def submit(self, job, *, why=None):
        task = job.get('order_id') or uuid.uuid4().hex
        now = self.clock()
        self.db.execute("INSERT INTO task(id,job,state,due,created,why) VALUES(?,?,'queued',?,?,?)",
                        (task, json.dumps(job, allow_nan=False), now, now, json.dumps(why or {})))
        return task

    def get(self, task):
        rows = self.rows("SELECT * FROM task WHERE id=?", task)
        if not rows:
            raise ValueError("unknown task")
        row = rows[0]
        for field in ("job", "why", "result"):
            if row[field] is not None:
                row[field] = json.loads(row[field])
        return row

    def note(self, attempt, message, *, blocker=None):
        with self.write():
            if self.current(attempt):
                why = dict(held=message)
                if blocker:
                    why.update(blocker=blocker, fallback="rechecking the original run each cycle")
                self.db.execute("UPDATE task SET why=? WHERE id=?", (json.dumps(why), attempt["task"]))

    def queue(self):
        return self.rows("SELECT id,state,generation,due,why FROM task WHERE state='queued' ORDER BY due,id")

    def history(self, task):
        return self.rows("SELECT * FROM attempt WHERE task=? ORDER BY generation", task)

    def active(self):
        attempts = self.rows("""SELECT * FROM attempt
            WHERE finished IS NULL OR run IN (SELECT run FROM draining)""")
        for attempt in attempts:
            task = self.get(attempt["task"])
            attempt["cancelled"] = task["state"] == "cancelled"
            targets = task["job"]["targets"]
            if isinstance(targets, dict):
                attempt["workspace"] = targets.get(attempt["machine"])
        return attempts

    def release(self, run, final=None):
        with self.write():
            removed = self.db.execute("DELETE FROM draining WHERE run=?", (run,)).rowcount
            if removed and final:
                # An accepted early proof has its own immutable code and time.
                self.db.execute("""UPDATE attempt SET evidence=json_set(evidence,'$.drain_exit',json(?))
                                WHERE run=? AND finished IS NOT NULL""", (json.dumps(final), run))

    def park(self, task, reason, *, checkout=False, revision=None):
        with self.write():
            row = self.get(task)
            if row["state"] != "queued" or (revision is not None and row["job"].get("revisions", 0) != revision):
                return False
            why = dict(blocker=reason, reason_codes=[queue_reasons.code(reason)],
                       fallback="retrying the same order each cycle")
            due = row["due"]
            if checkout:
                now = self.clock()
                previous = row["why"] if row["why"].get("blocker") == reason else {}
                since = previous.get("blocked_since", now)
                delay = min(300, 15 * 2 ** min(5, previous.get("checks", 0)))
                due = now + delay
                why.update(blocked_since=min(now, since), checked_at=now,
                           checks=min(6, previous.get("checks", 0) + 1), retry_at=due,
                           fallback="check the checkout on the worker or correct the original order at its source")
            self.db.execute("UPDATE task SET why=?,due=? WHERE id=? AND state='queued'",
                            (json.dumps(why), due, task))
            return True

    def plan(self, task, job):
        with self.write():
            # A scheduler may have read the old job before the origin edited it.
            return self.db.execute("""UPDATE task SET job=? WHERE id=? AND state='queued'
                AND coalesce(json_extract(job,'$.revisions'),0)=?""",
                (json.dumps(job), task, job.get("revisions", 0))).rowcount == 1

    def output(self, attempt, value):
        data = base64.b64decode(value["content"], validate=True)
        if len(data) > 16384 or hashlib.sha256(data).hexdigest() != value["sha256"]:
            raise ValueError("invalid return digest")
        with self.write():
            if self.current(attempt):
                # Freeze the first verified publication per run. Only the
                # current generation may replace a previous run's review.
                self.db.execute("""INSERT INTO output VALUES(?,?,?)
                                ON CONFLICT(task) DO UPDATE SET run=excluded.run, value=excluded.value
                                WHERE output.run != excluded.run""",
                                (attempt["task"], attempt["run"], json.dumps(value)))

    def verified(self, attempt, evidence, *, resume_id=None):
        with self.write():
            if self.current(attempt):
                if resume_id:
                    self.db.execute("INSERT OR IGNORE INTO saved_session VALUES(?,?)", (attempt["run"], resume_id))
                    if not self.rows("SELECT 1 FROM saved_session WHERE run=? AND resume_id=?",
                                     attempt["run"], resume_id):
                        raise ValueError("saved session changed during observation")
                self.db.execute("UPDATE task SET why=? WHERE id=?",
                                (json.dumps(dict(verification=evidence)), attempt["task"]))

    def resume(self, task):
        """Return private resume arguments for the verified current attempt only."""
        rows = self.rows("""SELECT s.resume_id,a.machine,t.job FROM task t
            JOIN attempt a ON a.task=t.id AND a.generation=t.generation
            JOIN saved_session s ON s.run=a.run
            WHERE t.id=? AND json_extract(t.why,'$.verification.resumable')=1""", task)
        if not rows:
            return None
        row = rows[0]
        job = json.loads(row["job"])
        return dict(resume_id=row["resume_id"], target=row["machine"], branch=job["branch"],
                    worktree=job["targets"][row["machine"]].rsplit("/", 1)[-1])

    def report(self):
        return self.rows("""SELECT a.task, a.generation, a.run, a.machine, a.pool, a.session,
            a.started, a.finished, a.failure, a.mib, t.state, t.job, a.evidence, p.digest AS projection, f.consumed AS recorded,
            d.run IS NOT NULL AS draining FROM attempt a JOIN task t ON t.id=a.task
            LEFT JOIN projection p ON a.run=p.run LEFT JOIN forwarded f ON f.run=a.run
            LEFT JOIN draining d ON a.run=d.run ORDER BY a.started,a.run""")

    def reserve(self, task, nodes, samples, skipped=None, *, revision=None):
        with self.write():
            row, now = self.get(task), self.clock()
            if row["state"] != "queued" or (row["due"] > now and not skipped):
                return None
            job = row["job"]
            if revision is not None and job.get("revisions", 0) != revision:
                return None  # The corrected order needs its own checkout and policy checks.
            order, rejected = rank(job, nodes, samples, self.active(), self.history(task), now)
            if job.get("target") and job["target"] not in nodes:
                rejected[job["target"]] = ["target not registered"]
            for machine, reason in (skipped or {}).items():
                rejected[machine] = [reason]
                if machine in order:
                    order.remove(machine)
            why = dict(ranked=order, rejected=rejected, at=now)
            shadow_at = pressure.first_opportunity(row, rejected, samples, now)
            if shadow_at is not None:
                why.update(shadow_at=shadow_at, shadow_revision=job.get("revisions", 0))
            if not order:
                why.update(blocker="no eligible worker" if nodes else "no registered worker",
                           fallback="rechecking placement and harness currency each cycle")
                target = job.get("target")
                if target in rejected:
                    why["reason_codes"] = list(dict.fromkeys(map(queue_reasons.code, rejected[target])))
                    previous = row["why"]
                    since = (previous.get("blocked_since", now)
                             if why["reason_codes"] == previous.get("reason_codes") else now)
                    why.update(checked_at=now, blocked_since=min(now, since))
                    why.update(provider_wait.queued(job, samples.get(target, {}), rejected[target], now))
                if row["due"] > now and skipped:
                    why.update(blocker="; ".join(dict.fromkeys(skipped.values())),
                               fallback="retrying preparation after backoff", retry_at=row["due"])
            self.db.execute("UPDATE task SET why=? WHERE id=?", (json.dumps(why), task))
            if not order:
                return None
            name = order[0]
            gen = row["generation"] + 1
            run = uuid.uuid4().hex
            session = f'{job["project"]}-{task[:12]}-g{gen}'
            self.db.execute("UPDATE task SET state='running',generation=? WHERE id=?", (gen, task))
            admission = samples[name] if shadow_at is None else dict(samples[name], shadow_at=shadow_at)
            self.db.execute("""INSERT INTO attempt
                (task,generation,machine,pool,session,run,mib,started,sample) VALUES(?,?,?,?,?,?,?,?,?)""",
                            (task, gen, name, selected_pool(job, nodes[name], samples[name], self.active(), now)["id"], session, run,
                             job["mib"], now, json.dumps(admission, allow_nan=False)))
            return self.history(task)[-1]

    def current(self, attempt):
        return bool(self.rows("""SELECT 1 FROM task t JOIN attempt a
            ON a.task=t.id AND a.generation=t.generation
            WHERE t.id=? AND t.state='running' AND a.generation=? AND a.run=? AND a.finished IS NULL""",
                              attempt["task"], attempt["generation"], attempt["run"]))

    def checkpoint(self, attempt, oid):
        with self.write():
            if not self.current(attempt):
                return False
            self.db.execute("UPDATE task SET checkpoint=? WHERE id=?", (oid, attempt["task"]))
            return True

    def claim(self, attempt, key):
        """Only the first claim may execute. Reconcile ambiguous sends before doing more."""
        with self.write():
            if not self.current(attempt):
                return False
            return self.db.execute("INSERT OR IGNORE INTO effect VALUES(?,?,?,'pending',NULL)",
                                   (attempt["task"], key, attempt["generation"])).rowcount == 1

    def publish(self, attempt, digest, request):
        """Seal the exact compatibility request once, before the first worker handoff."""
        with self.write():
            if not self.current(attempt):
                return False
            inserted = self.db.execute("""INSERT OR IGNORE INTO projection
                SELECT ?,?,? FROM effect WHERE task=? AND generation=? AND key=? AND state='pending'""",
                (attempt["run"], digest, self.clock(), attempt["task"], attempt["generation"],
                 "launch/" + str(attempt["generation"]))).rowcount == 1
            if inserted:
                self.db.execute("INSERT INTO handoff VALUES (?,?)",
                                (attempt["run"], json.dumps(request, allow_nan=False)))
            return inserted

    def acknowledge(self, attempt, key, receipt):
        with self.write():
            if not self.current(attempt):
                return False
            return self.db.execute("""UPDATE effect SET state='done',receipt=?
                WHERE task=? AND key=? AND generation=? AND state='pending'""",
                                   (json.dumps(receipt), attempt["task"], key, attempt["generation"])).rowcount == 1

    def finish(self, attempt, *, failure=None, evidence=None, result=None, draining=False, blocker=None):
        """Only a running incarnation can spend retry budget or commit a result."""
        with self.write():
            if not self.current(attempt):
                return False
            task, gen = attempt["task"], attempt["generation"]
            row, now = self.get(task), self.clock()
            job = row["job"]
            due = now
            state = "succeeded" if failure is None else "failed"
            prior = [a["failure"] for a in self.history(task) if a["failure"]]
            recovery = job["replayable"] and row["checkpoint"]
            local_resume = job.get("resume_id") and not job["replayable"] and failure != "oom"
            pending = self.rows("SELECT key FROM effect WHERE task=? AND state='pending'", task)
            if pending:
                state = "held"
                failure = failure or "unresolved effect"
            elif job.get("order_id") and failure in ("preparation", "interrupted before launch"):
                state = "queued"
                if failure == "preparation":
                    # Still allow another destination in this placement pass.
                    due += min(900, 15 * 2 ** min(6, gen - 1))
            elif (failure in ("oom", "lost", "transient") and gen < 3 and failure not in prior
                  and (recovery or local_resume)):
                state = "queued"
                due += 2 ** gen + random.uniform(0, 1)
                if failure == "oom":
                    job["mib"] *= 2
            if draining and state == "succeeded":
                self.db.execute("INSERT INTO draining VALUES (?)", (attempt["run"],))
            self.db.execute("""UPDATE attempt SET finished=?,failure=?,evidence=?
                WHERE task=? AND generation=?""", (now, failure, json.dumps(evidence), task, gen))
            why = dict(failure=failure, pending=pending, verification=row["why"].get("verification"))
            if state == "queued" and failure == "preparation":
                why.update(blocker="worker preparation failed", fallback="retrying preparation after backoff",
                           retry_at=due)
            if blocker:
                why["blocker"] = blocker
                if failure == "settings":
                    why["verification"] = None
            self.db.execute("""UPDATE task SET state=?,due=?,job=?,result=?,why=? WHERE id=?""",
                            (state, due, json.dumps(job), json.dumps(result) if state == "succeeded" else None,
                             json.dumps(why), task))
            return True

    def cancel(self, task):
        """Fence results immediately. Retain occupied capacity until verified exit."""
        if not self.db.in_transaction:
            with self.write():
                return self.cancel(task)
        return self.db.execute("""UPDATE task SET state='cancelled'
            WHERE id=? AND state IN ('queued','running')""", (task,)).rowcount == 1

    def retired(self, attempt, final=None):
        with self.write():
            if self.get(attempt["task"])["state"] == "cancelled":
                self.db.execute("""UPDATE attempt SET finished=?,failure='cancelled',evidence=?
                    WHERE run=? AND task=? AND generation=? AND finished IS NULL""",
                                (self.clock(), json.dumps(final) if final else None, attempt["run"],
                                 attempt["task"], attempt["generation"]))
