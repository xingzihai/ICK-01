read_liberty $::env(ICK_LIB)
read_verilog netlist.v
link_design ick_projection
set period_ns $::env(ICK_PERIOD)
read_sdc $::env(ICK_SDC)
puts "PORTS [llength $data_inputs] [llength [all_outputs]]"
puts "CHECK_SETUP_BEGIN"
check_setup -verbose
puts "CHECK_SETUP_END"
puts "MAX_BEGIN"
report_checks -path_delay max -digits 5 -fields {capacitance slew} -no_line_splits
puts "MAX_END"
puts "MIN_BEGIN"
report_checks -path_delay min -digits 5 -fields {capacitance slew} -no_line_splits
puts "MIN_END"
puts "WORST_ENDPOINTS"
report_checks -path_delay max -group_count 8 -format summary -digits 5
report_tns -digits 5
puts "SLEW_BEGIN"
report_check_types -max_transition -all_violators -digits 5 -no_line_splits
puts "SLEW_END"
puts "DONE"
