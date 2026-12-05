# SOP-STG-014: Failed disk drive replacement (storage array)

Scope: replacement of a single failed drive in a production or non-production storage array. Synthetic example for RackSide.

1. Identify the failed drive from the alert: rack number and slot number. If the rack holds more than one enclosure with that slot, also confirm the enclosure.
2. Look up the drive in the CMDB. If no drive is registered at that location, stop and escalate to L2.
3. Check array health.
   3.1 If a rebuild is already in progress, do not remove any drive. Wait for the rebuild to complete.
   3.2 If the named slot does not show as failed, do not remove the drive: removing a healthy drive from a degraded RAID group can take it offline.
4. Check change policy for the site and tier. During a change freeze, the work needs L2 approval.
5. Check whether an RMA is already open for the drive's serial number. If one exists, L2 must decide whether to link or cancel.
6. Obtain L2 approval where steps 4 or 5 require it.
7. Before removal, verify the serial number on the drive label matches the CMDB record.
8. Raise a change ticket, replace the drive, open a vendor RMA using the serial number read from the label, and update the CMDB with the ticket and RMA numbers. Read the planned actions back to the technician and get a clear confirmation first.
9. Confirm completion to the technician with the ticket and RMA numbers. The array begins rebuilding automatically.
