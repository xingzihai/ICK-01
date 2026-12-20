# Pre-layout screening only. Nanoseconds and fF from Nangate45 typical.
# The wrapper must set period_ns. All external inputs are synchronous.
create_clock -name core -period $period_ns [get_ports clk]
set_clock_uncertainty -setup 0.100 [get_clocks core]
set_clock_uncertainty -hold  0.030 [get_clocks core]
set data_inputs [get_ports {rst_n in_valid in_seq* in_last in_epoch* weights* acts* weight_scale* act_scales* out_ready}]
set_input_delay -clock core -max 0.400 $data_inputs
set_input_delay -clock core -min 0.080 $data_inputs
set_output_delay -clock core -max 0.400 [all_outputs]
set_output_delay -clock core -min -0.030 [all_outputs]
set_input_transition 0.050 $data_inputs
set_load 3.898 [all_outputs]
