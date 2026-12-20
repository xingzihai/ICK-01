# Re-open the database or the detailed DEF in a fresh process.
set stage $::env(ICK_STAGE)
if {$stage eq "detailed"} {
    read_lef [file join $::env(TECHDIR) NangateOpenCellLibrary.tech.lef]
    read_lef -library [file join $::env(TECHDIR) NangateOpenCellLibrary.macro.mod.lef]
    read_lef -library [file join $::env(MACRODIR) fakeram45_128x256.lef]
    read_def routed.def
    if {![design_is_routed]} {error "route incomplete"}
} else {
    read_db global.odb
}
read_liberty $::env(ICK_LIB)
read_liberty [file join $::env(ICK_MEMDIR) fakeram45_128x256.lib]
source [file join $::env(MACRODIR) setRC.tcl]
source boundary.sdc
set_propagated_clock [all_clocks]
if {$stage eq "detailed"} {
    read_spef store.spef
    report_parasitic_annotation -report_unannotated
} else {
    estimate_parasitics -global_routing
}
write_verilog $stage.v
report_design_area
report_checks -path_delay max -digits 5
report_checks -path_delay min -digits 5
foreach kind {max_slew max_capacitance min_delay max_delay} {
    puts "BEGIN $kind"
    report_check_types -$kind -violators -digits 5 -no_line_splits
    puts "END $kind"
}
check_power_grid -net VDD -error_file $stage.vdd.rpt
check_power_grid -net VSS -error_file $stage.vss.rpt
puts READBACK_OK
