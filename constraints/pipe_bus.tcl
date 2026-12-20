# Raw pin and wire capacitance in F, independent of switching assumptions.
if {$::env(PART) eq "fabric"} {
    source $::env(CON8)/pipe_common.tcl
} else {
    set ::env(T8) $::env(SILICON)
    source $::env(CON8)/silicon_common.tcl
}
read_db global.odb
libs typ
budget
set_propagated_clock [all_clocks]
estimate_parasitics -global_routing
set fp [open $::env(CAPS) w]
set corner [sta::cmd_corner]
foreach net [get_nets *] {
    if {[$net is_ground] || [$net is_power]} continue
    puts $fp "[get_property $net name]\t[$net pin_capacitance $corner max]\t[$net wire_capacitance $corner max]"
}
close $fp
puts CAPS_DONE
