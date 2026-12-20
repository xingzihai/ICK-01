source $::env(CON8)/silicon_common.tcl
read_lef $sc/lef/sg13g2_tech.lef
read_lef -library $sc/lef/sg13g2_stdcell.lef
foreach m $models {
    read_lef -library $sr/lef/RM_IHPSG13_1P_${m}_c2_bm_bist.lef
}
read_lef -library partition.lef
libs typ
read_verilog netlist.v
link_design ick_silicon_array
initialize_floorplan -site CoreSite -die_area {0 0 11136 6804} -core_area {20.16 22.68 11115.84 6781.32}
source $pd/make_tracks.tcl
budget
set block [ord::get_db_block]
set count 0
foreach inst [$block getInsts] {
    if {![[$inst getMaster] isBlock]} continue
    set name [string map [list "\\" ""] [$inst getName]]
    set h [expr {[[$inst getMaster] getHeight]/1000.0}]
    set flip 0
    if {[regexp {^cluster\[([0-7])\]\.lane\.(.*)$} $name all lane suffix2]} {
        set upper [expr {$lane>=4}]
        set x [expr {2784*($lane%4)}]
        if {$suffix2 eq "lo" || $suffix2 eq "hi"} {
            incr x [expr {$suffix2 eq "lo" ? 144 : 1584}]
            set y 1557
        } elseif {[regexp {^store\.bank\[(0|1)\]\.(.*)$} $suffix2 tmp slot end]} {
            if {$end eq "scale_ram"} {
                incr x 1274
                set y [expr {240+760*$slot}]
                if {[info exists ::local_pins] && !$upper && $slot} {set y 1000.84}
                set flip [expr {!$slot}]
            } elseif {[regexp {^page\[(0|1)\]\.(narrow|wide)$} $end tmp page side]} {
                incr x [expr {40+1494*$slot+($side eq "wide" ? 0 : 812)}]
                set y [expr {57+730*$page}]
                set flip [expr {!$page}]
            } else {error $name}
        } else {error $name}
    } elseif {[regexp {^activations\.(scale|code)\[([0-9]+)\]\.u$} $name tmp bus id]} {
        set idx [expr {$id+($bus eq "scale" ? 16 : 0)}]
        set upper [expr {$idx>=10}]
        set x [expr {168+1110*($idx%10)}]
        set y 3116
    } else {error "unplaced $name"}
    if {$upper} {
        set y [expr {6804-$y-$h}]
        set flip [expr {!$flip}]
    }
    $inst setOrient [expr {$flip ? "MX" : "R0"}]
    $inst setLocation [expr {round(1000*$x)}] [expr {round(1000*$y)}]
    $inst setPlacementStatus FIRM
    incr count
    puts "MACRO $name $x $y [$inst getOrient]"
}
if {$count!=116} {error "expected 116 blocks"}
cut_rows -halo_width_x 5.76 -halo_width_y 7.56
add_global_connection -net VDD -inst_pattern {.*} -pin_pattern {^(VDD|VDD!|VDDARRAY!)$} -power
add_global_connection -net VSS -inst_pattern {.*} -pin_pattern {^(VSS|VSS!)$} -ground
global_connect
write_db macros.odb
set_voltage_domain -name CORE -power VDD -ground VSS
define_pdn_grid -name grid -voltage_domains CORE -pins {TopMetal1 TopMetal2}
add_pdn_ring -grid grid -layers {TopMetal1 TopMetal2} -widths 5.0 -spacings 2.0 -core_offsets 4.5
add_pdn_stripe -grid grid -layer Metal1 -width 0.44 -pitch 7.56 -offset 0 -followpins
add_pdn_stripe -grid grid -layer Metal4 -width 1.44 -pitch 96 -offset 5.76
set stripe_offset [expr {[info exists ::local_pins] ? 7.14 : 6.72}]
add_pdn_stripe -grid grid -layer Metal5 -width 1.68 -pitch 30.24 -spacing 4.2 -offset $stripe_offset
add_pdn_stripe -grid grid -layer TopMetal1 -width 3.28 -pitch 131.2 -offset 13.12 -extend_to_core_ring
add_pdn_stripe -grid grid -layer TopMetal2 -width 4.0 -pitch 128 -offset 24 -extend_to_core_ring
add_pdn_connect -grid grid -layers {Metal1 Metal4}
add_pdn_connect -grid grid -layers {Metal4 Metal5}
add_pdn_connect -grid grid -layers {Metal5 TopMetal1}
add_pdn_connect -grid grid -layers {TopMetal1 TopMetal2}
define_pdn_grid -name blocks -macro -voltage_domains CORE -default -grid_over_pg_pins -halo {3 3 3 3}
add_pdn_connect -grid blocks -layers {Metal4 Metal5}
add_pdn_connect -grid blocks -layers {Metal5 TopMetal1}
pdngen
write_db power.odb
if {[info exists ::local_pins]} {
    source $c/silicon_pins.tcl
} else {
    set_io_pin_constraint -pin_names [lmap pin [get_ports {a_data* a_scale*}] {get_property $pin name}] -region left:2630-4160
}
place_pins -hor_layers Metal3 -ver_layers Metal2
write_def floor.def
write_db floor.odb
puts FLOOR_DONE
