read_liberty $::env(ICK_LIB)
read_verilog slice.v
link_design slice07
create_clock -name core -period 4 [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
set data [get_ports a_*]
set mask [get_ports mask_*]
set ends [all_outputs]
set_input_delay -clock core -max 0.400 [get_ports {a_* mask_*}]
set_input_delay -clock core -min 0.080 [get_ports {a_* mask_*}]
set_output_delay -clock core -max 0.400 $ends
set_output_delay -clock core -min -0.030 $ends
set_input_transition 0.050 [get_ports {a_* mask_*}]
set_load 3.898 $ends
read_spef $::env(ICK_SPEF)
puts CHECK
check_setup -verbose
foreach mode {max min} {
  foreach role {data enable mask} {
    if {$role=="data"} {set starts $data; set targets $ends}
    if {$role=="enable"} {set starts [get_pins ff*/CK]; set targets $ends}
    if {$role=="mask"} {set starts $mask; set targets [get_pins ff*/D]}
    puts "PATH $role $mode"
    report_checks -path_delay $mode -from $starts -to $targets -group_count 1 -digits 7 -fields {capacitance slew} -no_line_splits
    puts SUMMARY
    report_checks -path_delay $mode -from $starts -to $targets -group_count 130 -endpoint_count 1 -format summary -digits 7 -no_line_splits
  }
}
puts LOADS
set corner [sta::cmd_corner]
foreach net [get_nets *] {
    set cap [expr {max([$net capacitance rise $corner max],[$net capacitance fall $corner max])}]
    puts "LOAD [get_full_name $net] [sta::capacitance_sta_ui $cap]"
}
foreach pin [sta::pin_slew_limit_violations NULL max] {
  puts "VIOL [get_full_name $pin]"
}
puts "DONE"
