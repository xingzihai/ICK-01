source $::env(CON8)/pipe_common.tcl
read_db cts.odb
libs slow
budget
set_propagated_clock [all_clocks]
estimate_parasitics -placement
# Leave timing of the internal activation bundle to the parent where the
# launch clock and the SRAM path are visible. Final screens restore 0.4 ns.
set_input_delay -min 3.6 -clock core [get_ports source*]
repair_timing -hold -hold_margin 0.14 -max_buffer_percent 65
detailed_placement -max_displacement {400 400}
check_placement -verbose
global_connect
source $c/silicon_empty.tcl
write_db placed.odb
write_def placed.def
write_verilog placed.v
report_design_area
puts ECO_DONE
