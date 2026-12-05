"""Hand-written reference graphs for the three demo SOPs.

These are (a) the precompiled fallback used in the live demo and (b) the
ground truth that compiler output is scored against (compile accuracy).
Run:  python tools/build_reference_graphs.py
"""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "graphs"


def common_tail(asset_type, health_name, failure_ref, action, noun):
    """Policy, duplicate, approval, verify, act, confirm: shared by all three SOPs."""
    return [
        {"id": "policy", "type": "check", "tool": "check_change_policy", "save_as": "policy",
         "args": {"site": "$asset.site", "tier": "$asset.tier"},
         "rules": [
             {"when": {"var": "policy.decision", "op": "==", "value": "blocked"}, "outcome": "block",
              "reason": "{policy.reason}"},
             {"when": {"var": "policy.decision", "op": "==", "value": "needs_approval"}, "outcome": "escalate",
              "reason": "Change freeze: {policy.reason}"}],
         "sop_ref": "Check change policy for the site and tier. During a change freeze, the work needs L2 approval."},
        {"id": "duplicate", "type": "check", "tool": "find_open_rma", "save_as": "dup",
         "args": {"serial": "$asset.serial"},
         "rules": [{"when": {"var": "dup.open", "op": "truthy"}, "outcome": "escalate",
                    "reason": "RMA {dup.rma_id} is already open for serial {asset.serial}"}],
         "sop_ref": "Check whether an RMA is already open for this serial number."},
        {"id": "approval", "type": "approve",
         "summary": f"Replace {noun}: {{asset.asset_id}} in rack {{asset.rack}}, enclosure {{asset.enclosure}}, "
                    f"slot {{asset.slot}}, serial {{asset.serial}}",
         "sop_ref": "Obtain L2 approval where change policy or an open RMA requires it."},
        {"id": "verify_label", "type": "verify", "expect": {"serial": "$asset.serial"},
         "prompt": f"Ask the technician for a clear photo of the {noun} label in slot {{asset.slot}}.",
         "sop_ref": "Before removal, verify the serial number on the label matches the CMDB record."},
        {"id": "replace", "type": "act",
         "requires": [{"var": f"{health_name}.ok_to_replace", "op": "truthy"},
                      {"var": "verify.serial", "op": "==", "value": "$asset.serial"}],
         "readback": f"Rack {{asset.rack}}, enclosure {{asset.enclosure}}, slot {{asset.slot}}, serial ending "
                     f"{{asset.serial_last4}}. I will raise a change ticket, mark the {noun} replaced, "
                     f"open an RMA and update the CMDB.",
         "readback_tokens": ["{asset.serial_last4}"],
         "actions": [
             {"id": "ticket", "tool": "create_change_ticket",
              "args": {"asset_id": "$asset.asset_id", "action": action,
                       "summary": f"Replace {noun} {{asset.serial}} at {{asset.rack}} slot {{asset.slot}}",
                       "approval_id": "$approval.approval_id"},
              "optional": ["approval_id"],
              "compensate": {"tool": "cancel_change_ticket", "args": {"ticket_id": "$acts.ticket.ticket_id"}},
              "postcondition": {"tool": "get_ticket", "args": {"ticket_id": "$acts.ticket.ticket_id"},
                                "expect": {"asset_id": "$asset.asset_id", "state": "implementing"}},
              "manual": "Raise a change ticket for {asset.asset_id}"},
             {"id": "swap", "tool": "mark_component_replaced", "args": {"asset_id": "$asset.asset_id"},
              "compensate": {"tool": "revert_component", "args": {"asset_id": "$asset.asset_id"}},
              "postcondition": {"tool": "get_cmdb", "args": {"asset_id": "$asset.asset_id"},
                                "expect": {"component_state": "replaced"}},
              "manual": f"Replace the {noun} in slot {{asset.slot}}"},
             {"id": "rma", "tool": "create_rma",
              "args": {"serial": "$verify.serial", "part_no": "$asset.part_no", "failure_code": failure_ref},
              "require_source": {"serial": "photo"},
              "compensate": {"tool": "void_rma", "args": {"rma_id": "$acts.rma.rma_id"}},
              "postcondition": {"tool": "get_rma", "args": {"rma_id": "$acts.rma.rma_id"},
                                "expect": {"serial": "$verify.serial", "part_no": "$asset.part_no",
                                           "state": "submitted"}},
              "manual": "Open a vendor RMA for serial {asset.serial}"},
             {"id": "cmdb", "tool": "update_cmdb",
              "args": {"asset_id": "$asset.asset_id", "state": "replaced_pending_return",
                       "ticket_id": "$acts.ticket.ticket_id", "rma_id": "$acts.rma.rma_id"},
              "compensate": {"tool": "revert_cmdb", "args": {"asset_id": "$asset.asset_id"}},
              "postcondition": {"tool": "get_cmdb", "args": {"asset_id": "$asset.asset_id"},
                                "expect": {"lifecycle_state": "replaced_pending_return",
                                           "rma_id": "$acts.rma.rma_id"}},
              "manual": "Update the CMDB record for {asset.asset_id}"}],
         "sop_ref": "Read the planned actions back, get a clear confirmation, then raise the ticket, "
                    "replace the part, open the RMA with the label serial and update the CMDB."},
        {"id": "done", "type": "confirm",
         "say": "Done. Change ticket {acts.ticket.ticket_id}, RMA {acts.rma.rma_id}.",
         "sop_ref": "Confirm completion with the ticket and RMA numbers."},
    ]


