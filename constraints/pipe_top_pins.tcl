# A 168 um channel between lane pairs carries two 128-bit results.
for {set lane 0} {$lane < 8} {incr lane} {
    set x [expr {($lane%4)*2952}]
    set side [expr {$lane < 4 ? "bottom" : "top"}]
    foreach half {0 1} {
        set names {}
        for {set i 0} {$i<128} {incr i} {
            lappend names [format {out_data[%d]} [expr {$lane*256+$half*128+$i}]]
        }
        set base_x [expr {$x+($half ? 2742 : 24)}]
        set_io_pin_constraint -pin_names $names -region $side:$base_x-[expr {$base_x+186}]
    }
    foreach {signals a b} {
        {w_data 96 out_row 4 out_valid 1 out_ready 1 out_last 1} 224 390
        {w_scale 16} 2510 2668
    } {
        set names {}
        foreach {name width} $signals {
            for {set i 0} {$i<$width} {incr i} {
                lappend names [format {%s[%d]} $name [expr {$lane*$width+$i}]]
            }
        }
        set_io_pin_constraint -pin_names $names -region $side:[expr {$x+$a}]-[expr {$x+$b}]
    }
    set names {}
    foreach {name width} {
        w_epoch 32 w_tile 32 w_seq 12 w_fault 4
        w_valid 1 w_slot 1 w_last 1 w_ok 1 w_ready 1
        out_tile 32 
        cmd_tile 32 cmd_mask 1 cmd_slot 1 failed 1
    } {
        for {set i 0} {$i < $width} {incr i} {
            lappend names [format {%s[%d]} $name [expr {$lane*$width+$i}]]
        }
    }
    set_io_pin_constraint -pin_names $names -region $side:[expr {$x+405}]-[expr {$x+2490}]
}
set group(left) {}
set group(right) {}
for {set i 0} {$i<1280} {incr i} {
    set side [expr {($i/64)%10 < 5 ? "left" : "right"}]
    set name [expr {$i<1024 ? "a_data" : "a_scale"}]
    lappend group($side) [format {%s[%d]} $name [expr {$i%1024}]]
}
foreach side {left right} {
    set_io_pin_constraint -pin_names $group($side) -region $side:3020-3935
}
# Bring common controls to the middle strip. Keep them off the result channels.
region {clk rst_n scan_enable allow_read a_valid a_ready a_epoch* a_window* a_count* a_seq* a_last a_ok a_fault*} right:2770-3000
region {cmd_window* cmd_epoch* cmd_valid cmd_ready cmd_count*} left:2770-3000
region {busy fault* group_commit out_wave* out_epoch* out_window* out_mask*} left:3945-4180
