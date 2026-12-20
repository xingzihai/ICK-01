# One IHP SG13G2 SRAM and registered interface. Dimensions in um, times in ns.
set t $::env(T)
set l $::env(L)
set m $::env(M)
set ram $::env(BANK)
set platform [file dirname [file dirname [file dirname [file dirname $t]]]]
set top ick_silicon_bank
proc constraints {} {
  create_clock -name core -period 6.0 [get_ports clk]
  set_input_transition 0.08 [get_ports clk]
  set_clock_uncertainty -setup 0.100 [get_clocks core]
  set_clock_uncertainty -hold 0.040 [get_clocks core]
  set inputs [get_ports {rst_n valid write addr* wdata* wmask*}]
  set_input_transition 0.08 $inputs
  set_input_delay -clock core -max 1.20 $inputs
  set_input_delay -clock core -min 0.60 $inputs
  set_output_delay -clock core -max 0.60 [all_outputs]
  set_output_delay -clock core -min -0.04 [all_outputs]
  set_load 0.006 [all_outputs]
}

if {[info exists ::env(BANK_CORNER)]} {
  set c $::env(BANK_CORNER)
  set sc [dict get {typ typ_1p20V_25C slow slow_1p08V_125C fast fast_1p32V_m40C} $c]
  set mc [dict get {typ typ_1p20V_25C slow slow_1p08V_125C fast fast_1p32V_m55C} $c]
  read_liberty $l/lib/sg13g2_stdcell_$sc.lib
  read_liberty $m/lib/${ram}_$mc.lib
  read_db routed.odb
  constraints
  set_propagated_clock [all_clocks]
  read_spef raw.spef
  if {[info exists ::env(BANK_PROFILE)]} {
    set p $::env(BANK_PROFILE)
    read_vcd -scope silicon_bank_tb/dut $p.vcd
    report_power -digits 8 > $p.power
    report_power -instances [get_cells *] -digits 8 > $p.instances
    # Restore sheet / via resistance from the process LEF before DC analysis.
    # read_db remembers the placement estimator's layer overrides.
    source $p.loads.tcl
    set f [open $p.instances r]
    while {[gets $f line] >= 0} {
      if {[scan $line "%g %g %g %g %s" internal switching leakage total cell] != 5} continue
      if {$cell eq "u_ram"} {
        set_pdnsim_inst_power -inst $cell -power [expr {$macro_dynamic - $internal - $switching}]
      } elseif {[info exists extra($cell)]} {
        set_pdnsim_inst_power -inst $cell -power [expr {$extra($cell)}]
      }
    }
    close $f
    set_pdnsim_net_voltage -net VDD -voltage 1.2
    set_pdnsim_net_voltage -net VSS -voltage 0.0
    foreach rail {VDD VSS} {
      analyze_power_grid -net $rail -vsrc $rail.src -voltage_file $p.$rail.csv
      write_pg_spice -net $rail -vsrc $rail.src $p.$rail.sp
    }
    exit
  }
  report_parasitic_annotation -report_unannotated
  check_setup -verbose
  if {$c eq "typ"} {
    foreach rail {VDD VSS} {
      if {[catch {check_power_grid -net $rail -error_file $rail.rpt} msg]} {puts "GRID_ERROR $rail $msg"}
    }
    check_antennas -report_file antenna.rpt
  }
  report_clock_skew -digits 5
  report_checks -path_delay min_max -format full_clock_expanded -fields {slew capacitance} -digits 6
  foreach mode {min max} {
    report_checks -path_delay $mode -group_count 1000 -endpoint_count 1 -format json > $c.$mode.json
    report_worst_slack -$mode -digits 5
  }
  report_check_types -max_slew -max_capacitance -min_pulse_width -min_period -digits 5
  report_check_types -max_slew -max_capacitance -min_pulse_width -min_period -violators -digits 5 > $c.violators
  exit
}
read_lef $l/lef/sg13g2_tech.lef
read_lef -library $l/lef/sg13g2_stdcell.lef
read_lef -library $m/lef/$ram.lef
read_liberty $l/lib/sg13g2_stdcell_typ_1p20V_25C.lib
read_liberty $m/lib/${ram}_typ_1p20V_25C.lib
read_verilog mapped.v
link_design $top
set rows $::env(BANK_ROWS)
set shift [expr {3.78*(15-$rows)}]
initialize_floorplan -site CoreSite -die_area [list 0 0 810.24 [expr {196.56-$shift}]] \
  -core_area [list 7.68 7.56 802.56 [expr {189.00-$shift}]]
