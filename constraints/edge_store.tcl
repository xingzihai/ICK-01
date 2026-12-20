# One complete 9-macro activation store, 8 tokens. Physical P&R trial.
set t $::env(TECHDIR)
read_lef [file join $t NangateOpenCellLibrary.tech.lef]
read_lef -library [file join $t NangateOpenCellLibrary.macro.mod.lef]
read_lef -library [file join $::env(MACRODIR) fakeram45_128x256.lef]
read_liberty $::env(ICK_LIB)
read_liberty [file join $::env(ICK_MEMDIR) fakeram45_128x256.lib]
read_verilog store.v
link_design ick_compact_store
initialize_floorplan -site FreePDK45_38x28_10R_NP_162NW_34O \
  -die_area {0 0 528 1260} -core_area {3.8 4.2 524 1255.8}
source [file join $::env(MACRODIR) make_tracks.tcl]
source [file join $::env(MACRODIR) setRC.tcl]
create_clock -name core -period 4 [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
set inputs [get_ports {rst_n a_valid a_epoch* a_window* a_count* a_seq* a_last a_ok a_data* a_scale* allow_fill lookup_epoch* lookup_window* lookup_count* rd_en rd_addr*}]
set_input_transition 0.05 $inputs
set_input_delay -clock core -max 0.400 $inputs
set_input_delay -clock core -min 0.080 $inputs
set_output_delay -clock core -max 0.400 [all_outputs]
set_output_delay -clock core -min -0.030 [all_outputs]
set_load 3.898 [all_outputs]
set_load 52.447 [get_ports {rd_data* rd_scale*}]
set block [ord::get_db_block]
set n 0
foreach inst [$block getInsts] {
  if {![[$inst getMaster] isBlock]} continue
  set id [$inst getName]
  if {$id=="scale_ram"} {
    set x 186.20
    set row 4
  } else {
    if {![regexp {slice[^0-9]*([0-3]).*code_(lo|hi)} $id all row bank]} {error "macro $id"}
    set x [expr {$bank=="lo" ? 67.26 : 320.34}]
  }
  set y [expr {14.035+246.4*$row}]
  $inst setOrient R0
  $inst setLocation [expr {round(2000*$x)}] [expr {round(2000*$y)}]
  $inst setPlacementStatus FIRM
  puts "BANK $id $x $y"
  incr n
}
if {$n!=9} {error "expected nine memories"}
cut_rows -halo_width_x 2 -halo_width_y 2
add_global_connection -net VDD -inst_pattern {.*} -pin_pattern {^VDD$} -power
add_global_connection -net VSS -inst_pattern {.*} -pin_pattern {^VSS$} -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name stdcell -voltage_domains CORE
add_pdn_stripe -grid stdcell -layer metal1 -width 0.17 -pitch 2.8 -offset 0 -followpins
add_pdn_stripe -grid stdcell -layer metal4 -width 0.48 -pitch 28 -spacing 5.6 -offset 3.36
set padded [expr {[info exists ::env(ICK_PADDED)] && $::env(ICK_PADDED)=="1"}]
add_pdn_stripe -grid stdcell -layer metal7 -width 1.4 -pitch 44.8 -spacing 4.8 -offset [expr {$padded ? 4.0 : 5.6}]
add_pdn_connect -grid stdcell -layers {metal1 metal4}
add_pdn_connect -grid stdcell -layers {metal4 metal7}
define_pdn_grid -macro -name memories -voltage_domains CORE -default -grid_over_pg_pins -halo {2 2 2 2}
add_pdn_connect -grid memories -layers {metal4 metal7}
pdngen
set_routing_layers -signal metal2-metal8 -clock metal4-metal8
for {set bank 0} {$bank<5} {incr bank} {
  set j [expr {$bank==4 ? 0 : $bank*256}]
  set lo [expr {int($bank*246.4)+10}]
  set hi [expr {$lo+231}]
  foreach {dir name} {left a right rd} {
    set pins {}
    set bus [expr {$bank==4 ? "scale" : "data"}]
    for {set k $j} {$k<$j+256} {incr k} {
      lappend pins [format {%s_%s[%d]} $name $bus $k]
    }
    set_io_pin_constraint -pin_names $pins -region $dir:$lo-$hi
  }
}
place_pins -hor_layers metal5 -ver_layers metal6
write_def floor.def
global_placement -density 0.22 -bin_grid_count 128
estimate_parasitics -placement
repair_design -max_wire_length 620
estimate_parasitics -placement
detailed_placement
check_placement -verbose
clock_tree_synthesis -root_buf CLKBUF_X3 -buf_list {CLKBUF_X3} -sink_clustering_enable -sink_clustering_size 8 -obstruction_aware -balance_levels
repair_clock_nets -max_wire_length 350
set_propagated_clock [all_clocks]
estimate_parasitics -placement
if {$padded} {repair_timing -setup -skip_buffer_removal} else {repair_timing -setup}
report_checks -path_delay min -digits 5 -fields {slew capacitance}
write_db before_hold.odb
if {[catch {repair_timing -hold -hold_margin 0.025 -max_buffer_percent 85} msg]} {
  if {![string match {*RSZ-0060*} $msg]} {error $msg}
  puts "STORE_HOLD_LIMIT $msg"
}
detailed_placement
check_placement -verbose
global_connect
write_def placed.def
write_db placed.odb
global_route -guide_file store.guide -congestion_iterations 25
estimate_parasitics -global_routing
report_worst_slack -max
report_worst_slack -min
write_db global.odb
if {[info exists ::env(ICK_GLOBAL_ONLY)] && $::env(ICK_GLOBAL_ONLY)=="1"} {
  report_checks -path_delay min_max -digits 5
  report_design_area
  puts EDGE_STORE_GLOBAL
  exit
}
detailed_route -output_drc store.drc -output_maze store.maze -verbose 1 -drc_report_iter_step 1
if {![design_is_routed]} {error "incomplete store route"}
write_verilog routed.v
write_def routed.def
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file [file join $t rcx_patterns.rules] -coupling_threshold 0.0
write_spef store.spef
read_spef store.spef
report_checks -path_delay max -digits 5
report_checks -path_delay min -digits 5
report_check_types -max_slew -max_capacitance -violators -digits 5
report_design_area
puts EDGE_STORE_ROUTED
