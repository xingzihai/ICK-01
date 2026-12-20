# Compare both post-CTS, global-route DBs with the same timing and load budget.
read_liberty $::env(POWER_LIB)
read_db $::env(POWER_DB)
source $::env(POWER_RC)
set p $::env(POWER_PROFILE)
set period [expr {$p eq "inputs_20" ? 20 : 10}]
create_clock -name core -period $period [get_ports clk]
set_clock_uncertainty -setup 0.20 [get_clocks core]
set_clock_uncertainty -hold 0.06 [get_clocks core]
set ins [get_ports {rst_n in_valid in_seq* in_epoch* in_last weights* acts* weight_scale* act_scales* out_ready}]
set_input_transition 0.12 $ins
set_input_delay -clock core -max 2.0 $ins
set_input_delay -clock core -min 0.4 $ins
set_output_delay -clock core -max 1.0 [all_outputs]
set_output_delay -clock core -min -0.06 [all_outputs]
set_load 0.025 [all_outputs]
set_routing_layers -signal Metal2-Metal5 -clock Metal3-Metal5
set_propagated_clock [all_clocks]
estimate_parasitics -global_routing
report_worst_slack -max -digits 5
report_worst_slack -min -digits 5
if {[string match "inputs*" $p]} {
  read_vcd -scope replay/dut ../$p.vcd
} else {
  set_power_activity -input -activity $p -duty 0.5
  set_power_activity -input_ports [get_ports {rst_n in_valid out_ready}] -activity 0.0 -duty 1
  set_power_activity -input_ports [get_ports {in_epoch* in_last}] -activity 0.0 -duty 0
}
report_power -digits 8 > $p.power
if {$p eq "0.1"} {
  set fp [open caps.tsv w]
  set corner [sta::cmd_corner]
  foreach net [get_nets *] {
    if {[$net is_ground] || [$net is_power]} continue
    puts $fp "[get_property $net name]\t[$net pin_capacitance $corner max]\t[$net wire_capacitance $corner max]\t[$net capacitance $corner max]"
  }
  close $fp
}
puts ENERGY_DONE
