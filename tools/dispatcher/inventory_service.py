"""Worker-side inventory protocol. Browser requests never contain paths or definitions."""
from __future__ import annotations

from pathlib import Path
import re
import time

from . import inventory_catalog as catalog, inventory_discovery, inventory_store, mesh


def validate(operation):
    if not isinstance(operation, dict) or set(operation) != {"kind", "name", "harness", "action", "token"}:
        raise ValueError("expected a single inventory change")
    catalog.validate(operation)
    if (operation["action"] not in catalog.ACTIONS or not isinstance(operation["token"], str)
            or not re.fullmatch("[a-f0-9]{64}", operation["token"])):
        raise ValueError("invalid action or selection")


def read(home, node, sample):
    rows, problem = inventory_discovery.discover(home, node, sample)
    changes = []
    try:
        changes = inventory_store.history(home)
        rows = catalog.overlay(home, node, rows, inventory_store.owners(home))
    except (*mesh.ERRORS, AttributeError):
        problem = "Check the worker's private inventory catalog and local state."
    return dict(os=node["os"], at=time.time(), rows=rows, problem=problem, changes=changes)


def respond(peer, source, key, body, project):
    envelope = dict(request=key, destination=peer.name)
    # Device membership is checked by the receiver. Only this exact read
    # may pass via verify_hosts, including when new operations are added.
    verify = body == {"action": "inventory", "verify": 1} and type(body["verify"]) is int
    readers = peer.config.get("verify_hosts", [])
    allowed = verify and isinstance(readers, list) and source in readers
    if project or not (allowed or source in peer.config.get("inventory_hosts", [])):
        message = ("This worker has not enabled verification for this peer." if verify else
                   "This worker has not enabled inventory for this dashboard.")
        return dict(envelope, inventory_error=message)
    home = Path.home()
    node = peer.config["node"]
    with peer.inventory_lock:
        if body == {"action": "inventory", "pressure": 1}:
            from . import pressure
            return dict(envelope, workloads=pressure.snapshot(peer))
        if verify:
            from . import verify_local
            sample = peer.report.get("samples", {}).get(peer.name, {})
            data = verify_local.inspect(home, peer.config, peer.receiver_revision, sample)
            return dict(envelope, verification=data)
        if body == {"action": "inventory", "reconcile": 1}:
            from . import reconcile
            sample = peer.report.get("samples", {}).get(peer.name, {})
            return dict(envelope, inventory=reconcile.audit(home, node, read(home, node, sample)))
        if body == {"action": "inventory"}:
            sample = peer.report.get("samples", {}).get(peer.name, {})
            return dict(envelope, inventory=read(home, node, sample))
        if set(body) != {"action", "selection"} or body["action"] != "inventory-change":
            return dict(envelope, inventory_error="Invalid inventory request.")
        operation = body["selection"]
        validate(operation)

        def change():
            return catalog.change(home, node, operation, inventory_store.owners(home))

        result = inventory_store.record(home, source, key, operation, change)
        if result["ok"]:
            peer.wake.set()
        return dict(envelope, result=result)
