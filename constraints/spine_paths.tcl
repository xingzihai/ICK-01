# Functional timing under the same propagated clock and IO constraints.
source $::env(CON8)/pipe_common.tcl
read_db global.odb
libs $::env(CORNER)
budget
set_propagated_clock [all_clocks]
estimate_parasitics -global_routing
proc probe {name endpoints {through {}}} {
    if {![llength $endpoints]} {error "empty endpoints for $name"}
    foreach kind {max min} {
        puts "CHECK $name $kind"
        if {[llength $through]} {
            report_checks -to $endpoints -through $through -path_delay $kind -digits 5
        } else {
            report_checks -to $endpoints -path_delay $kind -digits 5
        }
        puts FINISHED
    }
}
foreach pin {acquire issue release_lock publish w_valid} {
    set ends [get_pins cluster*.lane/$pin]
    if {[llength $ends] != 8} {error "wrong lane count $pin"}
    probe $pin $ends
}
probe w_ready [get_ports w_ready*]
probe tag [get_pins cluster*.lane/cmd_tile*]
if {$::env(SPLIT)} {
    set enables [get_pins split*.*/B]
    if {[llength $enables] != 2560} {error "isolation count [llength $enables]"}
    probe isolation [get_pins cluster*.lane/source*] $enables
}
puts PROBES_DONE
