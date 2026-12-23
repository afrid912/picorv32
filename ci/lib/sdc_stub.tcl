# sdc_stub.tcl - read SDC files in plain tclsh, without an EDA tool or license.
#
#   tclsh ci/lib/sdc_stub.tcl <file.sdc> [<file.sdc> ...]
#
# SDC commands are replaced by small procs that check the options and print one
# fact per line (tab-separated) for ci/lib/checks.py:
#   FILE <f> | OK <f> | ERROR <f> <line> <msg> | UNITS <kind> <value>
#   CLOCK <name> <period> <sources> | GCLOCK <name> | DELAY <in|out> <clock> <value> <targets>
#   REF <kind> <pattern> | CMD <name> | BADOPT <cmd> <option> | UNKNOWN <cmd>
# Limits: this proves the file is valid Tcl with known SDC commands and options.
# It cannot prove the tool accepts every value; a real tool run (sdc-ports, Genus) does that.

proc fact {args} { puts [join $args "\t"] }
# Flatten object lists (e.g. {port:a {port:b[*]}}) into plain space-separated names.
proc flat {l} { set r {}; foreach e $l { foreach x $e { lappend r $x } }; return [join $r " "] }

# Option table: flags take no value, vals take one value. Commands not listed accept any option.
array set ::FLAGS {
  set_units {}
  create_clock {-add}
  create_generated_clock {-add -invert -combinational}
  set_input_delay {-clock_fall -level_sensitive -rise -fall -max -min -add_delay -network_latency_included -source_latency_included}
  set_output_delay {-clock_fall -level_sensitive -rise -fall -max -min -add_delay -network_latency_included -source_latency_included}
  set_clock_uncertainty {-setup -hold -rise -fall}
  set_clock_latency {-rise -fall -min -max -source -early -late}
  set_clock_transition {-rise -fall -min -max}
  set_input_transition {-rise -fall -min -max -clock_fall}
  set_load {-min -max -subtract_pin_load -pin_load -wire_load}
  set_driving_cell {-rise -fall -min -max -dont_scale -no_design_rule -clock_fall}
  set_false_path {-setup -hold -rise -fall}
  set_multicycle_path {-setup -hold -rise -fall -start -end}
  set_max_delay {-rise -fall -ignore_clock_latency}
  set_min_delay {-rise -fall -ignore_clock_latency}
  set_clock_groups {-logically_exclusive -physically_exclusive -asynchronous -allow_paths}
}
set ::PATHV {-from -to -through -rise_from -rise_to -fall_from -fall_to -rise_through -fall_through -comment}
array set ::VALS [list \
  set_units {-time -capacitance -resistance -voltage -current -power} \
  create_clock {-name -period -waveform -comment} \
  create_generated_clock {-name -source -divide_by -multiply_by -edges -edge_shift -master_clock -duty_cycle -comment} \
  set_input_delay {-clock -reference_pin} \
  set_output_delay {-clock -reference_pin} \
  set_clock_uncertainty {-from -to -rise_from -rise_to -fall_from -fall_to} \
  set_clock_latency {-clock} \
  set_clock_transition {} \
  set_input_transition {-clock} \
  set_load {} \
  set_driving_cell {-lib_cell -library -pin -from_pin -multiply_by -input_transition_rise -input_transition_fall -clock} \
  set_false_path $::PATHV \
  set_multicycle_path $::PATHV \
  set_max_delay $::PATHV \
  set_min_delay $::PATHV \
  set_clock_groups {-name -group -comment} \
]

# Split args into options (dict) and positional arguments; report unknown options.
proc parse {cmd argl} {
  set opts [dict create]; set pos {}
  set strict [info exists ::FLAGS($cmd)]
  for {set i 0} {$i < [llength $argl]} {incr i} {
    set a [lindex $argl $i]
    if {[string match {-[a-z]*} $a]} {
      if {$strict && [lsearch -exact $::VALS($cmd) $a] >= 0} {
        incr i; dict lappend opts $a [lindex $argl $i]
      } elseif {$strict && [lsearch -exact $::FLAGS($cmd) $a] >= 0} {
        dict set opts $a 1
      } elseif {$strict} {
        fact BADOPT $cmd $a
      } else {
        dict set opts $a 1
      }
    } else {
      lappend pos $a
    }
  }
  return [list $opts $pos]
}

