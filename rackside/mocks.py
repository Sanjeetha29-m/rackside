"""Mock enterprise systems: CMDB, array health, switch ports, PSUs, change
policy, ticketing and RMA. All data is synthetic.

Every write takes an idempotency key: repeating a call with the same key
returns the original record instead of creating a second one.
"""
from __future__ import annotations

import copy
import datetime as dt
from typing import Any

SCENARIOS = {
    "clean": "Failed drive, no freeze, no open RMA",
    "freeze": "Failed drive during an active production change freeze (needs L2 approval)",
    "rebuild": "Array is already rebuilding into a hot spare (pull must be refused)",
    "duplicate": "An RMA is already open for this drive",
    "ambiguous": "Two enclosures in the rack have a slot 7",
    "healthy_slot": "The named slot holds a healthy drive (pull must be refused)",
    "readback_mismatch": "The RMA system stores a different part number than requested",
}


def _base_state() -> dict[str, Any]:
    assets = {}

    def add(asset_id, **kw):
        assets[asset_id] = {"asset_id": asset_id, "site": "CHN-1", "hall": "H2", **kw}

    # Storage array PRD-02 in rack B-16, enclosure 1 (24 slots)
    for s in range(1, 25):
        add(f"DRV-PRD02-E1-S{s:02d}", rack="B-16", enclosure="1", slot=str(s), type="drive",
            serial=f"SN{7000 + s:04d}X{(s * 37) % 10000:04d}", part_no="HDD-1.92T-SAS",
            array_id="PRD-02")
    # Make slot 7 the failed drive with a memorable serial ending 4417
    assets["DRV-PRD02-E1-S07"]["serial"] = "SN7007X4417"
    # Array PRD-03 in rack B-14
    for s in range(1, 13):
        add(f"DRV-PRD03-E1-S{s:02d}", rack="B-14", enclosure="1", slot=str(s), type="drive",
            serial=f"SN8{s:03d}Y{(s * 53) % 10000:04d}", part_no="SSD-3.84T-NVME",
            array_id="PRD-03")
    # PSUs on PRD-02
    add("PSU-PRD02-A", rack="B-16", enclosure="1", slot="PSU-A", type="psu",
        serial="PS22A9031", part_no="PSU-1600W", array_id="PRD-02")
    add("PSU-PRD02-B", rack="B-16", enclosure="1", slot="PSU-B", type="psu",
        serial="PS22B9032", part_no="PSU-1600W", array_id="PRD-02")
    # SFPs on SAN switch FAB-A-SW2 in rack C-04
    for p in range(1, 49):
        add(f"SFP-SW2-P{p:02d}", rack="C-04", enclosure="SW2", slot=str(p), type="sfp",
            serial=f"SFP32G{p:03d}{(p * 91) % 1000:03d}", part_no="SFP-32G-SW",
            switch_id="FAB-A-SW2")
    assets["SFP-SW2-P14"]["serial"] = "SFP32G014288"

    return {
        "assets": assets,
        "arrays": {
            "PRD-02": {"tier": "prod", "site": "CHN-1", "raid_group_state": "degraded",
                        "rebuild_in_progress": False, "hot_spare_available": False,
                        "failed": {"7": "DRIVE_MEDIA_ERR_0x3E"},
                        "psu": {"PSU-A": "ok", "PSU-B": "failed"}, "psu_failure": "PSU_NO_OUTPUT"},
            "PRD-03": {"tier": "prod", "site": "CHN-1", "raid_group_state": "optimal",
                        "rebuild_in_progress": False, "hot_spare_available": True,
                        "failed": {}, "psu": {"PSU-A": "ok", "PSU-B": "ok"}},
        },
        "switches": {"FAB-A-SW2": {"site": "CHN-1", "tier": "prod",
                                   "ports": {"14": {"state": "rx_los", "failure": "SFP_RX_POWER_LOW"}},
                                   "redundant_path_ok": True}},
        "freezes": [],
        "tickets": {}, "rmas": {}, "cmdb_versions": {},
        "idem": {}, "counters": {"ticket": 1041, "rma": 2207},
        "flags": {},
    }