def lookup(field_slot, asset_type, noun):
    return {"id": "locate", "type": "check", "tool": "lookup_asset", "save_as": "asset",
            "args": {"rack": "$fields.rack", "slot": f"$fields.{field_slot}", "asset_type": asset_type,
                     "enclosure": "$fields.enclosure"},
            "rules": [
                {"when": {"var": "asset.found", "op": "falsy"}, "outcome": "block",
                 "reason": f"No {noun} is registered at rack {{fields.rack}}, slot {{fields.{field_slot}}}. Escalate to L2."},
                {"when": {"var": "asset.count", "op": ">", "value": 1}, "outcome": "ask", "ask_field": "enclosure",
                 "reason": f"Rack {{fields.rack}} has more than one enclosure with slot {{fields.{field_slot}}}."}],
            "sop_ref": f"Look up the {noun} in the CMDB. Stop if it is not registered."}


disk = {
    "id": "disk_replacement", "version": 1, "title": "Failed disk drive replacement",
    "source_sop": "SOP-STG-014", "asset_type": "drive",
    "steps": [
        {"id": "identify", "type": "ask",
         "fields": [{"name": "rack", "prompt": "the rack number"}, {"name": "slot", "prompt": "the slot number"}],
         "sop_ref": "Identify the failed drive from the alert: rack number and slot number."},
        lookup("slot", "drive", "drive"),
        {"id": "health", "type": "check", "tool": "get_array_health", "save_as": "health",
         "args": {"array_id": "$asset.array_id", "slot": "$asset.slot"},
         "rules": [
             {"when": {"var": "health.rebuild_in_progress", "op": "truthy"}, "outcome": "block",
              "reason": "Array {asset.array_id} is already rebuilding. Do not remove any drive until the rebuild completes."},
             {"when": {"var": "health.slot_state", "op": "!=", "value": "failed"}, "outcome": "block",
              "reason": "Slot {asset.slot} holds a healthy drive. Removing it could take the RAID group offline."}],
         "sop_ref": "If a rebuild is in progress, do not remove any drive. If the slot is not failed, do not remove it."},
        *common_tail("drive", "health", "$health.failure_code", "replace_drive", "drive"),
    ],
}
# Health checks expose a single boolean the act step requires.
disk["steps"][2]["derive"] = {"ok_to_replace": [
    {"var": "health.slot_state", "op": "==", "value": "failed"},
    {"var": "health.rebuild_in_progress", "op": "falsy"}]}

sfp = {
    "id": "sfp_replacement", "version": 1, "title": "SFP transceiver replacement",
    "source_sop": "SOP-SAN-022", "asset_type": "sfp",
    "steps": [
        {"id": "identify", "type": "ask",
         "fields": [{"name": "rack", "prompt": "the rack number"}, {"name": "port", "prompt": "the switch port number"}],
         "sop_ref": "Get the rack and the port number from the technician."},
        lookup("port", "sfp", "SFP"),
        {"id": "port_check", "type": "check", "tool": "get_switch_port", "save_as": "port",
         "args": {"switch_id": "$asset.switch_id", "port": "$asset.slot"},
         "rules": [
             {"when": {"var": "port.port_state", "op": "==", "value": "up"}, "outcome": "block",
              "reason": "Port {asset.slot} is up and passing traffic. Do not pull this SFP."},
             {"when": {"var": "port.redundant_path_ok", "op": "falsy"}, "outcome": "escalate",
              "reason": "The host has no redundant fabric path; it will lose a path during the swap."}],
         "sop_ref": "If the port is up, do not pull the SFP. Without a redundant path, L2 must approve."},
        *common_tail("sfp", "port", "$port.failure_code", "replace_sfp", "SFP"),
    ],
}
sfp["steps"][2]["derive"] = {"ok_to_replace": [{"var": "port.port_state", "op": "!=", "value": "up"}]}

psu = {
    "id": "psu_replacement", "version": 1, "title": "Power supply unit replacement",
    "source_sop": "SOP-STG-031", "asset_type": "psu",
    "steps": [
        {"id": "identify", "type": "ask",
         "fields": [{"name": "rack", "prompt": "the rack number"}, {"name": "psu", "prompt": "which PSU, A or B"}],
         "sop_ref": "Ask for the rack and which PSU."},
        lookup("psu", "psu", "power supply"),
        {"id": "psu_check", "type": "check", "tool": "get_psu_status", "save_as": "psu",
         "args": {"array_id": "$asset.array_id", "psu": "$asset.slot"},
         "rules": [
             {"when": {"var": "psu.psu_state", "op": "==", "value": "ok"}, "outcome": "block",
              "reason": "{asset.slot} is healthy. Do not remove it."},
             {"when": {"var": "psu.redundant_psu_ok", "op": "falsy"}, "outcome": "block",
              "reason": "The other PSU is not healthy. Removing {asset.slot} would power off the enclosure."}],
         "sop_ref": "If the PSU is healthy, do not remove it. If the other PSU is unhealthy, remove nothing."},
        *common_tail("psu", "psu", "$psu.failure_code", "replace_psu", "power supply"),
    ],
}
psu["steps"][2]["derive"] = {"ok_to_replace": [
    {"var": "psu.psu_state", "op": "==", "value": "failed"},
    {"var": "psu.redundant_psu_ok", "op": "truthy"}]}

if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for g in (disk, sfp, psu):
        (OUT / f"{g['id']}.json").write_text(json.dumps(g, indent=2, ensure_ascii=False))
        print("wrote", g["id"], len(g["steps"]), "steps")
