set part $::env(PART)
set sc $::env(SC)
set sr $::env(SR)
set pd $::env(PDK8)
set base $::env(T8)
set c $::env(CON8)
set models {256x64 1024x16 2048x64 2048x32}
set suffix(typ) typ_1p20V_25C
set suffix(slow) slow_1p08V_125C
set suffix(fast) fast_1p32V_m40C
proc libs {corner} {
    global sc sr base models suffix part
    set s $suffix($corner)
    read_liberty $sc/lib/sg13g2_stdcell_$s.lib
    foreach m $models {
        read_liberty $sr/lib/RM_IHPSG13_1P_${m}_c2_bm_bist_[string map {m40C m55C} $s].lib
    }
    set child [expr {$part eq "lane" ? "pe" : "lane"}]
    read_liberty $base/$child/${child}_$corner.lib
}
proc budget {} {
    global pd part
    source $pd/setRC.tcl
    create_clock -name core -period 10 [get_ports clk]
    set_clock_uncertainty -setup 0.20 [get_clocks core]
    set_clock_uncertainty -hold 0.06 [get_clocks core]
    set_case_analysis 0 [get_ports scan_enable]
    if {$part eq "lane"} {
        set ins [get_ports {rst_n w_valid w_slot w_last w_ok w_epoch* w_tile* w_seq* w_data* w_scale* acquire cmd_slot release_lock cmd_epoch* cmd_tile* issue publish sink_ready source* mask*}]
    } else {
        set ins [get_ports {rst_n w_valid* w_slot* w_last* w_ok* w_epoch* w_tile* w_seq* w_data* w_scale* a_valid a_epoch* a_window* a_count* a_seq* a_last a_ok a_data* a_scale* cmd_valid cmd_mask* cmd_slot* cmd_epoch* cmd_window* cmd_tile* cmd_count* allow_read out_ready*}]
    }
    set_input_transition 0.12 $ins
    set_input_delay -clock core -max 2.0 $ins
    set_input_delay -clock core -min 0.40 $ins
    set_output_delay -clock core -max 1.0 [all_outputs]
    set_output_delay -clock core -min -0.06 [all_outputs]
    set_load 0.025 [all_outputs]
    set_routing_layers -signal Metal2-Metal5 -clock Metal3-Metal5
}
