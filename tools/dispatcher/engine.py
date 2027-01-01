"""One dispatch cycle. Missing evidence and uncertain sends cannot trigger blind replay."""
from __future__ import annotations

import json
import subprocess
import sys
import time

from . import checkpoint, currency, desktop, orders, pressure, scope, sync
from .routes import admission_evidence, check_job, Unavailable


ERRORS = (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.SubprocessError)
# Outlast the admission window (120s) and allow a final observer write.
LAUNCH_GRACE = 180


class Unverified(ValueError):
    """Static, public diagnostics. Never put command text, paths or worker errors here."""


def describe(prefix, exc):
    detail = str(exc).strip().replace("\n", " ")[-600:]
    return f"{prefix}: {type(exc).__name__}" + (f": {detail}" if detail else "")


class Engine:
    def __init__(self, store, routes, root):
        self.store, self.routes, self.root = store, routes, root
        self.vault = root / "checkpoints.git"
        self.load_window = pressure.Window()

    @staticmethod
    def params(row, attempt):
        job = row["job"]
        return dict(task=row["id"], run=attempt["run"], files=job["files"],
                    workspace=job["targets"][attempt["machine"]], oid=row["checkpoint"])

    def pull(self, row, attempt):
        name, args = attempt["machine"], self.params(row, attempt)
        oid = self.routes.request(name, "snapshot", args)["oid"]
        if oid == row["checkpoint"]:
            return
        bundle = self.routes.request(name, "export", dict(args, oid=oid), binary=True)
        checkpoint.receive(self.vault, row["id"], oid, args["files"], bundle)
        if not self.store.checkpoint(attempt, oid):
            raise ValueError("checkpoint fenced")

    def start(self, attempt):
        row = self.store.get(attempt["task"])
        oid = row["checkpoint"]
        if oid:
            args = self.params(row, attempt)
            bundle = checkpoint.export(self.vault, row["id"], oid)
            restored = self.routes.request(attempt["machine"], "restore", args, data=bundle)
            if restored.get("restored") != oid:
                raise ValueError("target failed restore verification")
        job = row["job"]
        if job.get("harness"):
            admission = self.routes.prepare(job, attempt, bool(oid), self.store)
        key = "launch/" + str(attempt["generation"])
        if self.store.claim(attempt, key):
            if job.get("harness"):
                self.routes.launch(job, attempt, bool(oid), admission, self.store)
            else:
                self.routes.launch(job, attempt, bool(oid))
            self.store.acknowledge(attempt, key, attempt["run"])

    def verify_order(self, job, attempt, sample, status):
        run = attempt["run"]
        if not self.store.rows("SELECT 1 FROM forwarded WHERE run=?", run):
            raise Unverified("missing recorded launcher receipt")
        if status.get("admitted") is not True or status.get("entered") is not True:
            raise Unverified("missing worker confinement entry receipt")
        native = sample.get("os") == "Darwin"
        if native:
            if (status.get("native") != sample.get("native") or status.get("budget_mib") != attempt["mib"]
                    or not desktop.limits_match(sample["native"], status.get("limits"))):
                raise Unverified("native worker limits do not match the reservation")
        else:
            if not scope.matches(status, run, attempt["mib"], sample):
                raise Unverified("worker scope or limits do not match the reservation")
            if status.get("exec_verified") is not True:
                raise Unverified("ordered harness arguments not observed on the supervised process")
        expected = admission_evidence(job, sample)
        if status.get("verification") != expected:
            raise Unverified("missing or mismatched harness settings, version, input or scope receipt")
        resume_id = None
        if job.get("persistent"):
            saved = status.get("saved")
            if not isinstance(saved, dict) or not isinstance(saved.get("id"), str) or not saved["id"]:
                raise Unverified("no saved session matching the ordered workspace, model and effort")
            if saved.get("model") != job["model"] or saved.get("effort") != job["effort"]:
                raise Unverified("saved session model or effort differs from the order")
            if job.get("resume_id") and saved["id"] != job["resume_id"]:
                raise Unverified("saved session ID differs from the requested resume ID")
            resume_id = saved["id"]
        evidence = dict(expected, confined=True, limits=status["limits"], resumable=bool(resume_id),
                        execution="native launcher" if native else "supervised process")
        if job.get("scope") == "read-only" and status.get("output_error") and not status.get("ended"):
            # Never re-expose an earlier return or clear its current blocker mid-write.
            return
        self.store.verified(attempt, evidence, resume_id=resume_id)
        if job.get("scope") == "read-only" and status.get("output") and not status.get("output_error"):
            self.store.output(attempt, status.pop("output"))

    def reconcile_absence(self, row, attempt, status):
        """A missing Linux session can leave a live, detached scope behind."""
        job, run = row["job"], attempt["run"]
        never_started = status.get("unknown") and status.get("entered") is False
        # Older desk adapters only reported session absence for pre-entry refusals.
        legacy = never_started and not job.get("order_id") and "scope_populated" not in status
        if not legacy and status.get("scope_populated") is not False:
            if status.get("scope_populated") is True:
                raise Unverified("terminal absent but the worker scope is still populated")
            raise Unverified("terminal absent and worker scope liveness unknown")
        last = max(attempt["started"], status.get("started", 0), status.get("observed", 0))
        if self.store.clock() - last <= LAUNCH_GRACE:
            raise Unverified("waiting for worker startup or final exit evidence")
        if attempt.get("finished") is not None:
            self.store.release(run)
        elif row["state"] == "cancelled":
            self.store.retired(attempt)
        elif never_started:
            if not job.get("order_id") and not self.store.rows("SELECT 1 FROM forwarded WHERE run=?", run):
                raise Unverified("worker has no scope status for the original run")
            self.store.acknowledge(attempt, "launch/" + str(attempt["generation"]), "launch-failed")
            if job.get("order_id"):
                self.store.finish(attempt, failure="preparation", evidence=status,
                                  blocker="worker never entered confinement, retrying the unchanged order")
            else:
                self.store.finish(attempt, failure="launch", evidence=status)
        else:
            # Keep pending effects held. Never infer an exit code or replay this attempt.
            self.store.finish(attempt, failure="missing exit", evidence=status,
                              blocker="worker session and scope ended without an exit receipt")

    def observe(self, attempt):
        row = self.store.get(attempt["task"])
        if not self.store.rows("SELECT 1 FROM effect WHERE task=? AND key=?",
                               attempt["task"], "launch/" + str(attempt["generation"])):
            # Restart between reservation and claiming the send. No external launch was possible.
            if row["state"] == "cancelled":
                self.store.retired(attempt)
            else:
                self.store.finish(attempt, failure="interrupted before launch")
            return
        job, run = row["job"], attempt["run"]
        proof = job.get("proof") is True
        sample = desktop.reservation(attempt)
        native = sample.get("os") == "Darwin"
        if native and sample.get("native") != desktop.policy(self.routes.nodes[attempt["machine"]]):
            raise ValueError("native route changed during supervision")
        # A cancellation rejects results immediately. Avoid a separate worker
        # process per live local scope. Only the full probe can release a slot.
        if (not native and row["state"] == "cancelled" and
                (holds := getattr(self.routes, "holds_cancelled", None)) and holds(attempt) is True):
            return
        status = self.routes.request(attempt["machine"], "status",
                                     dict(run=run, proof=proof, session=attempt.get("session"),
                                          collect=row["state"] == "running" and job.get("scope") == "read-only"))
        if status.get("run") != attempt["run"]:
            raise ValueError("worker outcome unknown")
        if not native:
            if status.get("ended") and status.get("scope_populated") is True:
                raise Unverified("worker exit conflicts with a populated scope")
            if not status.get("ended"):
                if status.get("session_present") is False:
                    return self.reconcile_absence(row, attempt, status)
                if status.get("scope_populated") is False:
                    raise Unverified("worker scope empty but terminal exit unconfirmed")
        blocker = None
        if (job.get("order_id") and row["state"] == "running"
                and not status.get("unknown") and not status.get("failure")):
            try:
                self.verify_order(job, attempt, sample, status)
            except Unverified as exc:
                if not status.get("ended"):
                    raise
                status["failure"] = "settings"
                blocker = str(exc)
        if native:
            # No absence inference on a protected machine, including after cancellation.
            if status.get("unknown") or status.get("native") != sample.get("native"):
                raise ValueError("native outcome unknown")
            if not status.get("ended"):
                return
            if not scope.matches(status, run, attempt["mib"], sample):
                raise ValueError("incomplete native exit evidence")
        if status.get("unknown"):
            raise Unverified("worker has no scope status for the original run")
        if attempt.get("finished") is not None or row["state"] == "cancelled":
            if status.get("ended"):
                # Cancellation fences output immediately. Only a matched exit
                # can supply measurements, independent of the release decision.
                final = (pressure.exit_sample(status)
                         if scope.matches(status, run, attempt["mib"], sample) else None)
                if attempt.get("finished") is not None:
                    self.store.release(run, final)
                else:
                    self.store.retired(attempt, final)
            return
        key = "launch/" + str(attempt["generation"])
        self.store.acknowledge(attempt, key, attempt["run"])
        if (job.get("capture_changes") and not status.get("failure") and not native
                and (not status.get("ended") or status.get("code") == 0)):
            from . import coding
            coding.collect(self.store, job, attempt, self.routes.nodes[attempt["machine"]],
                           ended=bool(status.get("ended")))
        if job.get("scope") == "read-only" and status.get("output_error") and not status.get("failure"):
            # READY can be observed mid-write. Keep observing the same attempt
            # until exit, when an invalid return overrides any earlier output.
            if not status.get("ended"):
                raise Unverified(status["output_error"])
            status["failure"] = "invalid review"
            blocker = status["output_error"]
        if row["job"]["replayable"] and status.get("cgroup") and not status.get("failure"):
            self.pull(row, attempt)
        if status.get("ended") or (proof and status.get("answer") == 42):
            failure = status.get("failure")
            if (not failure and job.get("scope") == "read-only"
                    and not self.store.rows("SELECT 1 FROM output WHERE run=?", run)):
                failure = "missing verified review"
                blocker = "review exited without a verified return file and checksum"
            if not failure and job.get("harness"):
                if not self.store.rows("SELECT 1 FROM forwarded WHERE run=?", run):
                    raise ValueError("recorder admission unverified")
                if not scope.matches(status, run, attempt["mib"], sample):
                    raise ValueError("incomplete confinement evidence")
                if proof and status.get("answer") != 42:
                    failure = "missing proof answer"
            if status.get("ended") and not failure and (status.get("code") != 0 or not status.get("limits")):
                raise ValueError("incomplete completion evidence")
            self.store.finish(attempt, failure=failure, evidence=status, blocker=blocker,
                              draining=not status.get("ended"),
                              result=dict(run=run, checkpoint=self.store.get(row["id"])["checkpoint"],
                                          **({"answer": 42} if proof else {})))

    def observe_active(self, errors, beat):
        # Cache transport failures for this cycle so repeated timeouts on
        # one machine cannot age out the other machines' observations.
        # Keep evidence errors scoped to the individual attempt.
        unreachable, alerts = {}, {}
        for attempt in self.store.active():
            beat()
            machine = attempt["machine"]
            if machine in unreachable:
                errors[attempt["run"]] = unreachable[machine]
                self.store.note(attempt, errors[attempt["run"]])
                continue
            try:
                self.observe(attempt)
            except ERRORS as exc:
                errors[attempt["run"]] = describe("observation", exc)
                if isinstance(exc, Unverified):
                    task = attempt["task"]
                    previous = self.store.get(task)["why"]
                    self.store.note(attempt, errors[attempt["run"]], blocker=str(exc))
                    alerts[task] = dict(blocker=str(exc), fallback="rechecking the original run each cycle")
                    if previous.get("blocker") != str(exc):
                        print(json.dumps(dict(task=task, **alerts[task])), file=sys.stderr, flush=True)
                else:
                    self.store.note(attempt, errors[attempt["run"]])
                if isinstance(exc, (OSError, RuntimeError, subprocess.SubprocessError)):
                    unreachable[machine] = errors[attempt["run"]]
        return alerts

    def cycle(self, progress=None):
        # progress is the supervision heartbeat: beat at phase boundaries
        # so a long cycle never reads as a hung owner.
        beat = progress or (lambda: None)
        errors = {}
        beat()
        alerts = self.observe_active(errors, beat)
        beat()
        samples = self.routes.probe()
        for name, sample in samples.items():
            sample.pop("pressure_shadow", None)
            node = self.routes.nodes.get(name, {})
            if measured := self.load_window.observe(name, node, sample, self.store.clock()):
                sample["pressure_shadow"] = measured
        beat()
        repairs = sync.reconcile(self.store, self.routes, samples)
        updates = currency.maintain(self.routes, samples)
        for item in self.store.queue():
            beat()
            if item["due"] > self.store.clock():
                previous = json.loads(item["why"])
                if previous.get("blocked_since") is not None:
                    alerts[item["id"]] = previous
                continue
            task = item["id"]
            job = self.store.get(task)["job"]
            revision = job.get("revisions", 0)
            try:
                if job.get("order_id"):
                    job = orders.resolve(job, self.routes.config, self.store.clock())
                    job = orders.destinations(job, self.routes.nodes, samples)
                    if self.store.plan(task, job) is False:
                        continue
                    check = getattr(self.routes, "checkout_problem", None)
                    if check and (problem := check(job)):
                        if self.store.park(task, problem, checkout=True, revision=revision):
                            alerts[task] = self.store.get(task)["why"]
                        continue
                if job.get("harness"):
                    check_job(job, self.routes.config)
                self.place(task, samples, errors, beat, job.get("revisions", 0))
            except ERRORS as exc:
                errors[task] = describe("order", exc)
                self.store.park(task, str(exc) if isinstance(exc, ValueError) else type(exc).__name__,
                                revision=revision)
            row = self.store.get(task)
            if row["state"] == "queued" and row["why"].get("blocker"):
                alerts[task] = row["why"]
                previous = json.loads(item["why"])
                if any(previous.get(k) != row["why"].get(k) for k in ("blocker", "rejected")) or task in errors:
                    print(json.dumps(dict(task=task, **row["why"])), file=sys.stderr, flush=True)
        return dict(at=time.time(), samples=samples, repairs=repairs, errors=errors,
                    harness_updates=updates, alerts=alerts)

    def place(self, task, samples, errors, beat, revision):
        skipped = {}
        while True:
            attempt = self.store.reserve(task, self.routes.nodes, samples, skipped, revision=revision)
            if not attempt:
                return
            beat()
            try:
                self.start(attempt)
                return
            except ERRORS as exc:
                detail = describe("start", exc)
                errors[attempt["run"]] = detail
                self.store.note(attempt, detail)
                # An uncertain send is reconciled in place. Only a known pre-send
                # failure can move to another machine in the same cycle.
                if self.store.rows("SELECT 1 FROM effect WHERE task=? AND generation=?",
                                   task, attempt["generation"]):
                    return
                self.store.finish(attempt, failure="preparation", evidence={"error": detail})
                skipped[attempt["machine"]] = (str(exc) if isinstance(exc, Unavailable) else
                                                "preparation failed: " + type(exc).__name__
                                                + " (see private attempt evidence)")
