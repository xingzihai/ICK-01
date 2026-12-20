# 2026-12-20 ICK-01. Bound the area cost of data delay repair.
# Same clock uncertainty and external interface contract as final STA.
source $::env(CON8)/pipe_common.tcl
read_db placed.odb
libs slow
budget
set_propagated_clock [all_clocks]
estimate_parasitics -placement
report_worst_slack -max
report_worst_slack -min
# The unconstrained repair attempt exhausted even a 50% allowance.
# Retain the partial placement at the 4% guardrail for measurement.
if {[catch {repair_timing -hold -hold_margin 0.10 -max_buffer_percent 4} reason]} {
    if {![string match "*RSZ-0060*" $reason]} {error $reason}
    puts "HOLD_LIMIT_REACHED $reason"
}
detailed_placement -max_displacement {400 400}
check_placement -verbose
global_connect
estimate_parasitics -placement
report_worst_slack -max
report_worst_slack -min
report_design_area
write_db repaired.odb
file rename -force repaired.odb placed.odb
write_def placed.def
write_verilog placed.v
puts ECO_DONE
