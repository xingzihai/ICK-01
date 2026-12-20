source $::env(CON8)/pipe_common.tcl
read_db global.odb
libs $::env(CORNER)
budget
set_propagated_clock [all_clocks]
estimate_parasitics -global_routing
proc path {name from to} {
    foreach kind {max min} {
        puts "CHECK $name $kind"
        report_checks -from $from -to $to -path_delay $kind -digits 5 -fields {slew capacitance fanout}
        puts FINISHED
    }
}
set regs [get_cells -filter {ref_name =~ sg13g2_df*} *]
path control $regs $regs
if {$part eq "lane"} {
    set w [get_cells {store.bank*}]
    set p [get_cells {lo hi}]
    set g [get_pins {*.icg/GATE}]
    puts "MEMBERS [llength $w] [llength $p] [llength $g] [llength $regs]"
    path response $w $regs
    path to_pe $regs $p
    path gate [concat $regs $p [all_inputs]] $g
    path weight_addr $regs $w
    path interlock $p $regs
    path write [get_ports {w_*}] $w
    path source [get_ports {source*}] $regs
} else {
    set a [get_cells {activations.*.u}]
    set p [get_cells {cluster*.lane}]
    puts "MEMBERS [llength $a] [llength $p] [llength $regs]"
    path activation $a $p
    path act_addr $regs $a
    path admission [get_ports {cmd_*}] $p
    path broadcast $regs $p
    path barrier $p $regs
    path dma [get_ports {w_*}] $p
}
puts PATHS_DONE
