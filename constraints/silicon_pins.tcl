# Two edges feed the shared activation strip, 640 bits per side.
# Place W DMA and the output channel for each lane in its own column.
proc column_pins {names region} {
    if {![llength $names]} {error "empty IO group"}
    set_io_pin_constraint -pin_names $names -region $region
}
for {set lane 0} {$lane < 8} {incr lane} {
    set group {}
    foreach {name width} {
        w_data 96 w_scale 16 w_epoch 32 w_tile 32 w_seq 12 w_fault 4
        w_valid 1 w_slot 1 w_last 1 w_ok 1 w_ready 1
        out_data 256 out_tile 32 out_row 4 out_valid 1 out_ready 1 out_last 1
        cmd_tile 32 cmd_mask 1 cmd_slot 1 failed 1
    } {
        for {set i 0} {$i < $width} {incr i} {
            lappend group [format {%s[%d]} $name [expr {$lane*$width+$i}]]
        }
    }
    set x [expr {($lane%4)*2784}]
    set side [expr {$lane < 4 ? "bottom" : "top"}]
    column_pins $group $side:[expr {$x+250}]-[expr {$x+2534}]
}
unset group
set group(left) {}
set group(right) {}
for {set i 0} {$i<1280} {incr i} {
    set side [expr {($i/64)%10 < 5 ? "left" : "right"}]
    set name [expr {$i<1024 ? "a_data" : "a_scale"}]
    lappend group($side) [format {%s[%d]} $name [expr {$i%1024}]]
}
foreach side {left right} {
    column_pins $group($side) $side:2770-4034
}