# Object getters return tagged names, so later commands can see what they point to.
proc strip_opts {argl} {
  set out {}; set skip 0
  foreach a $argl {
    if {$skip} { set skip 0; continue }
    if {[string match {-[a-z]*} $a]} { if {$a in {-filter -of_objects}} { set skip 1 }; continue }
    foreach x $a { lappend out $x }
  }
  return $out
}
proc getter {kind argl} {
  set r {}
  foreach p [strip_opts $argl] { fact REF $kind $p; lappend r "$kind:$p" }
  return $r
}
proc get_ports  {args} { getter port  $args }
proc get_pins   {args} { getter pin   $args }
proc get_cells  {args} { getter cell  $args }
proc get_nets   {args} { getter net   $args }
proc get_clocks {args} { getter clock $args }
proc get_lib_cells {args} { getter lib_cell $args }
proc all_inputs    {args} { return {@all_inputs} }
proc all_outputs   {args} { return {@all_outputs} }
proc all_clocks    {args} { return {@all_clocks} }
proc all_registers {args} { return {@all_registers} }
proc remove_from_collection {args} {
  set pos [lindex [parse remove_from_collection $args] 1]
  set r [lindex $pos 0]
  foreach x [lindex $pos 1] { lappend r "!$x" }
  return $r
}
proc current_design {args} { fact CMD current_design; return {} }

proc set_units {args} {
  lassign [parse set_units $args] o p
  dict for {k v} $o { fact UNITS [string range $k 1 end] [lindex $v 0] }
}
proc create_clock {args} {
  lassign [parse create_clock $args] o p
  set per [expr {[dict exists $o -period] ? [lindex [dict get $o -period] 0] : ""}]
  if {$per eq "" || ![string is double -strict $per]} { error "create_clock: missing or non-numeric -period '$per'" }
  set src [flat $p]
  set name [expr {[dict exists $o -name] ? [lindex [dict get $o -name] 0] : [string map {port: ""} [lindex $p 0 0]]}]
  if {$name eq ""} { error "create_clock: no -name and no source object" }
  fact CLOCK $name $per $src
}
proc create_generated_clock {args} {
  lassign [parse create_generated_clock $args] o p
  set name [expr {[dict exists $o -name] ? [lindex [dict get $o -name] 0] : [lindex $p 0 0]}]
  fact GCLOCK $name
}
proc io_delay {dir cmd argl} {
  lassign [parse $cmd $argl] o p
  set clk [expr {[dict exists $o -clock] ? [string map {clock: ""} [lindex [dict get $o -clock] 0]] : ""}]
  set val [lindex $p 0]
  if {![string is double -strict $val]} { error "$cmd: delay value '$val' is not a number" }
  fact DELAY $dir $clk $val [flat [lrange $p 1 end]]
}
proc set_input_delay  {args} { io_delay in  set_input_delay  $args }
proc set_output_delay {args} { io_delay out set_output_delay $args }

# Other SDC commands: check options (if in the table) and record that they were used.
foreach c {set_clock_uncertainty set_clock_latency set_clock_transition set_input_transition
           set_load set_driving_cell set_false_path set_multicycle_path set_max_delay set_min_delay
           set_clock_groups set_propagated_clock set_case_analysis set_disable_timing set_dont_touch
           set_ideal_network set_max_fanout set_max_transition set_max_capacitance set_max_area
           set_operating_conditions set_wire_load_model set_wire_load_mode set_timing_derate
           group_path set_clock_gating_check set_sense set_data_check set_max_time_borrow
           set_min_pulse_width set_resistance set_logic_zero set_logic_one set_logic_dc
           set_voltage set_level_shifter_strategy set_level_shifter_threshold set_hierarchy_separator} {
  proc $c {args} [format {parse %1$s $args; fact CMD %1$s} $c]
}

# Anything else that is not Tcl: report it instead of silently accepting it.
proc unknown {args} { fact UNKNOWN [lindex $args 0]; return {} }

foreach f $argv {
  fact FILE $f
  if {![file readable $f]} { fact ERROR $f 0 "file not readable"; continue }
  if {[catch {uplevel #0 [list source $f]} msg]} {
    set line 0
    regexp {line (\d+)\)} $::errorInfo -> line
    fact ERROR $f $line [string map {"\n" " " "\t" " "} $msg]
  } else {
    fact OK $f
  }
}
