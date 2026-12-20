# Same synchronous I/O budget as projection.sdc. Units are ns and fF.
create_clock -name core -period $period_ns [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold 0.030 [get_clocks core]
set data_inputs [get_ports {
    rst_n w_valid w_slot w_epoch* w_tile* w_seq* w_last w_ok w_data* w_scale*
    a_valid a_epoch* a_window* a_count* a_seq* a_last a_ok a_data* a_scale*
    cmd_valid cmd_slot cmd_epoch* cmd_tile* cmd_window* cmd_count* out_ready
}]
set_input_delay -clock core -max 0.400 $data_inputs
set_input_delay -clock core -min 0.080 $data_inputs
set_output_delay -clock core -max 0.400 [all_outputs]
set_output_delay -clock core -min -0.030 [all_outputs]
set_input_transition 0.050 $data_inputs
set_load 3.898 [all_outputs]
