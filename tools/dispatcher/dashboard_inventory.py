"""Private operator inventory, independent of public dashboard snapshots and task retries."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
import uuid

from . import dashboard_activity, inventory_catalog as catalog, inventory_service, mailbox, mesh

# Local ownership receipts are visible in history only. Never add their
# actions to the inventory-change protocol or the browser's allowed actions.
HISTORY_ACTIONS = (*catalog.ACTIONS, "adopt", "secure")


def _time(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError("invalid inventory timestamp")
    return value


def _result(data):
    if type(data.get("ok")) is not bool or not isinstance(data.get("note"), str):
        raise ValueError("invalid inventory result")
    return dict(ok=data["ok"], note=data["note"][:180])


def _metadata(data, writable):
    result = {}
    for key in ("kind", "name", "harness", "state", "note", "version"):
        if isinstance(data.get(key), str):
            result[key] = data[key][:180]
    catalog.validate(result)
    if writable and data.get("actions"):
        result["actions"] = [a for a in catalog.ACTIONS if a in data["actions"]]
        result["token"] = data["token"]
        for action in result["actions"]:
            inventory_service.validate({k: result[k] for k in ("kind", "name", "harness", "token")}
                                       | {"action": action})
    return result


def _call(network, name, key, body):
    response = network.call(name, dict(target=name, request=key, body=body, project=""))
    if response.get("request") != key or response.get("destination") != name:
        raise ValueError("worker did not confirm request")
    return response


def snapshot(views, writable):
    result = dict(machines={}, unavailable={}, changes=[], demo=views.config is None, writable=writable)
    if views.config is None:
        return result
    network = dashboard_activity.ReadMesh(views.config, views.wait)

    def read(name):
        try:
            reply = _call(network, name, uuid.uuid4().hex, {"action": "inventory"})
            if "inventory_error" in reply:
                return "Enable this dashboard in the worker's inventory_hosts.", []
            raw = reply["inventory"]
            view = dict(os=str(raw["os"])[:32], at=_time(raw["at"]),
                        rows=[_metadata(row, writable) for row in raw["rows"]])
            if raw.get("problem"):
                view["problem"] = str(raw["problem"])[:180]
            changes = []
            for change in raw.get("changes", [])[:50]:
                if change["action"] not in HISTORY_ACTIONS:
                    raise ValueError("unknown inventory action")
                changes.append(dict(_metadata(change, False), machine=name, at=_time(change["at"]),
                                    action=change["action"], ok=_result(change)["ok"]))
            return view, changes
        except (AttributeError, *mesh.ERRORS):
            return "Inventory unavailable. Check the receiver version and connection.", []

    names = sorted(network.workers)
    with ThreadPoolExecutor(max_workers=12) as pool:
        for name, (view, changes) in zip(names, pool.map(read, names)):
            if isinstance(view, str):
                result["unavailable"][name] = view
            else:
                result["machines"][name] = view
                result["changes"].extend(changes)
    result["changes"].sort(key=lambda r: r["at"], reverse=True)
    return result


def apply(views, data):
    if views.config is None or not isinstance(data, dict):
        raise ValueError("expected a live inventory request")
    selection = dict(data)
    name, key = selection.pop("machine", None), selection.pop("request", None)
    network = mesh.Mesh(views.config, views.wait)
    if (not isinstance(name, str) or name not in network.workers or not isinstance(key, str)
            or not mailbox.KEY.fullmatch(key)):
        raise ValueError("expected an enrolled worker and request ID")
    inventory_service.validate(selection)
    response = _call(network, name, key, dict(action="inventory-change", selection=selection))
    if "inventory_error" in response:
        return dict(ok=False, note="Worker declined this change. Refresh the inventory.")
    return _result(response["result"])
