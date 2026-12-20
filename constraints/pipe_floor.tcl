source $::env(CON8)/pipe_common.tcl
read_lef $sc/lef/sg13g2_tech.lef
read_lef -library $sc/lef/sg13g2_stdcell.lef
foreach m $models {
    read_lef -library $sr/lef/RM_IHPSG13_1P_${m}_c2_bm_bist.lef
}
read_lef -library partition.lef
libs typ
read_verilog netlist.v
if {$part eq "lane"} {
    link_design ick_pipe_lane
    initialize_floorplan -site CoreSite -die_area {0 0 2784 2903.04} -core_area {10.56 11.34 2773.44 2891.70}
} else {
    link_design ick_pipe_array
    initialize_floorplan -site CoreSite -die_area {0 0 11808 6955.2} -core_area {20.16 22.68 11787.84 6932.52}
}
source $pd/make_tracks.tcl
budget
set block [ord::get_db_block]
set count 0
foreach inst [$block getInsts] {
    if {![[$inst getMaster] isBlock]} continue
    set name [string map [list "\\" ""] [$inst getName]]
    set h [expr {[[$inst getMaster] getHeight]/1000.0}]
    set orient R0
    if {$name eq "lo" || $name eq "hi"} {
        set x [expr {$name eq "lo" ? 144 : 1526.4}]
        set y 1557
        if {$name eq "hi"} {set orient MY}
    } elseif {[regexp {^store\.bank\[(0|1)\]\.(.*)$} $name tmp slot end]} {
        if {$end eq "scale_ram"} {
            set x 1281.6
            set y [expr {30.24+373.38*$slot}]
            set orient MX
        } elseif {[regexp {^page\[(0|1)\]\.(narrow|wide)$} $end tmp page side]} {
            set x [expr {$slot ? ($side eq "wide" ? 1547.52 : 2346.24) : ($side eq "wide" ? 40.32 : 836.64)}]
            set y [expr {57+730*$page}]
            if {!$page} {set orient MX}
        } else {error $name}
    } elseif {[regexp {^cluster\[([0-7])\]\.lane$} $name tmp id]} {
        set x [expr {84+2952*($id%4)}]
        set y 98.28
        if {$id>=4} {set orient MX; set y [expr {6955.2-$y-$h}]}
    } elseif {[regexp {^activations\.(scale|code)\[([0-9]+)\]\.u$} $name tmp bus id]} {
        set idx [expr {$id+($bus eq "scale" ? 16 : 0)}]
        set x [expr {198+1180.8*($idx%10)}]
        set y 3326.4
        if {$idx>=10} {set orient MX; set y [expr {6955.2-$y-$h}]}
    } else {error "unplaced $name"}
    $inst setOrient $orient
    $inst setLocation [expr {round(1000*$x)}] [expr {round(1000*$y)}]
    $inst setPlacementStatus FIRM
    incr count
    puts "MACRO $name $x $y [$inst getOrient]"
}
if {$count!=($part eq "lane" ? 12 : 28)} {error "unexpected macro count"}
cut_rows -halo_width_x 5.76 -halo_width_y 7.56
add_global_connection -net VDD -inst_pattern {.*} -pin_pattern {^(VDD|VDD!|VDDARRAY!)$} -power
add_global_connection -net VSS -inst_pattern {.*} -pin_pattern {^(VSS|VSS!)$} -ground
global_connect
set_voltage_domain -name CORE -power VDD -ground VSS
if {$part eq "lane"} {
    define_pdn_grid -name grid -voltage_domains CORE -pins {TopMetal1}
    add_pdn_stripe -grid grid -layer TopMetal1 -width 3.28 -pitch 131.2 -offset 13.12
} else {
    define_pdn_grid -name grid -voltage_domains CORE -pins {TopMetal1 TopMetal2}
    add_pdn_ring -grid grid -layers {TopMetal1 TopMetal2} -widths 5.0 -spacings 2.0 -core_offsets 4.5
    add_pdn_stripe -grid grid -layer TopMetal1 -width 3.28 -pitch 131.2 -offset 13.12 -extend_to_core_ring
    add_pdn_stripe -grid grid -layer TopMetal2 -width 4.0 -pitch 128 -offset 32 -extend_to_core_ring
    add_pdn_connect -grid grid -layers {TopMetal1 TopMetal2}
}
add_pdn_stripe -grid grid -layer Metal1 -width 0.44 -pitch 7.56 -offset 0 -followpins
add_pdn_stripe -grid grid -layer Metal4 -width 1.44 -pitch 96 -offset 5.76
add_pdn_stripe -grid grid -layer Metal5 -width 1.68 -pitch 30.24 -spacing 4.2 -offset 7.14
add_pdn_connect -grid grid -layers {Metal1 Metal4}
add_pdn_connect -grid grid -layers {Metal4 Metal5}
add_pdn_connect -grid grid -layers {Metal5 TopMetal1}
define_pdn_grid -name blocks -macro -voltage_domains CORE -default -grid_over_pg_pins -halo {3 3 3 3}
add_pdn_connect -grid blocks -layers {Metal4 Metal5}
add_pdn_connect -grid blocks -layers {Metal5 TopMetal1}
if {$part eq "fabric"} {add_pdn_connect -grid blocks -layers {TopMetal1 TopMetal2}}
pdngen
source $c/pipe_pins.tcl
place_pins -hor_layers Metal3 -ver_layers Metal2
write_def floor.def
write_db floor.odb
puts FLOOR_DONE
