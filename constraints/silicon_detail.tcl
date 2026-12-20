read_db global.odb
read_liberty $::env(SC)/lib/sg13g2_stdcell_typ_1p20V_25C.lib
source $::env(PDK8)/setRC.tcl
source $::env(CON8)/silicon_empty.tcl
set_routing_layers -signal Metal2-Metal5 -clock Metal3-Metal5
detailed_route -output_drc pe.drc -output_maze pe.maze -drc_report_iter_step 3 -verbose 1
if {![design_is_routed]} {error "unrouted PE"}
write_db detailed.odb
write_def detailed.def
write_verilog detailed.v
write_abstract_lef -bloat_occupied_layers physical.lef
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file $::env(PDK8)/catalog/ihp-sg13g2/libs.tech/librelane/openrcx/IHP_rcx_patterns.rules -coupling_threshold 0.0
write_spef pe.spef
puts PE_DETAIL_DONE
