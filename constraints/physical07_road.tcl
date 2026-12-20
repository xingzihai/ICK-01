# Two independent runs. Tile routing exercises TritonRoute on the two launch banks.
# The long profile imports the full-length custom DEF for independent OpenRCX.
read_lef [file join $::env(TECHDIR) NangateOpenCellLibrary.tech.lef]
read_lef [file join $::env(TECHDIR) NangateOpenCellLibrary.macro.mod.lef]
read_liberty $::env(ICK_LIB)
set job $::env(ICK_JOB)
if {$job == "tile"} {
  read_verilog tile.v
  link_design tile
  initialize_floorplan -site FreePDK45_38x28_10R_NP_162NW_34O \
    -die_area {0 0 19 21} -core_area {1.14 1.4 17.86 19.6}
  foreach {lo hi xp yp} {1 3 0.19 0.14 4 6 0.28 0.28 7 8 0.8 0.8 9 10 1.6 1.6} {
    for {set l $lo} {$l<=$hi} {incr l} {
      make_tracks metal$l -x_offset 0.095 -x_pitch $xp -y_offset 0.07 -y_pitch $yp
    }
  }
  create_clock -name core -period 4 [get_ports clk]
  set_input_transition 0.050 [get_ports {a_* mask_*}]
  set_load 66.5 [get_ports b0_*]
  set_load 29 [get_ports b3_*]
  set_wire_rc -signal -layer metal3
  set_wire_rc -clock -layer metal5
  add_global_connection -net VDD -inst_pattern {.*} -pin_pattern {^VDD$} -power
  add_global_connection -net VSS -inst_pattern {.*} -pin_pattern {^VSS$} -ground
  global_connect
  set_voltage_domain -name CORE -power VDD -ground VSS
  define_pdn_grid -name core_grid -voltage_domains CORE
  add_pdn_stripe -grid core_grid -layer metal1 -width 0.17 -pitch 2.8 -offset 0 -followpins
  add_pdn_stripe -grid core_grid -layer metal4 -width 0.28 -pitch 7.84 -spacing 1.12 -offset 1.12
  add_pdn_stripe -grid core_grid -layer metal7 -width 0.8 -pitch 12.8 -spacing 2.4 -offset 2.4
  add_pdn_connect -grid core_grid -layers {metal1 metal4}
  add_pdn_connect -grid core_grid -layers {metal4 metal7}
  pdngen
  set_routing_layers -signal metal2-metal7 -clock metal4-metal7
  place_pins -hor_layers metal3 -ver_layers metal4
  global_placement -density 0.48
  detailed_placement
  check_placement -verbose
  write_def tile_placed.def
  global_route -guide_file tile.guide -congestion_iterations 30
  detailed_route -output_drc tile.drc -output_maze tile.maze -verbose 0
  if {![design_is_routed]} {error "incomplete tile"}
  write_verilog tile_routed.v
} elseif {$job=="long"} {
  read_def slice.def
  check_placement -verbose
  if {![design_is_routed]} {error "incomplete slice"}
} else {
  error "unknown profile"
}
write_def ${job}_routed.def
define_process_corner -ext_model_index 0 X
extract_parasitics -ext_model_file [file join $::env(TECHDIR) rcx_patterns.rules] -coupling_threshold 0.0
write_spef ${job}_raw.spef
puts "PHYSICAL07_COMPLETE $job"
