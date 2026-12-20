read_liberty $::env(ICK_LIB)
foreach name {fakeram45_1024x32 fakeram45_256x16 fakeram45_128x256} {
  read_liberty [file join $::env(ICK_MEMDIR) "$name.lib"]
}
read_verilog fixed.v
link_design ick_shared_array
puts [llength [all_inputs]]
puts [llength [all_outputs]]
set period_ns 4.0
create_clock -name core -period $period_ns [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
set data_inputs [get_ports {rst_n w_valid* w_slot* w_last* w_ok* w_epoch* w_tile* w_seq* w_data* w_scale* a_valid a_epoch* a_window* a_count* a_seq* a_last a_ok a_data* a_scale* cmd_valid cmd_mask* cmd_slot* cmd_epoch* cmd_window* cmd_tile* cmd_count* allow_read out_ready*}]
puts [llength $data_inputs]
set_input_delay -clock core -max 0.400 $data_inputs
set_input_delay -clock core -min 0.080 $data_inputs
set_output_delay -clock core -max 0.400 [all_outputs]
set_output_delay -clock core -min -0.030 [all_outputs]
set_input_transition 0.050 $data_inputs
set_load 3.898 [all_outputs]
puts CHECK
check_setup -verbose
puts PORTS
foreach mode {max min} {
 puts "PATH all $mode"
 report_checks -path_delay $mode -digits 7 -no_line_splits
 puts "PATH rst_n $mode"
 report_checks -from [get_ports rst_n] -path_delay $mode -digits 7 -no_line_splits
 foreach name {advance step wave_done run w_read a_read} {
  puts "PATH $name $mode"
  report_checks -through [get_pins control/$name] -path_delay $mode -digits 7 -no_line_splits
 }
}
puts SLEW
report_check_types -max_transition -all_violators -digits 7 -no_line_splits
puts RAM
foreach pin [get_pins -hierarchical {*/addr_in* */wd_in* */ce_in */we_in */rd_out*}] {
  set v [lindex [$pin vertices] 0]
  set rise [lindex [$v slews rise] 1]
  set fall [lindex [$v slews fall] 1]
  puts "RAM [get_full_name $pin] [expr {max($rise,$fall)*1e9}]"
}
puts DONE
