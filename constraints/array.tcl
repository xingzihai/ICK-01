# OpenSTA 2.0.17. The wrapper supplies a syntax-normalized netlist on stdin.
read_liberty $::env(ICK_LIB)
foreach name {fakeram45_1024x32 fakeram45_256x16 fakeram45_128x256} {
    read_liberty [file join $::env(ICK_MEMDIR) "$name.lib"]
}
read_verilog /dev/stdin
link_design ick_array
set period_ns $::env(ICK_PERIOD)
read_sdc $::env(ICK_SDC)
puts "PORTS [llength [all_inputs]] [llength $data_inputs] [llength [all_outputs]]"
puts "CHECK_BEGIN"
check_setup -verbose
puts "CHECK_END"

# Cross-check each endpoint's worst path against the graph slack below.
foreach mode {max min} {
    puts "PATHS_${mode}_BEGIN"
    report_checks -path_delay $mode -group_count 30000 -endpoint_count 1 \
        -format summary -digits 7 -no_line_splits
    puts "PATHS_${mode}_END"
}
report_tns -digits 7
report_check_types -min_period -digits 7 -no_line_splits
puts "PULSE_BEGIN"
report_check_types -min_pulse_width -digits 7 -no_line_splits
puts "PULSE_END"
puts "SLEW_BEGIN"
report_check_types -max_transition -all_violators -digits 7 -no_line_splits
puts "SLEW_END"
foreach pin [sta::pin_slew_limit_violations NULL max] {
    puts "SLEW_NET [get_full_name $pin] [get_full_name [$pin net]]"
}

# The release's Vertex.slacks returns {min max} in seconds. Observe both
# transitions at every input, RAM read source and data endpoint.
sta::find_requireds
proc inspect {class pins} {
    foreach obj $pins {
        set pin [sta::get_port_pin_error pin $obj]
        set vertex [lindex [$pin vertices] 0]
        puts "NODE $class [get_full_name $obj] [$vertex slacks rise] [$vertex slacks fall]"
        # Some releases do not enumerate bus members in max_transition.
        # Check every dynamic SRAM signal directly against its library default.
        if {$class in {ram_read ram_write ram_address ram_we ram_ce}} {
            set rise [lindex [$vertex slews rise] 1]
            set fall [lindex [$vertex slews fall] 1]
            puts "RAM_SLEW $class [get_full_name $obj] [expr {max($rise,$fall)*1e9}]"
        }
    }
}
inspect inputs $data_inputs
inspect ram_read [get_pins */rd_out*]
inspect ram_write [get_pins */wd_in*]
inspect ram_masks [get_pins */w_mask_in*]
inspect ram_address [get_pins */addr_in*]
inspect ram_we [get_pins */we_in]
inspect ram_ce [get_pins */ce_in]
inspect dff_d [get_pins */D]
inspect outputs [all_outputs]

# OpenSTA 2.0.17 lacks report_check_types -max_capacitance. Collect actual
# per-driver signal loads and compare with Liberty in the Python wrapper.
set corner [sta::cmd_corner]
foreach pin [get_pins {*/Z */ZN */Q */QN */rd_out*}] {
    set net [$pin net]
    if {$net=="NULL"} {
        puts "OPEN [get_full_name $pin]"
        continue
    }
    set rise [$net capacitance rise $corner max]
    set fall [$net capacitance fall $corner max]
    set cap [sta::capacitance_sta_ui [expr {max($rise,$fall)}]]
    puts "LOAD [get_full_name $pin] [get_property [$pin instance] ref_name] [get_full_name $net] $cap"
}
puts "DONE"