source $platform/make_tracks.tcl
source $platform/setRC.tcl
constraints
set block [ord::get_db_block]
set inst [$block findInst u_ram]
$inst setOrient R0
$inst setLocation 12880 [expr {round(68040-1000*$shift)}]
$inst setPlacementStatus FIRM
cut_rows -halo_width_x 1.2 -halo_width_y 2.4
add_global_connection -net VDD -inst_pattern {.*} -pin_pattern {^(VDD|VDD!|VDDARRAY!)$} -power
add_global_connection -net VSS -inst_pattern {.*} -pin_pattern {^(VSS|VSS!)$} -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name stdcell -voltage_domains CORE -pins {Metal4 Metal5}
add_pdn_ring -grid stdcell -layers {Metal4 Metal5} -widths 1.44 -spacings 1.0 -core_offsets 1.8
add_pdn_stripe -grid stdcell -layer Metal1 -width 0.44 -pitch 7.56 -offset 0 -followpins
add_pdn_stripe -grid stdcell -layer Metal4 -width 1.44 -pitch 38.40 -spacing 4.8 -offset 5.76 -extend_to_core_ring
add_pdn_stripe -grid stdcell -layer Metal5 -width 1.68 -pitch 26.88 -spacing 4.2 -offset 2.52 -extend_to_core_ring
add_pdn_connect -grid stdcell -layers {Metal1 Metal4}
add_pdn_connect -grid stdcell -layers {Metal4 Metal5}
define_pdn_grid -name mem -macro -voltage_domains CORE -default -grid_over_pg_pins -halo {2 2 2 2}
add_pdn_connect -grid mem -layers {Metal4 Metal5}
pdngen
set_routing_layers -signal Metal2-Metal5 -clock Metal3-Metal5
proc bottom_pin {name x} {
  set x [expr {0.48*round($x/0.48)}]
  place_pin -pin_name $name -layer Metal2 -location [list $x 0] -force_to_die_boundary
}
for {set i 0} {$i < 64} {incr i} {
  set center [expr {16.3 + 11.24*$i + ($i>=32 ? 69.52 : 0)}]
  foreach group {wdata wmask rdata} offset {-2.4 0 2.4} {
    bottom_pin [format {%s[%d]} $group $i] [expr {$center + $offset}]
  }
}
set x 382
foreach name {addr[0] addr[1] addr[2] addr[3] write valid clk rst_n rvalid addr[4] addr[5] addr[6] addr[7]} {
  bottom_pin $name $x
  incr x 4
}
write_def floor.def
global_placement -density [expr {0.36*15/$rows}] -bin_grid_count 64
estimate_parasitics -placement
repair_design -max_wire_length 240
detailed_placement
check_placement -verbose
clock_tree_synthesis -root_buf sg13g2_buf_16 -buf_list {sg13g2_buf_8 sg13g2_buf_4 sg13g2_buf_2} -sink_clustering_enable -sink_clustering_size 10 -obstruction_aware -balance_levels
repair_clock_nets -max_wire_length 240
set_propagated_clock [all_clocks]
estimate_parasitics -placement
repair_timing -setup
repair_timing -hold -hold_margin 0.08 -max_buffer_percent 70
detailed_placement
check_placement -verbose
global_connect
write_def placed.def
write_db placed.odb
global_route -guide_file bank.guide -congestion_iterations 25
estimate_parasitics -global_routing
report_worst_slack -max
report_worst_slack -min
write_db global.odb
detailed_route -output_drc bank.drc -output_maze bank.maze -verbose 1 -droute_end_iter 16
if {![design_is_routed]} { error "Not fully routed" }
write_def routed.def
write_verilog routed.v
write_db routed.odb
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file $t/openrcx/IHP_rcx_patterns.rules -coupling_threshold 0.0
write_spef raw.spef
report_design_area
