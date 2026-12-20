source $::env(CON8)/silicon_common.tcl
if {[info exists ::env(LOCAL_ROUTING)]} {
    read_db placed.odb
} else {
    read_db ../fabric/placed.odb
}
libs typ
budget
set_propagated_clock [all_clocks]
set_global_routing_layer_adjustment Metal2-Metal5 0.05
global_route -guide_file fabric.guide -congestion_report_file overflow.rpt -congestion_iterations 0 -allow_congestion -verbose
write_db global.odb
write_def global.def
estimate_parasitics -global_routing
report_checks -path_delay max -digits 5
report_checks -path_delay min -digits 5
report_design_area
puts FABRIC_GR_DONE
