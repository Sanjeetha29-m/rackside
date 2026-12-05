# SOP-SAN-022: SFP transceiver replacement (SAN switch)

Scope: replacing one SFP transceiver on a Fibre Channel switch port. Synthetic example for RackSide.

1. Get the rack and the port number from the technician.
2. Find the SFP in the CMDB. Stop if it is not registered.
3. Check the port. If the port is up and passing traffic, do not pull the SFP. If the host has no redundant fabric path, L2 must approve, because the host will lose a path.
4. Check change policy; a freeze needs L2 approval.
5. Make sure no RMA is already open for this SFP serial; if there is one, escalate to L2.
6. Get L2 approval when required by steps 3 to 5.
7. Check the serial on the SFP label against the CMDB before pulling it.
8. Read back the plan, get confirmation, then raise the change ticket, swap the SFP, raise an RMA with the label serial, and update the CMDB.
9. Tell the technician the ticket and RMA numbers.
