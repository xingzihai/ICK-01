source $::env(CON8)/pipe_common.tcl
read_db global.odb
if {$part eq "pe"} {read_liberty $sc/lib/sg13g2_stdcell_$suffix(typ).lib} else {libs typ}
source $pd/setRC.tcl
set net $::env(RAIL)
check_power_grid -net $net -error_file $net.rpt
puts "CONNECTED $net"