class MockEnterprise:
    def __init__(self, store, scenario: str = "freeze"):
        self.store = store
        state = store.get("mocks", "state")
        if state is None:
            self.reset(scenario)
        else:
            self.state = state

    # ------------------------------------------------------------ admin
    def reset(self, scenario: str = "freeze") -> dict:
        if scenario not in SCENARIOS:
            raise ValueError(f"unknown scenario {scenario}")
        s = _base_state()
        s["scenario"] = scenario
        if scenario == "freeze":
            now = dt.datetime.now(dt.timezone.utc)
            s["freezes"].append({"site": "CHN-1", "tier": "prod",
                                 "start": (now - dt.timedelta(days=1)).isoformat(),
                                 "end": (now + dt.timedelta(days=3)).isoformat(),
                                 "reason": "Quarter-end production change freeze"})
        elif scenario == "rebuild":
            s["arrays"]["PRD-02"].update(rebuild_in_progress=True, hot_spare_available=True)
        elif scenario == "duplicate":
            s["rmas"]["R-2190"] = {"rma_id": "R-2190", "serial": "SN7007X4417",
                                   "part_no": "HDD-1.92T-SAS", "state": "submitted"}
        elif scenario == "ambiguous":
            s["assets"]["DRV-PRD02-E2-S07"] = {
                "asset_id": "DRV-PRD02-E2-S07", "site": "CHN-1", "hall": "H2", "rack": "B-16",
                "enclosure": "2", "slot": "7", "type": "drive", "serial": "SN7107X5521",
                "part_no": "HDD-1.92T-SAS", "array_id": "PRD-02"}
        elif scenario == "healthy_slot":
            s["arrays"]["PRD-02"]["failed"] = {"9": "DRIVE_MEDIA_ERR_0x3E"}
        elif scenario == "readback_mismatch":
            s["flags"]["rma_part_mismatch"] = True
        self.state = s
        self._save()
        return {"scenario": scenario, "description": SCENARIOS[scenario]}

    def _save(self):
        self.store.put("mocks", "state", self.state)

    def _idem(self, key: str | None):
        if key and key in self.state["idem"]:
            return copy.deepcopy(self.state["idem"][key])
        return None

    def _remember(self, key: str | None, result: dict) -> dict:
        if key:
            self.state["idem"][key] = copy.deepcopy(result)
        self._save()
        return result

    # ------------------------------------------------------------ read-only tools
    def lookup_asset(self, rack: str, slot: str, asset_type: str, enclosure: str | None = None) -> dict:
        from .normalize import canon
        hits = [a for a in self.state["assets"].values()
                if canon(a["rack"]) == canon(rack) and canon(a["slot"]) == canon(slot)
                and a["type"] == asset_type
                and (enclosure is None or canon(a["enclosure"]) == canon(enclosure))]
        if not hits:
            return {"found": False, "count": 0}
        if len(hits) > 1:
            return {"found": True, "count": len(hits),
                    "candidates": [{"enclosure": h["enclosure"], "asset_id": h["asset_id"]} for h in hits]}
        a = hits[0]
        return {"found": True, "count": 1, **copy.deepcopy(a),
                "serial_last4": a["serial"][-4:],
                "tier": self._tier_of(a)}

    def _tier_of(self, a):
        if a.get("array_id"):
            return self.state["arrays"][a["array_id"]]["tier"]
        if a.get("switch_id"):
            return self.state["switches"][a["switch_id"]]["tier"]
        return "non-prod"

    def get_array_health(self, array_id: str, slot: str) -> dict:
        arr = self.state["arrays"][array_id]
        failed = arr["failed"]
        return {"array_id": array_id, "raid_group_state": arr["raid_group_state"],
                "rebuild_in_progress": arr["rebuild_in_progress"],
                "hot_spare_available": arr["hot_spare_available"],
                "slot_state": "failed" if str(slot) in failed else "healthy",
                "failure_code": failed.get(str(slot))}

    def get_psu_status(self, array_id: str, psu: str) -> dict:
        arr = self.state["arrays"][array_id]
        other = "PSU-B" if psu == "PSU-A" else "PSU-A"
        return {"array_id": array_id, "psu_state": arr["psu"].get(psu, "unknown"),
                "redundant_psu_ok": arr["psu"].get(other) == "ok",
                "failure_code": arr.get("psu_failure") if arr["psu"].get(psu) == "failed" else None}

    def get_switch_port(self, switch_id: str, port: str) -> dict:
        sw = self.state["switches"][switch_id]
        p = sw["ports"].get(str(port), {"state": "up"})
        return {"switch_id": switch_id, "port_state": p["state"],
                "redundant_path_ok": sw["redundant_path_ok"], "failure_code": p.get("failure")}

    def check_change_policy(self, site: str, tier: str) -> dict:
        now = dt.datetime.now(dt.timezone.utc)
        for f in self.state["freezes"]:
            if (f["site"] == site and f["tier"] == tier and
                    dt.datetime.fromisoformat(f["start"]) <= now <= dt.datetime.fromisoformat(f["end"])):
                return {"decision": "needs_approval", "reason": f["reason"], "window_end": f["end"]}
        return {"decision": "allowed", "reason": "No active freeze"}

    def find_open_rma(self, serial: str) -> dict:
        for r in self.state["rmas"].values():
            if r["serial"] == serial and r["state"] == "submitted":
                return {"open": True, "rma_id": r["rma_id"]}
        return {"open": False}

    # ------------------------------------------------------------ read-backs
    def get_ticket(self, ticket_id: str) -> dict:
        return copy.deepcopy(self.state["tickets"].get(ticket_id, {}))

    def get_rma(self, rma_id: str) -> dict:
        return copy.deepcopy(self.state["rmas"].get(rma_id, {}))

    def get_cmdb(self, asset_id: str) -> dict:
        a = copy.deepcopy(self.state["assets"].get(asset_id, {}))
        a["version"] = self.state["cmdb_versions"].get(asset_id, 1)
        return a

    # ------------------------------------------------------------ writes
    def create_change_ticket(self, asset_id: str, action: str, summary: str,
                             approval_id: str | None = None, idempotency_key: str | None = None) -> dict:
        if (r := self._idem(idempotency_key)) is not None:
            return {**r, "idempotent_replay": True}
        self.state["counters"]["ticket"] += 1
        tid = f"CHG-{self.state['counters']['ticket']}"
        rec = {"ticket_id": tid, "asset_id": asset_id, "action": action, "summary": summary,
               "approval_id": approval_id, "state": "implementing"}
        self.state["tickets"][tid] = rec
        return self._remember(idempotency_key, copy.deepcopy(rec))

    def mark_component_replaced(self, asset_id: str, idempotency_key: str | None = None) -> dict:
        if (r := self._idem(idempotency_key)) is not None:
            return {**r, "idempotent_replay": True}
        a = self.state["assets"][asset_id]
        rebuild = False
        if a["type"] == "drive":
            arr = self.state["arrays"][a["array_id"]]
            arr["failed"].pop(a["slot"], None)
            arr["rebuild_in_progress"] = True
            rebuild = True
        elif a["type"] == "psu":
            self.state["arrays"][a["array_id"]]["psu"][a["slot"]] = "ok"
        elif a["type"] == "sfp":
            self.state["switches"][a["switch_id"]]["ports"][a["slot"]] = {"state": "up"}
        a["component_state"] = "replaced"
        return self._remember(idempotency_key, {"asset_id": asset_id, "component_state": "replaced",
                                                "rebuild_started": rebuild})

    def create_rma(self, serial: str, part_no: str, failure_code: str,
                   idempotency_key: str | None = None) -> dict:
        if (r := self._idem(idempotency_key)) is not None:
            return {**r, "idempotent_replay": True}
        self.state["counters"]["rma"] += 1
        rid = f"R-{self.state['counters']['rma']}"
        stored_part = part_no + "-REV2" if self.state["flags"].get("rma_part_mismatch") else part_no
        rec = {"rma_id": rid, "serial": serial, "part_no": stored_part,
               "failure_code": failure_code, "state": "submitted"}
        self.state["rmas"][rid] = rec
        out = dict(rec)
        out["part_no"] = part_no  # what the API *claims* it stored
        return self._remember(idempotency_key, out)

    def update_cmdb(self, asset_id: str, state: str, ticket_id: str, rma_id: str,
                    idempotency_key: str | None = None) -> dict:
        if (r := self._idem(idempotency_key)) is not None:
            return {**r, "idempotent_replay": True}
        a = self.state["assets"][asset_id]
        prev = {k: a.get(k) for k in ("lifecycle_state", "ticket_id", "rma_id")}
        a.update(lifecycle_state=state, ticket_id=ticket_id, rma_id=rma_id)
        v = self.state["cmdb_versions"].get(asset_id, 1) + 1
        self.state["cmdb_versions"][asset_id] = v
        a.setdefault("_history", []).append(prev)
        return self._remember(idempotency_key, {"asset_id": asset_id, "lifecycle_state": state,
                                                "ticket_id": ticket_id, "rma_id": rma_id, "version": v})

    # ------------------------------------------------------------ compensations
    def cancel_change_ticket(self, ticket_id: str) -> dict:
        t = self.state["tickets"].get(ticket_id)
        if t:
            t["state"] = "cancelled"
        self._save()
        return {"ticket_id": ticket_id, "state": "cancelled"}

    def void_rma(self, rma_id: str) -> dict:
        r = self.state["rmas"].get(rma_id)
        if r:
            r["state"] = "void"
        self._save()
        return {"rma_id": rma_id, "state": "void"}

    def revert_component(self, asset_id: str) -> dict:
        a = self.state["assets"][asset_id]
        a["component_state"] = "reverted"
        self._save()
        return {"asset_id": asset_id, "component_state": "reverted"}

    def revert_cmdb(self, asset_id: str) -> dict:
        a = self.state["assets"][asset_id]
        hist = a.get("_history") or []
        if hist:
            a.update(hist.pop())
        self.state["cmdb_versions"][asset_id] = self.state["cmdb_versions"].get(asset_id, 1) + 1
        self._save()
        return {"asset_id": asset_id, "reverted": True}


READ_TOOLS = {"lookup_asset", "get_array_health", "get_psu_status", "get_switch_port",
              "check_change_policy", "find_open_rma"}
WRITE_TOOLS = {"create_change_ticket", "mark_component_replaced", "create_rma", "update_cmdb"}
READBACK_TOOLS = {"get_ticket", "get_rma", "get_cmdb"}
COMPENSATIONS = {"cancel_change_ticket", "void_rma", "revert_component", "revert_cmdb"}
CATALOGUE = READ_TOOLS | WRITE_TOOLS | READBACK_TOOLS | COMPENSATIONS
