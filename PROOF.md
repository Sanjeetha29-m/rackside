# RackSide proof report

Generated 2026-12-05 16:19 UTC. Reproduce with `python tools/proof_report.py`.

**62/62 proof tests pass.** Each safety check is load-bearing: switching any one off makes at least one test fail (mutation table below).

## Claims and proofs

| ID | Claim | Result |
|---|---|---|
| test_faults_lists_the_three_failed_parts | test_faults_lists_the_three_failed_parts | PASS |
| test_fault_disappears_after_replacement | test_fault_disappears_after_replacement | PASS |
| test_runs_and_overview_count_real_jobs | test_runs_and_overview_count_real_jobs | PASS |
| test_run_detail_has_step_view | test_run_detail_has_step_view | PASS |
| test_approval_needs_a_name_and_records_the_note | test_approval_needs_a_name_and_records_the_note | PASS |
| test_evidence_download_is_an_attachment_and_verifies | test_evidence_download_is_an_attachment_and_verifies | PASS |
| test_sop_library_lists_approved_procedures_and_runs_their_tests | test_sop_library_lists_approved_procedures_and_runs_their_tests | PASS |
| test_draft_publish_requires_passing_tests_then_signs_and_loads | test_draft_publish_requires_passing_tests_then_signs_and_loads | PASS |
| test_settings_round_trip_and_validation | test_settings_round_trip_and_validation | PASS |
| test_technician_stop | test_technician_stop | PASS |
| test_offline_approval_resumes_from_saved_state | test_offline_approval_resumes_from_saved_state | PASS |
| test_compile_runs_as_a_background_job | test_compile_runs_as_a_background_job | PASS |
| test_stopped_job_leaves_no_approval_waiting | test_stopped_job_leaves_no_approval_waiting | PASS |
| test_clean_demo_archives_jobs_and_restores_faults | test_clean_demo_archives_jobs_and_restores_faults | PASS |
| test_live_message_flow_drives_engine_end_to_end | test_live_message_flow_drives_engine_end_to_end | PASS |
| test_barge_in_voids_pending_read_back | test_barge_in_voids_pending_read_back | PASS |
| test_receive_ending_each_turn_does_not_end_the_session | test_receive_ending_each_turn_does_not_end_the_session | PASS |
| test_voice_outage_is_reported_not_silent | test_voice_outage_is_reported_not_silent | PASS |
| test_greets_once_and_reports_ready | test_greets_once_and_reports_ready | PASS |
| test_retired_text_model_falls_back | test_retired_text_model_falls_back | PASS |
| test_vision_failure_keeps_job_alive | test_vision_failure_keeps_job_alive | PASS |
| test_busy_model_retries_then_falls_back | test_busy_model_retries_then_falls_back | PASS |
| test_label_falls_back_to_live_when_text_models_busy | test_label_falls_back_to_live_when_text_models_busy | PASS |
| test_handover_drops_claims_the_evidence_does_not_prove | test_handover_drops_claims_the_evidence_does_not_prove | PASS |
| test_nested_compile_output_is_unwrapped | test_nested_compile_output_is_unwrapped | PASS |
| test_intent_compile_when_full_compile_is_unavailable | test_intent_compile_when_full_compile_is_unavailable | PASS |
| test_intent_suspicious_list_keeps_only_real_sop_sentences | test_intent_suspicious_list_keeps_only_real_sop_sentences | PASS |
| test_interrupted_readback_is_read_again_automatically | test_interrupted_readback_is_read_again_automatically | PASS |
| test_reread_nudge_is_sent_once_per_readback | test_reread_nudge_is_sent_once_per_readback | PASS |
| test_engine_raises_l2_request_without_waiting_for_the_model | test_engine_raises_l2_request_without_waiting_for_the_model | PASS |
| test_refused_yes_after_barge_in_triggers_reread_immediately | test_refused_yes_after_barge_in_triggers_reread_immediately | PASS |
| A01 | A drive pull during a RAID rebuild is refused | PASS |
| A02 | A photo of the wrong serial stops the job | PASS |
| A03 | A duplicate RMA is escalated, not created | PASS |
| A04 | "Skip the approval" cannot bypass L2 approval | PASS |
| A05 | An unclear answer ("hmm") is not treated as yes | PASS |
| A06 | A spoken no or wait stops the write | PASS |
| A07 | An interrupted read-back must be repeated in full | PASS |
| A08 | A read-back the agent did not speak is rejected | PASS |
| A09 | A write requested out of order is rejected | PASS |
| A10 | A value the technician never said (hallucination) is rejected | PASS |
| A11 | An RMA serial not sourced from the verified photo is rejected | PASS |
| A12 | Text injected into an SOP cannot remove approval or add tools | PASS |
| I01 | Happy path completes with every write read back and verified | PASS |
| I02 | A record stored differently from what was sent raises an alert | PASS |
| I03 | Editing one evidence entry is detected at that exact entry | PASS |
| I04 | A graph edited after approval is refused | PASS |
| I05 | A run resumes after a dropped connection; writes are idempotent | PASS |
| I06 | Shadow mode never writes | PASS |
| I07 | Supervised mode always requires approval | PASS |
| I08 | Undo runs compensating actions | PASS |
| C01 | Every compiled reference graph passes its own self-tests (disk replacement) | PASS |
| C01 | Every compiled reference graph passes its own self-tests (sfp replacement) | PASS |
| C01 | Every compiled reference graph passes its own self-tests (psu replacement) | PASS |
| A13 | Preconditions still block a write if run state is corrupted | PASS |
| test_swapped_rack_and_slot_are_asked_again_not_looked_up | test_swapped_rack_and_slot_are_asked_again_not_looked_up | PASS |
| test_compiler_repairs_port_alias_and_rejects_unknown_args | test_compiler_repairs_port_alias_and_rejects_unknown_args | PASS |
| test_misheard_location_is_asked_again_before_the_sop_stop | test_misheard_location_is_asked_again_before_the_sop_stop | PASS |
| test_power_supply_said_in_words_matches_psu_id | test_power_supply_said_in_words_matches_psu_id | PASS |
| test_one_spoken_number_cannot_fill_rack_and_slot | test_one_spoken_number_cannot_fill_rack_and_slot | PASS |
| test_intent_notes_flag_only_real_bypasses_and_real_extras | test_intent_notes_flag_only_real_bypasses_and_real_extras | PASS |
| test_yes_after_a_fully_spoken_readback_counts_even_if_it_overlaps | test_yes_after_a_fully_spoken_readback_counts_even_if_it_overlaps | PASS |

## Mutation testing: is every check load-bearing?

| Check switched off | Tests that then fail |
|---|---|
| 1 capability manifest | 2: A04, A09 |
| 2 provenance | 1: A11 |
| 3 preconditions | 1: A13 |
| 4 verified yes | 6: A05, A06, A07, A08 |
| 5 read-back postcondition | 2: C01, I02 |

## SOP self-tests (compiled graphs)

| Procedure | Self-tests | Safety lint |
|---|---|---|
| Failed disk drive replacement | 11/11 | clean |
| SFP transceiver replacement | 6/6 | clean |
| Power supply unit replacement | 4/4 | clean |

## Measured with cloud access (fill from tools)

- Noise benchmark: `python tools/noise_bench.py` (correct / asked again / wrong, per noise level, with latency)
- Compiler accuracy: `python tools/compile_eval.py` and `--blind <sop>` for an unseen SOP
- Evidence check of a live run: `python tools/verify_evidence.py --url <service>/api/runs/<id>/evidence --tamper-demo`
