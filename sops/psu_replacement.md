# SOP-STG-031: Power supply unit replacement (storage array)

Scope: hot replacement of one failed PSU in a dual-PSU storage enclosure. Synthetic example for RackSide.

1. Ask for the rack and which PSU (PSU-A or PSU-B).
2. Locate the PSU in the CMDB; stop if not found.
3. Check PSU status. If the named PSU is healthy, do not remove it. If the other PSU is not healthy, do not remove anything: the enclosure would lose power.
4. Change freeze in effect: L2 approval required.
5. An existing open RMA for the same serial must be escalated.
6. Obtain approval when needed.
7. Verify the PSU label serial matches the CMDB.
8. After read-back and confirmation: change ticket, replace PSU, RMA with label serial, CMDB update.
9. Confirm the outcome with ticket and RMA numbers.
