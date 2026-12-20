source $::env(CON8)/silicon_common.tcl
read_db placed.odb
libs typ
source $pd/setRC.tcl
set net $::env(RAIL)
check_power_grid -net $net -error_file $net.rpt
puts "CONNECTED $net"
