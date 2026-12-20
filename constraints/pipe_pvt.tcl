source $::env(CON8)/pipe_common.tcl
set corner $::env(CORNER)
set part $::env(PART)
set stage $::env(STAGE)
read_db $stage.odb
if {$part eq "pe"} {
    read_liberty $sc/lib/sg13g2_stdcell_$suffix($corner).lib
    source $pd/setRC.tcl
    create_clock -name core -period 10 [get_ports clk]
    set_clock_uncertainty -setup 0.20 [get_clocks core]
    set_clock_uncertainty -hold 0.06 [get_clocks core]
    set ins [get_ports {rst_n in_valid in_seq* in_epoch* in_last weights* acts* weight_scale* act_scales* out_ready}]
    set_input_transition 0.12 $ins
    set_input_delay -clock core -max 2.0 $ins
    set_input_delay -clock core -min 0.4 $ins
    set_output_delay -clock core -max 1.0 [all_outputs]
    set_output_delay -clock core -min -0.06 [all_outputs]
    set_load 0.025 [all_outputs]
    set_routing_layers -signal Metal2-Metal5 -clock Metal3-Metal5
} else {
    libs $corner
    budget
}
set_propagated_clock [all_clocks]
if {$stage eq "detailed"} {
    read_spef pe.spef
    report_parasitic_annotation -report_unannotated
} elseif {$stage eq "global"} {
    estimate_parasitics -global_routing
} else {
    estimate_parasitics -placement
}
report_design_area
report_checks -path_delay max -digits 5 -fields {slew capacitance fanout}
report_checks -path_delay min -digits 5 -fields {slew capacitance fanout}
report_clock_skew -setup -digits 5
report_clock_skew -hold -digits 5
report_tns -digits 5
foreach kind {max_slew max_capacitance min_delay max_delay min_pulse_width min_period clock_gating_setup clock_gating_hold} {
    puts "BEGIN $kind"
    report_check_types -$kind -violators -digits 5 -no_line_splits
    puts "END $kind"
}
puts "BEGIN UNCONSTRAINED"
check_setup -verbose -unconstrained_endpoints
puts "END UNCONSTRAINED"
if {$part eq "pe" && [info exists ::env(MAKE_LIB)]} {
    write_timing_model -library_name pe_$corner -cell_name ick_projection pe_$corner.lib
}
if {$part eq "lane" && [info exists ::env(MAKE_LIB)]} {
    write_timing_model -library_name lane_$corner -cell_name ick_pipe_lane lane_$corner.lib
}
puts "SCREEN_DONE $part $stage $corner"
