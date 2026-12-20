set sc $::env(SC)
read_lef $sc/lef/sg13g2_tech.lef
read_lef -library $sc/lef/sg13g2_stdcell.lef
read_liberty $sc/lib/sg13g2_stdcell_typ_1p20V_25C.lib
read_verilog netlist.v
link_design ick_projection
initialize_floorplan -site CoreSite -die_area {0 0 1113.6 1134} -core_area {10.56 11.34 1103.04 1122.66}
source $::env(PDK8)/make_tracks.tcl
source $::env(PDK8)/setRC.tcl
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
add_global_connection -net VDD -inst_pattern {.*} -pin_pattern {^VDD$} -power
add_global_connection -net VSS -inst_pattern {.*} -pin_pattern {^VSS$} -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name grid -voltage_domains CORE -pins {Metal4 Metal5}
add_pdn_stripe -grid grid -layer Metal1 -width 0.44 -pitch 7.56 -offset 0 -followpins
add_pdn_stripe -grid grid -layer Metal4 -width 1.44 -pitch 48.0 -offset 5.76
add_pdn_stripe -grid grid -layer Metal5 -width 1.68 -pitch 45.36 -offset 6.72
add_pdn_connect -grid grid -layers {Metal1 Metal4}
add_pdn_connect -grid grid -layers {Metal4 Metal5}
pdngen
set_routing_layers -signal Metal2-Metal5 -clock Metal3-Metal5
# Place A and scale ports by token, leaving a break between sections.
for {set i 0} {$i<4} {incr i} {
    set names {}
    foreach {port width} {acts 128 act_scales 32} {
        for {set k 0} {$k < $width} {incr k} {
            lappend names [format {%s[%d]} $port [expr {$i*$width+$k}]]
        }
    }
    set start [expr {38+261*$i}]
    set_io_pin_constraint -pin_names $names -region top:$start-[expr {$start+238}]
}
set_io_pin_constraint -pin_names [lmap p [get_ports {weights* weight_scale*}] {get_property $p name}] -region bottom:100-1010
set_io_pin_constraint -pin_names [lmap p [get_ports {out_data*}] {get_property $p name}] -region left:130-950
place_pins -hor_layers Metal3 -ver_layers Metal2
write_def floor.def
global_placement -density 0.68 -bin_grid_count 128
estimate_parasitics -placement
repair_design -max_wire_length 750
detailed_placement
check_placement
write_db base.odb
clock_tree_synthesis -root_buf sg13g2_buf_8 -buf_list {sg13g2_buf_8} -sink_clustering_enable -sink_clustering_size 12 -balance_levels
repair_clock_nets -max_wire_length 600
set_propagated_clock [all_clocks]
estimate_parasitics -placement
report_worst_slack -max
report_worst_slack -min
write_db cts.odb
repair_timing -hold -hold_margin 0.18 -allow_setup_violations -max_buffer_percent 55
detailed_placement
check_placement
global_connect
write_db placed.odb
write_def placed.def
set_global_routing_layer_adjustment Metal2-Metal5 0.10
global_route -guide_file pe.guide -allow_congestion -congestion_iterations 20 -verbose
estimate_parasitics -global_routing
write_db global.odb
write_verilog post.v
write_def global.def
write_abstract_lef abstract.lef
report_checks -path_delay max -digits 5
report_checks -path_delay min -digits 5
report_design_area
write_timing_model -library_name pe_typ -cell_name ick_projection pe_typ.lib
puts PE_GLOBAL_DONE
