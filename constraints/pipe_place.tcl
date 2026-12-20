source $::env(CON8)/pipe_common.tcl
read_db floor.odb
libs typ
budget
set density [expr {$part eq "lane" ? 0.17 : 0.08}]
set bins [expr {$part eq "lane" ? 128 : 256}]
global_placement -density $density -bin_grid_count $bins -overflow 0.13 -initial_place_max_iter 12
estimate_parasitics -placement
write_db rough.odb
repair_design -max_wire_length 1100
detailed_placement -max_displacement {400 400}
check_placement -verbose
estimate_parasitics -placement
write_db base.odb
report_design_area
clock_tree_synthesis -root_buf sg13g2_buf_16 -buf_list {sg13g2_buf_8 sg13g2_buf_16} -sink_clustering_enable -sink_clustering_size 12 -obstruction_aware -balance_levels
repair_clock_nets -max_wire_length 1050
set_propagated_clock [all_clocks]
estimate_parasitics -placement
report_worst_slack -max
report_worst_slack -min
write_db cts.odb
detailed_placement -max_displacement {400 400}
check_placement -verbose
global_connect
source $c/silicon_empty.tcl
write_db placed.odb
write_def placed.def
write_verilog placed.v
report_checks -path_delay max -digits 5
report_checks -path_delay min -digits 5
report_design_area
puts PART_PLACED
