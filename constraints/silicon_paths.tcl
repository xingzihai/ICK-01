# Critical register boundaries only, independent of the external I/O budget.
source $::env(CON8)/silicon_common.tcl
read_db global.odb
libs $::env(CORNER)
budget
set_propagated_clock [all_clocks]
estimate_parasitics -global_routing
set act [get_cells {activations.*.u}]
set w [get_cells {*.store.bank*}]
set p [get_cells {*.lane.lo *.lane.hi}]
set g [get_pins {*.icg/GATE}]
set regs [get_cells -filter {ref_name =~ sg13g2_df*} *]
puts "MEMBERS [llength $act] [llength $w] [llength $p] [llength $g] [llength $regs]"
proc path {name from to} {
    foreach kind {max min} {
        puts "CHECK $name $kind"
        report_checks -from $from -to $to -path_delay $kind -digits 5 -fields {slew capacitance fanout}
        puts FINISHED
    }
}
path activation $act $p
path weight $w $p
path control $regs $regs
path gate [concat $regs [all_inputs]] $g
path act_addr $regs $act
path weight_addr $regs $w
path interlock $p $regs
puts PATHS_DONE
