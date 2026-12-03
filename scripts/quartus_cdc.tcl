# Quartus Prime (Lite/Standard) CDC run for one design.
#
#   quartus_sh -t scripts/quartus_cdc.tcl <workdir> <top> <sdc> <file> [<file> ...] [PARAM=VALUE ...]
#
# Creates a throw-away project in <workdir>, runs Analysis & Synthesis, then Design
# Assistant (quartus_drc) and the Timing Analyzer clock-transfer / metastability reports.
# Reports land in <workdir>/output_files and <workdir>/<top>_*.rpt.
#
# Settings that would hide CDC structure are turned off so that Quartus sees the same
# registers MetaGuard does: duplicate-register merging (would merge DUP_SYNC copies) and
# shift-register inference (would turn synchronizer chains into RAM-based shift taps).
load_package flow
load_package project

set workdir [lindex $argv 0]
set top     [lindex $argv 1]
set sdc     [lindex $argv 2]
set files   [lrange $argv 3 end]

file mkdir $workdir
cd $workdir
if {[project_exists $top]} { project_open -force $top } else { project_new $top }

set_global_assignment -name FAMILY "Cyclone V"
set_global_assignment -name DEVICE 5CSXFC6D6F31C6
set_global_assignment -name TOP_LEVEL_ENTITY $top
foreach f $files {
    if {[regexp {^([A-Za-z_]\w*)=(.*)$} $f -> name value]} {
        set_parameter -name $name $value
    } elseif {[string match *.sv $f]} {
        set_global_assignment -name SYSTEMVERILOG_FILE $f
    } else {
        set_global_assignment -name VERILOG_FILE $f
    }
}
set_global_assignment -name SDC_FILE $sdc
set_global_assignment -name REMOVE_DUPLICATE_REGISTERS OFF
set_global_assignment -name AUTO_SHIFT_REGISTER_RECOGNITION OFF
set_global_assignment -name SYNCHRONIZER_IDENTIFICATION AUTO
# Design Assistant: run it, report every violation (not only the first N nodes)
set_global_assignment -name ENABLE_DRC_SETTINGS ON
set_global_assignment -name DRC_VIOLATION_MESSAGE_LIMIT 5000
set_global_assignment -name DRC_DETAIL_MESSAGE_LIMIT 5000
export_assignments

set ok 1
if {[catch {execute_module -tool map} msg]} { puts "MAP FAILED: $msg"; set ok 0 }
if {$ok && [catch {execute_module -tool drc} msg]} { puts "DRC FAILED: $msg" }
if {$ok && [catch {execute_module -tool sta -args "--post_map --report_script=[file join [file dirname [info script]] quartus_sta_reports.tcl]"} msg]} {
    puts "STA FAILED: $msg"
}
project_close
