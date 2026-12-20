source $::env(CON8)/pipe_common.tcl
read_db ../fabric/placed.odb
libs typ
budget
set_propagated_clock [all_clocks]
set block [ord::get_db_block]
set f [open moves.txt]
set count 0
while {[gets $f line] >= 0} {
    lassign $line name x y
    set inst [$block findInst $name]
    if {![string match "sg13g2_buf_*" [[$inst getMaster] getName]]} {error $name}
    $inst setLocation $x $y
    incr count
}
close $f
puts "REPOSITION $count"
detailed_placement -max_displacement {400 400}
check_placement -verbose
write_def placed.def
write_db placed.odb
puts RELOCATED
