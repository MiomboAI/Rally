"""Peer roles, real TCP and SQLite with simulated tailnet identity and an inert harness."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO, StringIO
import json
from pathlib import Path
import platform
import socket
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import uuid

from tests.conformance_fixture import deployment, write_meter
from tools.dispatcher import client, mailbox, mesh, packets, peer
from tools.dispatcher.engine import Engine
from tools.dispatcher.store import Store


def key():
    return uuid.uuid4().hex


class PeerIdentity(unittest.TestCase):
    def test_address_refresh_requires_same_identified_worker_before_any_payload(self):
        sender, worker = key(), key()
        ips = [".".join(["100", "64", "0", str(n)]) for n in (1, 2, 3)]
        def state(ip):
            return dict(Self=dict(ID=sender, TailscaleIPs=ips[:1]),
                        Peer={"sample": dict(ID=worker, TailscaleIPs=[ip])})

        for last in ("node-a", "other", "unchanged"):
            network = mesh.Mesh(dict(members={"sender": sender, "node-a": worker}))
            maps = [state(ips[1]), state(ips[1] if last == "unchanged" else ips[2])]
            failure = ConnectionRefusedError(mesh.errno.ECONNREFUSED, "moved")
            with (patch.object(mesh, "tailscale", side_effect=maps),
                  patch.object(mesh, "identity", side_effect=["sender", "node-a", "sender", last]),
                  patch.object(mesh.Mesh, "connect", side_effect=[failure, "connected"]) as connect):
                if last == "node-a":
                    self.assertEqual(network.open_peer("node-a"), "connected")
                    self.assertEqual([c.args[0] for c in connect.call_args_list], ips[1:])
                else:
                    with self.assertRaises((ValueError, ConnectionRefusedError)):
                        network.open_peer("node-a")
                    self.assertEqual(connect.call_count, 1)

    def test_no_reconnect_after_write_or_for_pinned_address(self):
        ip = ".".join(["100", "64", "0", "2"])
        network = mesh.Mesh(dict(members={"sender": key(), "node-a": key()}, workers=["node-a"],
                                 self="sender", addresses={"node-a": ip}))
        network.state = {}
        with (patch.object(mesh, "tailscale", side_effect=AssertionError),
              patch.object(network, "connect") as connect, patch.object(mesh, "write") as write):
            failure = ConnectionRefusedError(mesh.errno.ECONNREFUSED, "moved")
            connect.side_effect = failure
            with self.assertRaises(ConnectionRefusedError):
                network.open_peer("node-a")
            connect.side_effect = None
            write.side_effect = failure
            with self.assertRaises(ConnectionRefusedError):
                network.call("node-a", {})
            self.assertEqual(connect.call_count, 2)
            write.assert_called_once()

    def test_mac_serializes_local_lookups_but_connects_in_parallel(self):
        names = ["sender", "node-a", "node-b", "node-c"]
        hosts = {n: {"ID": key(), "TailscaleIPs": [".".join(["100", "64", "0", str(i)])]}
                 for i, n in enumerate(names, 1)}
        members = {n: h["ID"] for n, h in hosts.items()}
        ip_ids = {h["TailscaleIPs"][0]: h["ID"] for h in hosts.values()}
        network = mesh.Mesh(dict(members=members, workers=names[1:]))
        calls = []
        together = threading.Barrier(3, timeout=3)

        def lookup(*args, deadline=None):
            self.assertIsNone(deadline)
            self.assertTrue(mesh._MAC_LOOKUP.locked())
            calls.append(args)
            if args[0] == "status":
                return dict(Self=hosts["sender"], Peer=hosts)
            return dict(Node=dict(StableID=ip_ids[args[-1]]))

        def connect(ip):
            together.wait()
            return ip

        with patch.object(mesh, "sys", SimpleNamespace(platform="darwin")), \
                patch.object(mesh, "tailscale", side_effect=lookup), \
                patch.object(network, "connect", side_effect=connect) as opening:
            with ThreadPoolExecutor(max_workers=3) as pool:
                self.assertEqual(list(pool.map(network.open_peer, names[1:])),
                                 [hosts[n]["TailscaleIPs"][0] for n in names[1:]])
            self.assertEqual(calls.count(("status", "--json")), 1)
            self.assertCountEqual([c[-1] for c in calls if c[0] == "whois"], list(ip_ids))
            # A successful earlier lookup cannot authorize a changed address.
            ip_ids[hosts["node-a"]["TailscaleIPs"][0]] = members["node-b"]
            with self.assertRaisesRegex(ValueError, "address changed"):
                network.open_peer("node-a")
            self.assertEqual(opening.call_count, 3)
        self.assertFalse(mesh._MAC_LOOKUP.locked())

    def test_busy_mac_lookup_does_not_connect_or_reuse_a_stale_identity(self):
        network = mesh.Mesh(dict(members={"node-a": key()}))
        with patch.object(mesh, "sys", SimpleNamespace(platform="darwin")), \
                patch.object(mesh, "_MAC_LOOKUP") as slot, patch.object(network, "connect") as connect:
            slot.acquire.return_value = False
            row = network.query("node-a", {"body": {"action": "load"}})
            self.assertTrue(row["unreachable"])
            self.assertIn("identity check busy", row["reason"])
            slot.acquire.assert_called_once_with(timeout=8)
            slot.release.assert_not_called()
            connect.assert_not_called()

    def test_incoming_mac_burst_shares_the_queue_and_lookup_deadline(self):
        for wait, budget in ((0, 20), (9.5, 18.5), (19, 9)):
            with (self.subTest(wait=wait), patch.object(mesh, "sys", SimpleNamespace(platform="darwin")),
                  patch.object(mesh, "time") as clock, patch.object(mesh, "_MAC_LOOKUP") as slot,
                  patch.object(mesh.subprocess, "run", return_value=SimpleNamespace(
                      stdout=json.dumps(dict(Node=dict(StableID="device"))))) as run):
                clock.monotonic.side_effect = [100, 100 + wait]
                accept = Mock(return_value={"version": 1})
                server = SimpleNamespace(members={"sender": "device"}, accept_order=accept)
                handler = SimpleNamespace(server=server, client_address=("peer", 1),
                                          rfile=BytesIO(b'{"body":{"action":"inbox"}}\n'), wfile=BytesIO())
                mesh.Handler.handle(handler)
                slot.acquire.assert_called_once_with(timeout=20)
                slot.release.assert_called_once_with()
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], ["tailscale", "whois", "--json", "peer"])
                self.assertEqual(run.call_args.kwargs["timeout"], budget)
                accept.assert_called_once_with("sender", {"body": {"action": "inbox"}})
                self.assertEqual(json.loads(handler.wfile.getvalue()), {"version": 1})

    def test_receiver_checks_identity_before_reading_and_releases_the_slot_before_io(self):
        for system, seconds in (("linux", 5), ("darwin", 20)):
            with (self.subTest(system=system), patch.object(mesh, "sys", SimpleNamespace(platform=system)),
                  patch.object(mesh.subprocess, "run", return_value=SimpleNamespace(
                      stdout=json.dumps(dict(Node=dict(StableID="device"))))) as run):
                def incoming(limit):
                    run.assert_called_once()
                    self.assertFalse(mesh._MAC_LOOKUP.locked())
                    return b'{"body":{"action":"list"}}\n'

                server = SimpleNamespace(members={"sender": "device"}, accept_order=Mock(return_value={}))
                handler = SimpleNamespace(server=server, client_address=("peer", 1),
                                          rfile=Mock(), wfile=BytesIO())
                handler.rfile.readline.side_effect = incoming
                mesh.Handler.handle(handler)
                server.accept_order.assert_called_once_with("sender", {"body": {"action": "list"}})
                self.assertEqual(run.call_args.kwargs["timeout"], seconds)

    def test_incoming_mac_busy_expired_or_changed_identity_never_reads_the_order(self):
        for acquired, wait, probes in ((False, 20, 0), (True, 28, 0), (True, 12, 1)):
            with (self.subTest(wait=wait), patch.object(mesh, "sys", SimpleNamespace(platform="darwin")),
                  patch.object(mesh, "time") as clock, patch.object(mesh, "_MAC_LOOKUP") as slot,
                  patch.object(mesh.subprocess, "run", return_value=SimpleNamespace(
                      stdout=json.dumps(dict(Node=dict(StableID="other"))))) as run):
                clock.monotonic.side_effect = [100, 100 + wait]
                slot.acquire.return_value = acquired
                server = SimpleNamespace(members={"sender": "device"}, accept_order=Mock())
                handler = SimpleNamespace(server=server, client_address=("peer", 1),
                                          rfile=Mock(), wfile=BytesIO())
                mesh.Handler.handle(handler)
                self.assertTrue(json.loads(handler.wfile.getvalue())["pending"])
                self.assertEqual(run.call_count, probes)
                self.assertEqual(slot.release.call_count, int(acquired))
                handler.rfile.readline.assert_not_called()
                server.accept_order.assert_not_called()

    def test_cold_cli_budget_only_for_mac_identity_commands(self):
        for system, op, seconds in (("darwin", "status", 20), ("darwin", "whois", 20),
                                    ("darwin", "serve", 5), ("linux", "status", 5)):
            with self.subTest(system=system, op=op), patch.object(mesh, "sys", SimpleNamespace(platform=system)), \
                    patch.object(mesh.subprocess, "run", return_value=SimpleNamespace(stdout="{}")) as run:
                self.assertEqual(mesh.tailscale(op, "--json"), {})
                self.assertEqual(run.call_args.kwargs["timeout"], seconds)
                self.assertTrue(run.call_args.kwargs["check"])

    def test_stable_id_with_and_without_self_only_authorization_field(self):
        roster = {"laptop-a": "fixture"}
        node = dict(StableID="fixture")
        with patch.object(mesh, "tailscale", return_value=dict(Node=node)):
            self.assertEqual(mesh.identity("example", roster), "laptop-a")
            node.update(MachineAuthorized=True)
            self.assertEqual(mesh.identity("example", roster), "laptop-a")
            with self.assertRaises(ValueError):
                mesh.identity("example", {"node-b": "other"})
            node.update(MachineAuthorized=False)
            with self.assertRaises(ValueError):
                mesh.identity("example", roster)
            node.update(MachineAuthorized=True, Expired=True)
            with self.assertRaises(ValueError):
                mesh.identity("example", roster)

    def test_membership_and_worker_capability_are_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            members = {"laptop-a": key(), "node-a": key()}
            path.write_text(json.dumps(dict(members=members)))
            self.assertEqual(mesh.Mesh(mesh.registry(path)).workers, set(members))
            for workers in ([], ["node-a"]):
                path.write_text(json.dumps(dict(members=members, workers=workers)))
                network = mesh.Mesh(mesh.registry(path))
                self.assertEqual(network.members, members)
                self.assertEqual(network.workers, set(workers))
            for invalid in ("node-a", ["unknown"], ["node-a", "node-a"], [False]):
                path.write_text(json.dumps(dict(members=members, workers=invalid)))
                with self.assertRaisesRegex(ValueError, "workers"):
                    mesh.registry(path)

    def test_initiator_only_outbox_never_opens_a_listener_or_worker_store(self):
        cfg = dict(members={"laptop-a": key(), "node-a": key()}, workers=["node-a"])
        with tempfile.TemporaryDirectory() as tmp, patch.object(peer, "deliver") as deliver, \
                patch.object(peer.os, "umask"), patch.object(mesh, "Listener") as listener, \
                patch.object(peer, "LocalRoutes") as routes:
            root = Path(tmp).resolve()
            peer.serve(cfg, root)
            deliver.assert_called_once_with(cfg)
            listener.assert_not_called()
            routes.assert_not_called()
            self.assertFalse((root / "peer.sqlite").exists())
            network = mesh.Mesh(cfg)
            network.name = "laptop-a"
            with self.assertRaisesRegex(ValueError, "initiator-only"):
                network.listen(None)
            with patch.object(mesh, "Mesh", return_value=network):
                with self.assertRaisesRegex(ValueError, "initiator-only"):
                    peer.serve(dict(cfg, node={"role": "worker"}), root)

    def test_receiver_rechecks_roster_after_taking_lock(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(peer.os, "umask"), \
                patch.object(peer, "deliver") as deliver:
            root = Path(tmp).resolve()
            path = root / "config.json"
            config = dict(members={"laptop-a": key()}, workers=[])
            path.write_text(json.dumps(dict(config, interval=30)))
            with self.assertRaisesRegex(ValueError, "Roster changed"):
                peer.serve(config, root, config_path=path)
            deliver.assert_not_called()
            self.assertFalse((root / "peer.sqlite").exists())


class ProxyInitiator(unittest.TestCase):
    def test_self_named_initiator_calls_through_connect_proxy(self):
        cfg = dict(members={"desk-a": key(), "node-a": key()}, workers=["node-a"],
                   self="desk-a", addresses={"node-a": ".".join(["100","64","0","9"])},
                   connect_proxy="localhost:9")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps(cfg))
            network = mesh.Mesh(mesh.registry(path))
            self.assertEqual(network.name, "desk-a")
            seen = {}

            class FakeSock:
                def __enter__(self): return self
                def __exit__(self, *a): pass
                def sendall(self, data): seen["connect"] = data
                def recv(self, n): return b"HTTP/1.1 200 OK\r\n\r\n"
                def makefile(self, mode):
                    import io
                    class Stream(io.BytesIO):
                        def write(self, data): seen["sent"] = data; return len(data)
                        def flush(self): pass
                        def readline(self, n=-1): return b'{"ok": true}\n'
                    return Stream()
            with patch.object(mesh.socket, "create_connection", return_value=FakeSock()) as conn, \
                    patch.object(mesh, "tailscale", side_effect=AssertionError("no daemon")):
                self.assertEqual(network.call("node-a", {"body": {"action": "load"}}), {"ok": True})
            conn.assert_called_once_with(("localhost", 9), network.timeout)
            self.assertIn(b"CONNECT " + ".".join(["100","64","0","9"]).encode() + b":47128", seen["connect"])
            for bad in (dict(cfg, self="node-a"), dict(cfg, addresses={"node-a": ".".join(["10","0","0","1"])}),
                        dict(cfg, connect_proxy="noport")):
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    mesh.Mesh(mesh.registry(path)).name if bad.get("self") == "node-a" else mesh.registry(path)


class PeerOrders(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "sender"
        self.home.mkdir()
        cfg, samples = deployment(self.root)
        write_meter(cfg, slots=6)
        self.harness = cfg["jobs"]["sample"]["harness"]
        self.nodes = ["node-a", "node-b", "node-c"]
        self.members = {name: key() for name in [*self.nodes, "laptop-a"]}
        self.config = dict(node=cfg["nodes"]["node-a"], members=self.members, workers=self.nodes,
                           pool_cache=cfg["pool_cache"], release_cache=cfg["release_cache"])
        self.sample = samples["node-a"]
        self.sample["pools"] = {"pool-a": self.sample["pool"]}
        self.workers = {}
        self.addresses = {}
        for name in self.nodes:
            root = self.root / name
            root.mkdir()
            destination = peer.Destination(self.config, name, root, routes=object())
            destination.report = dict(samples={name: dict(self.sample, worker=name)})
            self.workers[name] = destination
            listener = self.enterContext(mesh.Listener(("localhost", 0), mesh.Handler))
            listener.members = self.members
            listener.accept_order = destination.accept
            self.addresses[name] = listener.server_address
            threading.Thread(target=listener.serve_forever, args=(0.02,), daemon=True).start()
            self.addCleanup(listener.shutdown)
        self.network = mesh.Mesh(self.config, timeout=1)
        self.network.name = "laptop-a"
        self.network.local = socket.gethostbyname("localhost")
        self.network.addresses = {self.members[n]: n for n in self.nodes}
        self.source = "laptop-a"
        self.enterContext(patch.object(mesh, "address", side_effect=lambda name: name))
        self.enterContext(patch.object(mesh, "identity", side_effect=lambda ip, members, **kwargs:
                                      ip if ip in self.nodes else self.source))
        connect = socket.create_connection
        self.enterContext(patch.object(socket, "create_connection", side_effect=lambda addr, *a, **kw:
                                      connect(self.addresses[addr[0]], *a, **kw)))
        self.body = dict(action="submit", project="sample", task="private assignment", target="node-a",
                         scope="read-only", model="sample", harness=self.harness, fast=True, persistent=True)

    def query(self, action, **kwargs):
        return client.send(self.network, self.home, key(), dict(action=action, **kwargs))

    def test_initiator_only_peer_sends_and_observes_without_being_polled(self):
        with patch.object(self.network, "call", wraps=self.network.call) as calls:
            report = self.query("load")
            self.assertEqual(report["machines"]["laptop-a"]["role"], "initiator-only")
            self.assertNotIn("laptop-a", report["unavailable"])
            self.assertNotIn("slots", report["machines"]["laptop-a"])
            order = dict(self.body)
            del order["target"]
            with patch.object(peer, "repository", return_value=Path("sample")):
                reply = client.send(self.network, self.home, key(), order)
            self.assertIn(reply["destination"], self.nodes)
            self.assertEqual(self.query("status", task=reply["id"])["task"]["source"], "laptop-a")
            self.assertEqual(self.query("list")["tasks"][0]["id"], reply["id"])
            self.assertEqual({call.args[0] for call in calls.call_args_list}, set(self.nodes))

    def test_unknown_target_is_never_saved_for_future_execution(self):
        with patch.object(self.network, "call", side_effect=AssertionError("unexpected connection")):
            reply = client.send(self.network, self.home, key(), dict(self.body, target="typo"))
        self.assertIn("absent from the fleet roster", reply["error"])
        self.assertFalse(client.pending(self.home))

    def test_load_reports_configured_native_admission_limit(self):
        self.config["node"].update(os="Darwin", slots=8, native=dict(mode="existing-user", worker_uid=501))
        self.assertEqual(self.query("load")["machines"]["node-a"]["slots"], 8)
        self.assertFalse(self.query("load")["machines"]["node-a"]["terminal_stream"])
        self.config["terminal_hosts"] = [self.source]
        self.assertTrue(self.query("load")["machines"]["node-a"]["terminal_stream"])

    def test_initiator_only_target_fails_immediately_and_never_enters_outbox(self):
        with patch.object(self.network, "call", side_effect=AssertionError("unexpected connection")):
            reply = client.send(self.network, self.home, key(), dict(self.body, target="laptop-a"))
        self.assertIn("initiator-only", reply["error"])
        self.assertEqual(reply["workers"], self.nodes)
        self.assertFalse(client.pending(self.home))

    def test_reclassified_destination_retains_old_receipts_without_duplicate_delivery(self):
        done, pending = key(), key()
        receipt = client.send(self.network, self.home, done, self.body)
        with patch.object(self.network, "call", side_effect=OSError("lost reply")):
            self.assertTrue(client.send(self.network, self.home, pending, self.body)["pending"])
        self.network.workers = frozenset(self.nodes[1:])
        with patch.object(self.network, "call", side_effect=AssertionError("unexpected connection")):
            self.assertEqual(client.send(self.network, self.home, done, None), receipt)
            self.assertIn("initiator-only", client.send(self.network, self.home, pending, None)["blocker"])

    def test_three_independent_targets_and_fleet_queries(self):
        with ThreadPoolExecutor() as pool:
            replies = list(pool.map(lambda n: client.send(self.network, self.home, key(),
                                                         dict(self.body, target=n)), self.nodes))
        self.assertEqual(len({r["id"] for r in replies}), 3)
        self.assertEqual([r["destination"] for r in replies], self.nodes)
        self.source = "node-c"
        tasks = self.query("list")["tasks"]
        self.assertEqual({t["target"] for t in tasks}, set(self.nodes))
        self.assertNotIn("private assignment", json.dumps(tasks))
        for receipt in replies:
            task = self.query("status", task=receipt["id"])["task"]
            self.assertEqual(task["source"], "laptop-a")
            self.assertEqual(task["target"], receipt["destination"])
            self.assertEqual(task["effort"], "ultra")
            self.assertTrue(task["fast"] and task["persistent"])
        reports = self.query("load")["machines"]
        self.assertTrue(all(reports[n]["state"] == "busy" for n in self.nodes))
        self.network.addresses.pop(self.members["node-c"])
        offline = self.query("load")["machines"]["node-c"]
        self.assertEqual(offline["state"], "offline")
        self.assertEqual(offline["last_known"], reports["node-c"])
        self.assertIn("node-c", self.query("list")["unavailable"])

    def test_offline_retry_and_lost_receipt_recover_identical_swarm(self):
        request = key()
        directory = self.root / "inputs"
        directory.mkdir()
        (directory / "brief").write_bytes(b"sample")
        (directory / "READY").write_text(packets.digest(b"sample") + "  brief\n")
        digest = packets.stage(self.home, request, directory)
        body = dict(self.body, input_digest=digest, agents=6)
        original = self.network.call
        attempts = []

        def lost(name, message):
            self.assertEqual(name, "node-a")
            attempts.append(original(name, message))
            raise TimeoutError("receipt lost")

        with patch.object(self.network, "call", side_effect=lost):
            reply = client.send(self.network, self.home, request, body)
            self.assertTrue(reply["pending"])
            self.assertEqual(client.pending(self.home), [request])
        receipt = client.send(self.network, self.home, request, None)
        self.assertEqual([receipt, receipt], attempts)
        self.assertEqual(len(set(receipt["ids"])), 6)
        self.assertEqual(client.pending(self.home), [])
        self.assertEqual(len(self.query("list")["tasks"]), 6)
        path = self.workers["node-a"].root / "inputs" / digest
        self.assertEqual(json.loads(path.read_bytes()), json.loads(packets.capture(directory)))
        with self.assertRaisesRegex(ValueError, "different arguments"):
            client.send(self.network, self.home, request, dict(body, task="different"))

    def test_outbox_is_durable_when_the_mesh_is_down_and_pins_device(self):
        request = key()
        network = mesh.Mesh(self.config)
        with patch.object(mesh, "tailscale", side_effect=OSError("mesh offline")):
            response = client.send(network, self.home, request, self.body)
        self.assertEqual(response["blocker"], "mesh offline")
        self.assertEqual(client.pending(self.home), [request])
        old = self.members["node-a"]
        self.members["node-a"] = key()
        held = client.send(self.network, self.home, request, None)
        self.assertIn("identity changed", held["blocker"])
        self.members["node-a"] = old
        self.assertIn("id", client.send(self.network, self.home, request, None))

    def test_parallel_duplicate_send_and_full_pagination(self):
        msg = dict(body=dict(self.body, agents=44), target="node-a", request=key())
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: self.network.call("node-a", msg), range(4)))
        self.assertTrue(all(row.get("ids") == results[0]["ids"] for row in results))
        self.assertEqual(len(self.query("list")["tasks"]), 44)

    def test_load_reports_the_worker_launcher_pin_without_paths(self):
        node = self.config["node"]
        self.assertIsNone(self.query("load")["machines"]["node-a"].get("launcher_revision"))
        revision = "a" * 40
        node["launcher"] = str(self.root / ".local/share/rally-tools/releases" / revision / "rally-run")
        row = self.query("load")["machines"]["node-a"]
        self.assertEqual(row["launcher_revision"], revision)
        self.assertNotIn(str(self.root), json.dumps(row))

    def test_receiver_revision_is_frozen_at_start_and_a_different_launcher_warns(self):
        root = self.root / "restart"
        root.mkdir()
        launcher, receiver = "a" * 40, "b" * 40
        self.config["node"]["launcher"] = str(root / ".local/share/rally-tools/releases" / launcher / "rally-run")
        with patch.object(peer.setup_cli, "version", return_value=receiver), \
                patch.object(peer.sys, "stderr", new_callable=StringIO) as log:
            dest = peer.Destination(self.config, "node-a", root, routes=object())
        self.assertIn(launcher, log.getvalue())
        self.assertIn(receiver, log.getvalue())
        self.assertNotIn(str(root), log.getvalue())
        with patch.object(peer.setup_cli, "version", side_effect=AssertionError("re-read checkout")):
            row = dest.accept(self.source, dict(target="node-a", body=dict(action="load"), request=key()))
        self.assertEqual((row["launcher_revision"], row["receiver_revision"]), (launcher, receiver))

    def test_default_never_selects_older_model_to_escape_capacity(self):
        sample = self.workers["node-b"].report["samples"]["node-b"]
        sample["unavailable_pools"] = [dict(harness=self.harness, model="sample-2", reason="exhausted")]
        for n in self.nodes:
            self.workers[n].report["samples"][n]["pools"]["pool-a"]["model"] = "sample-1"
        with patch.object(peer, "repository", return_value=Path("sample")):
            receipt = self.query("submit", project="sample", task="choose automatically")
        self.assertEqual(receipt["model"], "sample-2")
        self.assertEqual(receipt["destination"], "node-b")

    def test_best_model_hint_cannot_downgrade_a_newer_peer_in_the_same_family(self):
        reports = self.query("load")["machines"]
        for name, model in zip(self.nodes, ("other-4", "sample-1.9", "sample-1.10")):
            reports[name]["pools"] = [dict(harness=self.harness, model=model, free=int(name != "node-c"))]
        reports["node-b"]["best_models"] = {self.harness: "sample-1.9"}
        chosen = client.placement(reports, dict(harness=self.harness))
        self.assertEqual(chosen["model"], "sample-1.10")
        explicit = client.placement(reports, dict(harness=self.harness, model="sample-1.9"))
        self.assertEqual(explicit["model"], "sample-1.9")
        reports["node-a"]["best_models"] = {self.harness: "other-4"}
        with self.assertRaisesRegex(ValueError, "across families"):
            client.placement(reports, dict(harness=self.harness))

    def test_automatic_placement_prefers_a_ready_checkout_and_pin_is_absolute(self):
        reports = self.query("load")["machines"]
        reports["node-a"]["project_available"] = False
        reports["node-b"]["spare_mib"] = 0
        order = dict(self.body)
        del order["target"]
        self.assertEqual(client.placement(reports, order)["target"], "node-c")
        self.workers["node-a"].report["samples"]["node-a"]["sessions"] = ["one", "two"]
        with patch.object(self.network, "gather", side_effect=AssertionError("unexpected fleet call")):
            reply = client.send(self.network, self.home, key(), self.body)
        self.assertEqual(reply["destination"], "node-a")
        self.assertIn("session limit", reply["blocker"])
        self.assertIn("fallback", reply)

    def test_full_compatible_worker_beats_incompatible_idle_peers(self):
        reports = self.query("load")["machines"]
        order = dict(self.body, heavy=True, mib=1024)
        del order["target"]
        full = dict(reports["node-a"], state="full", occupied=reports["node-a"]["slots"])
        for change in (dict(project_available=False), dict(os="Darwin"), dict(deny=["coding"]),
                       dict(light_only=True), dict(max_mib=512), dict(pools=[])):
            with self.subTest(change=change):
                bad = dict(reports["node-b"], **change)
                result = client.placement({"node-a":full, "node-b":bad}, order)
                self.assertEqual(result["target"], "node-a")
                with self.assertRaisesRegex(ValueError, "no compatible worker"):
                    client.placement({"node-b":bad}, order)

    def test_worker_defaults_inform_placement_commit_and_status_without_sharing_policy_or_prompt(self):
        for name, worker in self.workers.items():
            node = dict(self.config["node"], max_mib=4096 if name == "node-b" else 2048)
            policy = dict(projects={"sample": 3072, "sample-private": 512})
            worker.config = dict(worker.config, memory_mib=policy, node=node)
            worker.intake_config = dict(worker.intake_config, memory_mib=policy)
        order = dict(self.body, kind="build", heavy=True, agents=2)
        del order["target"]
        with patch.object(peer, "repository", return_value=Path("sample")), \
                patch.object(self.network, "gather", wraps=self.network.gather) as gather:
            reply = client.send(self.network, self.home, key(), order)
        query = gather.call_args.args[0]["body"]
        self.assertEqual(query, dict(action="load", placement=True, kind="build", heavy=True, project="sample"))
        self.assertEqual((reply["destination"], reply["mib"]), ("node-b", 3072))
        self.assertEqual([row["mib"] for row in self.query("list")["tasks"]], [3072, 3072])
        self.assertEqual(self.query("status", task=reply["id"])["task"]["mib"], 3072)
        load = self.query("load")
        self.assertNotIn("sample-private", json.dumps(load))
        self.assertNotIn("order_mib", load["machines"]["node-b"])
        explicit = client.send(self.network, self.home, key(), dict(self.body, mib=1024))
        self.assertEqual((explicit["destination"], explicit["mib"]), ("node-a", 1024))

    def test_implicit_minimum_over_limit_is_visible_and_older_receivers_get_explicit_limit(self):
        self.network.config["memory_floor_mib"] = dict(kinds={"compile": 12288})
        order = dict(self.body, kind="compile")
        automatic = dict(order)
        del automatic["target"]
        with patch.object(peer, "repository", return_value=Path("sample")):
            pending = client.send(self.network, self.home, key(), automatic)
            self.assertTrue(pending["pending"])
            self.assertIn("12288 MiB exceeds worker limit of 2048 MiB", pending["blocker"])
            with patch.object(self.network, "gather", side_effect=AssertionError("unexpected fleet call")):
                receipt = client.send(self.network, self.home, key(), order)
        self.assertEqual(receipt["mib"], 12288)
        self.assertIn("12288 MiB exceeds worker limit of 2048 MiB", receipt["blocker"])
        self.assertEqual(receipt["state"], "queued")
        self.assertIn("id", receipt)
        legacy = dict(self.query("load")["machines"]["node-a"], max_mib=32768, default_mib=4096)
        self.assertEqual(client.placement({"node-a": legacy}, automatic, floor_mib=12288)["mib"], 12288)
        legacy["default_mib"] = 16384
        with patch.object(self.network, "query", return_value=legacy), \
                patch.object(self.network, "call", wraps=self.network.call) as send:
            result = client.send(self.network, self.home, key(), order)
        self.assertEqual(send.call_args.args[1]["body"], dict(order, mib=16384))
        self.assertEqual(result["mib"], 16384)

    def test_matching_floor_keeps_higher_worker_policy_and_other_pinned_orders_stay_one_hop(self):
        self.network.config["memory_floor_mib"] = dict(kinds={"compile": 1536})
        policy = dict(projects={"sample": 2048})
        for worker in self.workers.values():
            worker.config["memory_mib"] = worker.intake_config["memory_mib"] = policy
        order = dict(self.body, kind="compile")
        automatic = dict(order)
        del automatic["target"]
        with patch.object(peer, "repository", return_value=Path("sample")):
            self.assertEqual(client.send(self.network, self.home, key(), automatic)["mib"], 2048)
            self.assertEqual(client.send(self.network, self.home, key(), order)["mib"], 2048)
        with patch.object(self.network, "call", wraps=self.network.call) as send:
            for request, expected in ((self.body, 2048), (dict(order, mib=512), 512)):
                reply = client.send(self.network, self.home, key(), request)
                self.assertEqual(reply["mib"], expected)
                self.assertEqual(send.call_count, 1)
                self.assertEqual(send.call_args.args[1]["body"], request)
                send.reset_mock()

    def test_pinned_order_needs_only_roster_and_delivery_when_client_has_no_config(self):
        client_only = SimpleNamespace(members=self.network.members, workers=self.network.workers, call=self.network.call)
        result = client.send(client_only, self.home, key(), dict(self.body, kind="compile"))
        self.assertEqual((result["destination"], result["mib"]), ("node-a", 1024))

    def test_invalid_memory_policy_is_visible_and_an_explicit_budget_still_works(self):
        for worker in self.workers.values():
            policy = dict(projects={"sample": False})
            worker.config["memory_mib"] = worker.intake_config["memory_mib"] = policy
        order = dict(self.body)
        del order["target"]
        with patch.object(peer, "repository", return_value=Path("sample")):
            pending = client.send(self.network, self.home, key(), order)
        self.assertTrue(pending["pending"])
        self.assertIn("invalid memory_mib.projects", pending["blocker"])
        explicit = client.send(self.network, self.home, key(), dict(self.body, kind="compile", mib=1024))
        self.assertEqual(explicit["mib"], 1024)

    def test_unreachable_memory_hint_retries_only_original_destination(self):
        request = key()
        self.network.config["memory_floor_mib"] = dict(kinds={"compile": 12288})
        order = dict(self.body, kind="compile")
        with patch.object(self.network, "gather", side_effect=AssertionError("unexpected fleet call")), \
                patch.object(self.network, "query", return_value=dict(unreachable=True, reason="offline")):
            pending = client.send(self.network, self.home, request, order)
            self.assertEqual((pending["target"], pending["blocker"]), ("node-a", "offline"))
            self.assertTrue(pending["pending"])
        with mailbox.directory(self.home) as fd:
            self.assertEqual(mailbox.read(fd, request + ".intent", mailbox.MAX_REQUEST)["order"], order)
            for suffix in (".order", ".route"):
                with self.assertRaises(FileNotFoundError):
                    mailbox.read(fd, request + suffix, mailbox.MAX_REQUEST)
        self.assertEqual(client.pending(self.home), [request])
        for action in ("status", "result"):
            hint = self.query(action, task=request)
            self.assertIn("local request ID", hint["error"])
            self.assertIn("rally receipt " + request, hint["fallback"])
        self.assertFalse(self.query("list")["tasks"])
        self.network.config.pop("memory_floor_mib")
        with patch.dict(self.network.members, {"node-a": key()}), \
                patch.object(self.network, "call", side_effect=AssertionError("identity changed")):
            blocked = client.send(self.network, self.home, request, order)
            self.assertIn("identity changed", blocked["blocker"])
        retry = client.send(self.network, self.home, request, None)
        self.assertEqual((retry["destination"], retry["mib"]), ("node-a", 12288))
        with mailbox.directory(self.home) as fd:
            self.assertEqual(mailbox.read(fd, request + ".order", mailbox.MAX_REQUEST), order)
            route = mailbox.read(fd, request + ".route", mailbox.MAX_REQUEST)
            self.assertEqual(route["order"], dict(order, mib=12288))
        self.assertEqual(client.pending(self.home), [])
        self.assertIn("rally receipt " + request, self.query("status", task=request)["fallback"])
        self.assertNotIn("fallback", self.query("status", task=key()))
        self.assertEqual(client.send(self.network, self.home, request, order), retry)
        with self.assertRaisesRegex(ValueError, "different arguments"):
            client.send(self.network, self.home, request, dict(order, mib=2048))

    def test_previous_plain_and_wrapped_orders_are_recoverable(self):
        for saved, limit in ((self.body, 1024), (dict(order=self.body, floor_mib=1536,
                                                   device=self.members["node-a"]), 1536)):
            request = key()
            with mailbox.directory(self.home, create=True) as fd:
                mailbox.publish(fd, request + ".order", saved, mailbox.MAX_REQUEST)
            reply = client.send(self.network, self.home, request, None)
            self.assertEqual(reply["mib"], limit)
            self.assertEqual(client.send(self.network, self.home, request, self.body), reply)

    def test_recovery_after_route_commit_before_legacy_order_publication(self):
        request = key()
        self.network.config["memory_floor_mib"] = dict(projects={"sample": 1536})
        publish = mailbox.publish

        def interrupt(fd, name, value, limit):
            if name == request + ".order":
                route = mailbox.read(fd, request + ".route", mailbox.MAX_REQUEST)
                self.assertEqual(route["order"], dict(self.body, mib=1536))
                raise OSError("simulated interruption")
            publish(fd, name, value, limit)

        with patch.object(mailbox, "publish", side_effect=interrupt), self.assertRaisesRegex(OSError, "interruption"):
            client.send(self.network, self.home, request, self.body)
        self.assertFalse(self.query("list")["tasks"])
        self.assertEqual(client.pending(self.home), [request])
        self.network.config.pop("memory_floor_mib")
        with patch.object(self.network, "query", side_effect=AssertionError("already pinned")):
            result = client.send(self.network, self.home, request, None)
        self.assertEqual(result["mib"], 1536)
        self.assertFalse(client.pending(self.home))

    def test_parallel_submitters_with_different_defaults_share_one_intent_route_and_receipt(self):
        request = key()
        configured = SimpleNamespace(config=dict(memory_floor_mib=dict(projects={"sample": 2048})),
                                     members=self.network.members, workers=self.network.workers,
                                     query=self.network.query, call=self.network.call)
        with ThreadPoolExecutor(max_workers=4) as pool:
            clients = [configured, self.network] * 2
            replies = list(pool.map(lambda net: client.send(net, self.home, request, self.body), clients))
        self.assertTrue(all(reply == replies[0] for reply in replies))
        self.assertIn(replies[0]["mib"], (1024, 2048))
        self.assertEqual(len(self.query("list")["tasks"]), 1)
        self.assertFalse(client.pending(self.home))

    def test_zero_share_only_blocks_automatic_placement_until_a_share_is_available(self):
        for name in self.nodes:
            pool = self.workers[name].report["samples"][name]["pools"]["pool-a"]
            pool.update(worker_share=0, provider_slots=1, free=0)
        request = key()
        order = dict(self.body)
        del order["target"]
        with patch.object(peer, "repository", return_value=Path("sample")):
            result = client.send(self.network, self.home, request, order)
            self.assertTrue(result["pending"])
            self.assertIn("worker share is zero", result["blocker"])
            self.assertFalse(self.query("list")["tasks"])
            pinned = client.send(self.network, self.home, key(), self.body)
            self.assertIn("id", pinned)
            self.assertIn("worker share is zero", pinned["blocker"])
            pool.update(worker_share=1, free=1)
            self.assertIn("id", client.send(self.network, self.home, request, None))

    def test_no_compatible_placement_preserves_key_without_pinning(self):
        order = dict(self.body)
        del order["target"]
        request = key()
        with patch.object(peer, "repository", side_effect=ValueError("missing")):
            result = client.send(self.network, self.home, request, order)
            self.assertTrue(result["pending"])
            self.assertIn("project checkout unavailable", result["blocker"])
        with patch.object(peer, "repository", return_value=Path("sample")):
            retry = client.send(self.network, self.home, request, None)
            self.assertIn("id", retry)
            self.assertEqual(client.send(self.network, self.home, request, None), retry)
        self.assertEqual(len(self.query("list")["tasks"]), 1)

    def test_identity_is_not_a_caller_field_and_target_is_bound(self):
        dest = self.workers["node-a"]
        message = dict(request=key(), body=self.body, target="node-a", source="node-c")
        self.assertIn("error", dest.accept("unknown", message))
        self.assertIn("error", dest.accept("node-b", dict(message, target="node-b")))
        receipt = dest.accept("node-b", message)
        self.assertEqual(self.query("status", task=receipt["id"])["task"]["source"], "node-b")

    def test_local_route_records_and_checks_before_single_launch(self):
        release = self.root / ".local/share/rally-tools/releases" / ("a" * 40)
        (release / "tools/dispatcher").mkdir(parents=True)
        (release / "tools/dispatcher/worker.py").touch()
        launcher = release / "tools/rally_run.py"
        launcher.touch(mode=0o700)
        (release / "rally-run").symlink_to("tools/rally_run.py")
        self.config["node"].update(launcher=str(release / "rally-run"), os=platform.system())
        receipt = client.send(self.network, self.home, key(), self.body)
        dest = self.workers["node-a"]
        routes = peer.LocalRoutes(self.config, dest.root, dest.name)
        with patch.object(peer.wire, "invoke", side_effect=RuntimeError("local nonzero exit")):
            with self.assertRaisesRegex(ValueError, "this attempt"):
                routes.request(dest.name, "status", dict(run=key()))
            with self.assertRaises(RuntimeError):
                routes.request(dest.name, "probe")
        store = Store(dest.db)
        self.addCleanup(store.db.close)
        calls = []

        def invoke(argv, **kwargs):
            if argv[0] == routes.nodes[dest.name]["launcher"]:
                self.assertEqual(len(store.rows("SELECT * FROM forwarded")), 1)
                calls.append(argv)
                return b""
            op, args = argv[-2], json.loads(argv[-1])
            if op == "probe":
                return json.dumps(dict(self.sample, worker=platform.node()))
            if op == "verify-workspace":
                return json.dumps(dict(args, verified=True))
            if op == "prepare":
                return json.dumps(dict(prepared=args["run"]))
            self.fail(op)

        with patch.object(peer.wire, "invoke", side_effect=invoke), \
                patch.object(peer, "repository", return_value=Path("sample")):
            result = Engine(store, routes, dest.root).cycle()
        self.assertFalse(result["errors"])
        self.assertEqual(store.get(receipt["id"])["state"], "running")
        self.assertEqual(len(calls), 1)
        self.assertIn("service_tier=fast", calls[0])
        self.assertIn("model_reasoning_effort=ultra", calls[0])
        self.assertIn("history.persistence=save-all", calls[0])
