proc region {patterns side} {
    set_io_pin_constraint -pin_names [lmap p [get_ports $patterns] {get_property $p name}] -region $side
}
if {$part eq "lane"} {
    for {set i 0} {$i<8} {incr i} {
        set names {}
        foreach {offset width} {0 128 1024 32} {
            for {set k 0} {$k < $width} {incr k} {
                lappend names [format {source[%d]} [expr {$offset+$i*$width+$k}]]
            }
        }
        set start [expr {$i<4 ? 182+261*$i : 2784-420-261*($i-4)}]
        set_io_pin_constraint -pin_names $names -region top:$start-[expr {$start+238}]
    }
    foreach side {left right} {
        set names {}
        for {set k 0} {$k<128} {incr k} {
            lappend names [format {data[%d]} [expr {$k+($side eq "left" ? 0 : 128)}]]
        }
        set_io_pin_constraint -pin_names $names -region $side:1510-2510
    }
    region {row* valid last_row sink_ready} left:1200-1380
    region {w_data*} left:410-1050
    region {w_scale*} right:410-1050
    region {w_epoch* w_tile* w_seq* w_fault* w_valid w_ok w_last w_slot w_ready cmd_tile* cmd_slot} bottom:80-2700
    region {clk rst_n scan_enable acquire release_lock cmd_epoch* issue publish mask* locked checked drained error*} top:1220-1560
} else {
    source $c/pipe_top_pins.tcl
}
