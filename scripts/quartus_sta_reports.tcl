# Timing Analyzer report script used by quartus_cdc.tcl (runs inside quartus_sta).
# Writes the clock-transfer matrix and the metastability (synchronizer) report as text.
set top [lindex [get_current_revision] 0]
catch {create_timing_netlist -post_map}
read_sdc
update_timing_netlist
catch {report_clock_transfers -file ${top}_clock_transfers.rpt}
catch {report_metastability -file ${top}_metastability.rpt}
