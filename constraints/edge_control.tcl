read_liberty $::env(ICK_LIB)
foreach name {fakeram45_1024x32 fakeram45_256x16 fakeram45_128x256} {
  read_liberty [file join $::env(ICK_MEMDIR) "$name.lib"]
}
read_verilog fixed.v
link_design ick_edge_array
create_clock -name core -period 4.0 [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
set_case_analysis 0 [get_ports scan_enable]
set data_inputs [get_ports {rst_n w_valid* w_slot* w_last* w_ok* w_epoch* w_tile* w_seq* w_data* w_scale* a_valid a_epoch* a_window* a_count* a_seq* a_last a_ok a_data* a_scale* cmd_valid cmd_mask* cmd_slot* cmd_epoch* cmd_window* cmd_tile* cmd_count* allow_read out_ready*}]
puts "IO [llength [all_inputs]] [llength $data_inputs] [llength [all_outputs]]"
set_input_delay -clock core -max 0.400 $data_inputs
set_input_delay -clock core -min 0.080 $data_inputs
set_output_delay -clock core -max 0.400 [all_outputs]
set_output_delay -clock core -min -0.030 [all_outputs]
set_input_transition 0.050 $data_inputs
set_load 3.898 [all_outputs]
set_input_transition 0.050 [get_ports clk]
if {$::env(PROP)} {set_propagated_clock [get_clocks core]}
if {$::env(FACTOR)>0} {source load$::env(FACTOR).tcl}
puts CHECK
check_setup -verbose
puts PORTS
set gates [get_pins -hierarchical */E]
puts "GATES [llength $gates]"
foreach mode {max min} {
  puts "PATH all $mode"
  report_checks -path_delay $mode -digits 7 -no_line_splits -format full_clock_expanded
  foreach pin $gates {
    puts "PATH [get_full_name $pin] $mode"
    report_checks -to $pin -path_delay $mode -digits 7 -no_line_splits -format full_clock_expanded
  }
}
puts NEGATIVE
if {$::env(PROP)} {
 report_checks -path_delay min -slack_max 0 -group_count 30000 -endpoint_count 1 -format summary -digits 7 -no_line_splits
}
puts PULSE
report_check_types -min_pulse_width -min_period -all_violators -digits 7 -no_line_splits
puts GATING
report_check_types -clock_gating_setup -clock_gating_hold -all_violators -digits 7 -no_line_splits
puts SLEW
report_check_types -max_transition -all_violators -digits 7 -no_line_splits
puts LOAD
if {$::env(FACTOR)>0} {
  set corner [sta::cmd_corner]
  foreach name [array names group] {
    foreach net $group($name) {
      set cap [expr {max([$net capacitance rise $corner max],[$net capacitance fall $corner max])}]
      puts "LOAD $name [get_full_name $net] [sta::capacitance_sta_ui $cap]"
    }
  }
}
puts RAM
foreach pin [get_pins -hierarchical {*/addr_in* */wd_in* */ce_in */we_in */rd_out*}] {
  set v [lindex [$pin vertices] 0]
  set rise [lindex [$v slews rise] 1]
  set fall [lindex [$v slews fall] 1]
  puts "RAM [get_full_name $pin] [expr {max($rise,$fall)*1e9}]"
}
puts DONE
