# PDNSim control case. Read a fresh database from each final routed DEF.
set d $::env(ICK_STORE)
set t $::env(TECHDIR)
read_lef [file join $t NangateOpenCellLibrary.tech.lef]
read_lef -library [file join $t NangateOpenCellLibrary.macro.mod.lef]
read_lef -library [file join $::env(MACRODIR) fakeram45_128x256.lef]
read_def [file join $d routed.def]
if {![design_is_routed]} {error "missing signal routes"}
read_liberty $::env(ICK_LIB)
read_liberty [file join $::env(ICK_MEMDIR) fakeram45_128x256.lib]
source [file join $::env(MACRODIR) setRC.tcl]
source [file join $d boundary.sdc]
set_propagated_clock [all_clocks]
read_spef [file join $d store.spef]
set block [ord::get_db_block]
set_pdnsim_net_voltage -net VDD -voltage 1.1
set_pdnsim_net_voltage -net VSS -voltage 0
foreach net {VDD VSS} {
    check_power_grid -net $net -error_file $net.err
}
foreach phase {read fill} {
    set_power_activity -input -activity 0 -duty 0
    source $phase.tcl
    report_power -instances [get_cells *] -digits 9 > $phase.power
}

# OpenROAD v2.0-17598 adds the user value to OpenSTA power. Force a
# controlled 20 mA current map, then cross-check every exported SPICE sink.
set fp [open fill.power]
set std 0.
while {[gets $fp line]>=0} {
    if {[regexp {^\s*\S+\s+\S+\s+\S+\s+(\S+)\s+(\S+)$} $line m w name]
            && [string is double -strict $w]} {
        set raw($name) $w
        if {![regexp {^scale_ram$|^wide\.slice} $name]} {set std [expr {$std+$w}]}
    }
}
close $fp
set total 0.
foreach inst [$block getInsts] {
    set name [$inst getName]
    set id [string map [list "\\" ""] $name]
    if {[[$inst getMaster] isBlock]} {
        set target [expr {0.011*($id eq "scale_ram" ? 1.0 : 4.0)/33.0}]
    } else {
        set target [expr {0.011*$raw($id)/$std}]
    }
    set_pdnsim_inst_power -corner default -inst $name -power [expr {$target-$raw($id)}]
    set total [expr {$total+$target}]
}
if {abs($total-0.022)>1e-10} {error "incorrect power normalization"}
puts "NORMALIZED [array size raw] $std $total"
foreach plan $::env(ICK_PLANS) {
    foreach net {VDD VSS} {
        set base $plan.$net
        puts "ANALYZE $base"
        analyze_power_grid -net $net -vsrc $base.loc -voltage_file $base.volt \
            -error_file $base.err -enable_em -em_outfile $base.em
        write_pg_spice -net $net -vsrc $base.loc $base.sp
        puts "COMPLETE $base"
    }
}
puts "SILICON_POWER_COMPLETE"
