# Some OpenROAD builds add an empty ground net when importing Verilog.
# Never drop a connected port, terminal or a pre-routed/special net.
set empty [[ord::get_db_block] findNet zero_]
if {$empty ne "NULL"} {
    if {[llength [$empty getITerms]] || [llength [$empty getBTerms]] ||
        [$empty getWire] ne "NULL" || [llength [$empty getSWires]]} {error "zero_ is live"}
    odb::dbNet_destroy $empty
    puts "EMPTY_UNUSED_GROUND_REMOVED"
}
